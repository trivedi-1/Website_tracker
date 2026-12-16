#!/usr/bin/env python3
"""Website monitoring dashboard (Python 3 standard library only).

Serves the web app in dashboard/web/ and a JSON API over monitor.db. Monitoring data is only
ever READ here. Manual tests (manual_tests.py) store their results in the separate manual_runs table;
uptime, averages and the chart count them together with the scheduled checks, outages do not.

GET /healthz needs no login and answers 200 {"ok": true}, or 503 when the database cannot be read or the
automatic-test scheduler has stopped: point an outside uptime service at it to hear about a dead server.

  python3 dashboard/dashboard.py                 # http://127.0.0.1:8080 (login required)
  python3 dashboard/dashboard.py --port 9000

Settings (.env next to this file, or environment variables):
  DASHBOARD_USER, DASHBOARD_PASSWORD   login (required: the server refuses to start without them)
  DASHBOARD_PASSWORD_HASH              use instead of DASHBOARD_PASSWORD so .env holds no readable password
                                       (make one with: python3 dashboard/dashboard.py --hash-password)
  DASHBOARD_HOST (default 127.0.0.1), DASHBOARD_PORT (default 8080)
  DASHBOARD_SLOW_MS (default 10000)    a passing site that takes this long to open needs attention
  MONITOR_DB                           database path (default monitor.db next to this file)
  MANUAL_TIMEOUT (default 120)         seconds before a hung manual test is stopped
  MANUAL_PARALLEL (default 2)          manual tests allowed to run at the same time
  MANUAL_KEEP_DAYS (default 90)        how long manual results are kept
  DASHBOARD_MAX_CONN (default 200)     most connections served at once (more get "503, try again")
  BACKUP_KEEP (default 7)              daily copies of monitor.db kept in backups/ (0 = no backups)
  BACKUP_HOUR (default 3), BACKUP_DIR  when the daily copy is made (server time) and where it goes

Monitoring tables are opened read-only: the dashboard can never change monitoring data.
"""
import argparse
import base64
import csv
import getpass
import gzip
import hashlib
import hmac
import io
import json
import mimetypes
import os
import secrets
import sqlite3
import socket
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cron" / "shared"))  # monitor_db.py
import accounts
import activity
import add_site
import autotests
import backup
import deadline
import diagnose
import monitor_db
import netguard
import mail_drafts
import manual_tests
import notify
import sites as site_list
from sites import BY_TABLE, SITES

HERE = Path(__file__).resolve().parent.parent      # project root: .env, monitor.db, logs/
WEB = Path(__file__).resolve().parent / "web"      # the browser app (index.html, app.js, styles.css, ...)
LOGOS = HERE / "cron" / "shared" / "logos"
FMT = "%Y-%m-%d %H:%M:%S"
COLUMNS = ["id", "checked_at", "url", "status", "homepage_ok", "http_code", "http_reason",
           "response_ms", "check2_type", "check2_ok", "check2_detail", "check2_ms",
           "error", "email_status", "email_to"]


def load_env():
    env = {}
    p = HERE / ".env"
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    env.update(os.environ)
    return env


ENV = load_env()
if ENV.get("ALLOW_PRIVATE_SITES"):
    os.environ.setdefault("ALLOW_PRIVATE_SITES", ENV["ALLOW_PRIVATE_SITES"])
DB_PATH = Path(ENV.get("MONITOR_DB") or HERE / "monitor.db")
SLOW_MS = int(ENV.get("DASHBOARD_SLOW_MS") or 10000)
HUB = manual_tests.Hub()
RUNNER = None  # created in main() so importing this file has no side effects
SCHED = None   # the automatic-test scheduler, created in main()
# The per-site Mail draft page is switched off for now (code and tables are kept).
MAIL_DRAFT = str(ENV.get("MAIL_DRAFT_ENABLED", "")).strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------- data access
def db():
    """Read-only connection, or None when the database doesn't exist yet."""
    if not DB_PATH.exists():
        return None
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def has_table(con, table):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                       (table,)).fetchone() is not None


def state_of(row):
    if row["status"] != "ONLINE":
        return "down"
    if row["response_ms"] is not None and row["response_ms"] >= SLOW_MS:
        return "slow"
    return "online"


def since(hours):
    return (datetime.now() - timedelta(hours=hours)).strftime(FMT)


def uptime(con, table, hours=None):
    # scheduled checks and finished manual tests count together
    rel, rel_args = rows_relation(con, table)
    where, args = ("WHERE checked_at >= ?", (since(hours),)) if hours else ("", ())
    r = con.execute(f"SELECT COUNT(*) n, SUM(status='ONLINE') up, AVG(response_ms) avg "
                    f"FROM {rel} {where}", rel_args + list(args)).fetchone()
    n = r["n"] or 0
    return {"checks": n, "uptime": round(100.0 * (r["up"] or 0) / n, 2) if n else None,
            "avg_ms": round(r["avg"]) if r["avg"] is not None else None}


def latest_checks(con, table, n):
    """The newest n finished checks of a site, scheduled and manual together, newest first.
    Used for the current status, the history squares and "Recent checks"."""
    rows = [dict(r, source="scheduled") for r in
            con.execute(f"SELECT * FROM {table} ORDER BY id DESC LIMIT ?", (n,))]
    if has_table(con, "manual_runs"):
        rows += [dict(r, source="manual") for r in con.execute(
            "SELECT finished_at AS checked_at, result_status AS status, url, homepage_ok, "
            "http_code, http_reason, response_ms, check2_type, check2_ok, check2_detail, "
            "check2_ms, error FROM manual_runs "
            "WHERE site = ? AND result_status IN ('ONLINE', 'OFFLINE') AND finished_at IS NOT NULL "
            "ORDER BY finished_at DESC, id DESC LIMIT ?", (table, n))]
    return sorted(rows, key=lambda r: r["checked_at"], reverse=True)[:n]


def balls(checks):
    return [{"t": r["checked_at"], "s": state_of(r), "ms": r["response_ms"],
             "code": r["http_code"], "err": r["error"], "manual": r["source"] == "manual"}
            for r in reversed(checks)]


def open_incident(con, table):
    """The outage going on now, or None. Looks only at the checks after the last good one: the overview
    asks this for every website, so it must not read the whole history each time."""
    ok = con.execute(f"SELECT id FROM {table} WHERE status = 'ONLINE' ORDER BY id DESC LIMIT 1").fetchone()
    found = incidents(con, table, limit=1, after=ok["id"] if ok else 0)
    return found[0] if found else None


def incidents(con, table, hours=None, limit=50, after=None):
    """Consecutive OFFLINE checks grouped into outages, newest first."""
    where, args = ("WHERE checked_at >= ?", (since(hours),)) if hours else ("", ())
    if after is not None:
        where, args = "WHERE id > ?", (after,)
    rows = con.execute(f"SELECT checked_at, status, http_code, http_reason, error, check2_detail "
                       f"FROM {table} {where} ORDER BY id", args).fetchall()
    out, cur = [], None
    for r in rows:
        if r["status"] != "ONLINE":
            if cur is None:
                cur = {"start": r["checked_at"], "end": None, "checks": 0,
                       "reason": r["error"] or r["http_reason"] or r["check2_detail"] or "Check failed",
                       "http_code": r["http_code"]}
            cur["checks"] += 1
        elif cur is not None:
            cur["end"] = r["checked_at"]
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    for i in out:
        end = datetime.strptime(i["end"], FMT) if i["end"] else datetime.now()
        i["ongoing"] = i["end"] is None
        i["duration_s"] = int((end - datetime.strptime(i["start"], FMT)).total_seconds())
    return list(reversed(out))[:limit]


def site_meta(s):
    out = {k: s[k] for k in ("table", "name", "org", "url", "logo", "logo_bg", "check")}
    if s.get("custom"):
        out.update(custom=True, expect_text=s["expect_text"])
    return out


def rows_total(con, table):
    """Rows the data explorer can list for a site (scheduled checks + finished manual tests)."""
    rel, args = rows_relation(con, table)
    return con.execute(f"SELECT COUNT(*) FROM {rel}", args).fetchone()[0]


def api_overview():
    con = db()
    off = monitor_db.paused_sites(DB_PATH)
    sites = []
    for s in SITES:
        item = site_meta(s)
        if con is None or not has_table(con, s["table"]):
            item.update(last=None, state="nodata", day=uptime_empty(), week=uptime_empty(),
                        balls=[], total=0, open_incident=None)
        else:
            t = s["table"]
            checks = latest_checks(con, t, 30)
            last = checks[0] if checks else None
            item.update(
                last=last,
                state=state_of(last) if last else "nodata",
                day=uptime(con, t, 24), week=uptime(con, t, 24 * 7),
                balls=balls(checks),
                total=rows_total(con, t),
                open_incident=open_incident(con, t))
        item["testing"] = s["table"] not in off
        if not item["testing"]:   # history stays; it just stops counting as online or down
            item.update(state="paused", open_incident=None)
        sites.append(item)
    if con:
        con.close()
    return {"generated_at": datetime.now().strftime(FMT), "slow_ms": SLOW_MS,
            "db_exists": DB_PATH.exists(), "sites": sites, "features": {"mail_draft": MAIL_DRAFT},
            "auto_on": SCHED.any_enabled() if SCHED else False}


def uptime_empty():
    return {"checks": 0, "uptime": None, "avg_ms": None}


RANGES = {"24h": 24, "7d": 24 * 7, "30d": 24 * 30, "all": None}


def api_site(table, q):
    s = BY_TABLE.get(table)
    if not s:
        return None
    rng = q.get("range", "7d")
    hours = RANGES.get(rng, 24 * 7)
    out = {"site": site_meta(s), "range": rng, "slow_ms": SLOW_MS,
           "generated_at": datetime.now().strftime(FMT)}
    con = db()
    if con is None or not has_table(con, table):
        out.update(last=None, state="paused" if table in monitor_db.paused_sites(DB_PATH) else "nodata",
                   kpi={}, series=[], incidents=[], recent=[], balls=[])
        return out
    where, args = ("WHERE checked_at >= ?", (since(hours),)) if hours else ("", ())
    rel, rel_args = rows_relation(con, table)  # chart and averages include manual tests too
    rows = con.execute(f"SELECT checked_at, status, response_ms FROM {rel} {where} "
                       f"ORDER BY checked_at, id", rel_args + list(args)).fetchall()
    ms = sorted(r["response_ms"] for r in rows if r["response_ms"] is not None)
    step = max(1, len(rows) // 400)  # keep the chart light
    series = [{"t": r["checked_at"], "ms": r["response_ms"], "s": state_of(r)}
              for i, r in enumerate(rows) if i % step == 0 or r["status"] != "ONLINE"]
    checks = latest_checks(con, table, 100)  # "Recent checks" slides
    last = checks[0] if checks else None
    out.update(
        last=last,
        state=state_of(last) if last else "nodata",
        kpi={"day": uptime(con, table, 24), "week": uptime(con, table, 24 * 7),
             "month": uptime(con, table, 24 * 30), "range_checks": len(rows),
             "avg_ms": round(sum(ms) / len(ms)) if ms else None,
             "p95_ms": ms[min(len(ms) - 1, int(len(ms) * 0.95))] if ms else None,
             "total": con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]},
        series=series,
        incidents=incidents(con, table, hours),
        recent=checks,
        balls=balls(checks[:60]))
    con.close()
    if table in monitor_db.paused_sites(DB_PATH):
        out["state"] = "paused"
    return out


SORTABLE = {"id", "checked_at", "status", "http_code", "response_ms", "check2_ok", "email_status"}


_REL_COLS = ("{id}, {at} AS checked_at, url, {st} AS status, homepage_ok, http_code, http_reason, response_ms, "
             "check2_type, check2_ok, check2_detail, check2_ms, error, {em} AS email_status, '{src}' AS source")


def mail_row(table):
    """The site's newest finished check (scheduled or manual): the base of its mail draft."""
    con = db()
    try:
        rows = latest_checks(con, table, 1) if con and has_table(con, table) else []
    finally:
        if con:
            con.close()
    if not rows:
        raise ValueError("No check has been recorded for this website yet. Run a test first.")
    return rows[0]


def api_mail(table):
    site = BY_TABLE.get(table)
    if not site:
        return None
    con = db()
    try:
        try:
            row = latest_checks(con, table, 1)[0] if con and has_table(con, table) else None
        except IndexError:
            row = None
        out = {"site": {"table": table, "name": site["name"], "org": site["org"],
                        "logo": site["logo"]},
               "draft": mail_drafts.defaults(site, row) if row else None,
               "recipients": mail_drafts.saved_recipients(con, table) if con else [],
               "default_recipients": mail_drafts.split_addresses(ENV.get("MAIL_TO", "")),
               "smtp_ready": bool(ENV.get("SMTP_USER") and ENV.get("SMTP_PASSWORD")),
               "history": mail_drafts.history(con, table) if con else []}
    finally:
        if con:
            con.close()
    return out


def rows_relation(con, table, source=""):
    """The rows the data explorer reads: scheduled checks and/or finished manual tests of one site,
    in one shape. Also the base of uptime, the averages and the chart."""
    parts, args = [], []
    if source != "manual":
        parts.append("SELECT " + _REL_COLS.format(id="id", at="checked_at", st="status", em="email_status",
                                                   src="scheduled") + f" FROM {table}")
    if source != "scheduled" and has_table(con, "manual_runs"):
        parts.append("SELECT " + _REL_COLS.format(id="id", at="finished_at", st="result_status", em="NULL",
                                                   src="manual") +
                     " FROM manual_runs WHERE site = ? AND result_status IN ('ONLINE', 'OFFLINE')"
                     " AND finished_at IS NOT NULL")
        args.append(table)
    if not parts:  # "manual" asked for but nothing is stored yet
        parts.append("SELECT " + _REL_COLS.format(id="id", at="checked_at", st="status", em="email_status",
                                                   src="scheduled") + f" FROM {table} WHERE 0")
    return "(" + " UNION ALL ".join(parts) + ")", args


def rows_query(table, q):
    where, args = [], []
    if q.get("status") in ("ONLINE", "OFFLINE"):
        where.append("status = ?")
        args.append(q["status"])
    if q.get("from"):
        where.append("checked_at >= ?")
        args.append(q["from"][:10] + " 00:00:00")
    if q.get("to"):
        where.append("checked_at <= ?")
        args.append(q["to"][:10] + " 23:59:59")
    if q.get("q"):
        like = "%" + q["q"].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"   # %, _ and \ are text here
        where.append("(error LIKE ? ESCAPE '\\' OR check2_detail LIKE ? ESCAPE '\\' OR http_reason LIKE ? ESCAPE '\\')")
        args += [like] * 3
    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    sort = q.get("sort") if q.get("sort") in SORTABLE else "id"
    direction = "ASC" if q.get("dir") == "asc" else "DESC"
    # "#" has no meaning across scheduled and manual rows, so it sorts by time
    order = f"ORDER BY checked_at {direction}, id {direction}" if sort == "id" else f"ORDER BY {sort} {direction}, checked_at DESC"
    return sql_where, args, order


def source_of(q):
    return q.get("source") if q.get("source") in ("scheduled", "manual") else ""


def whole(q, key, default):
    """A whole-number query value (page, size), or a plain 400 message."""
    try:
        return int(q.get(key) or default)
    except ValueError:
        raise ValueError(f"'{key}' must be a whole number") from None


def whole_id(text):
    """A row id from the address. Larger than any SQLite id means "no such row", not an error."""
    return min(int(text), 2 ** 63 - 1)


def api_rows(table, q):
    if table not in BY_TABLE:
        return None
    con = db()
    if con is None or not has_table(con, table):
        return {"table": table, "total": 0, "rows": [], "page": 1, "size": 25, "columns": COLUMNS}
    rel, rel_args = rows_relation(con, table, source_of(q))
    where, args, order = rows_query(table, q)
    size = min(max(whole(q, "size", 25), 5), 200)
    total = con.execute(f"SELECT COUNT(*) FROM {rel} {where}", rel_args + args).fetchone()[0]
    pages = max(1, -(-total // size))
    page = min(max(whole(q, "page", 1), 1), pages)
    rows = [dict(r) for r in con.execute(
        f"SELECT * FROM {rel} {where} {order} LIMIT ? OFFSET ?", rel_args + args + [size, (page - 1) * size])]
    con.close()
    for r in rows:
        r["state"] = "down" if r["status"] != "ONLINE" else (
            "slow" if (r["response_ms"] or 0) >= SLOW_MS else "online")
    return {"table": table, "total": total, "rows": rows, "page": page, "pages": pages,
            "size": size, "columns": COLUMNS, "slow_ms": SLOW_MS}


def csv_safe(v):
    """Spreadsheets run text that starts with = + - @ as a formula. Some columns hold text sent by the
    monitored websites, so such cells get a leading apostrophe (the file is read as plain text)."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def rows_csv(table, q):
    con = db()
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = [c for c in COLUMNS] + ["source"]
    w.writerow(cols)
    if con is not None and has_table(con, table):
        rel, rel_args = rows_relation(con, table, source_of(q))
        where, args, order = rows_query(table, q)
        for r in con.execute(f"SELECT * FROM {rel} {where} {order}", rel_args + args):
            w.writerow([csv_safe(r[c]) if c in r.keys() else "" for c in cols])
        con.close()
    return buf.getvalue().encode("utf-8")


# ---------------------------------------------------------------- password
_scrypt_slots = threading.Semaphore(4)   # 16 MB of memory each: a burst of sign-ins must not use it all


def _scrypt(password, salt):
    with _scrypt_slots:
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1)


def hash_password(password):
    """The DASHBOARD_PASSWORD_HASH value for a password: scrypt:<salt>:<hash>."""
    salt = secrets.token_bytes(16)
    return f"scrypt:{salt.hex()}:{_scrypt(password, salt).hex()}"


def parse_hash(value):
    """(salt, hash) from a DASHBOARD_PASSWORD_HASH value. Raises ValueError when it is not one."""
    kind, salt, want = value.split(":")
    if kind != "scrypt" or len(salt) != 32 or len(want) != 128:
        raise ValueError("not a scrypt hash")
    return bytes.fromhex(salt), bytes.fromhex(want)


# ---------------------------------------------------------------- login lockout
class Lockout:
    """Slows down password guessing: after MAX_FAILS wrong logins from one address within
    WINDOW seconds, that address gets "429 Too Many Requests" for LOCK seconds.

    Guessing spread over many addresses is limited too: after ALL_MAX_FAILS wrong logins from
    everyone together within ALL_WINDOW seconds, new sign-ins are refused for LOCK seconds. People
    already signed in are not affected, nor is a sign-in from this machine itself (SSH tunnel)."""
    MAX_FAILS, WINDOW, LOCK = 5, 300, 300
    ALL_MAX_FAILS, ALL_WINDOW = 50, 3600

    def __init__(self):
        self.lock = threading.Lock()
        self.fails = {}   # ip -> [timestamps of recent failures]
        self.until = {}   # ip -> time the block ends
        self.all_fails = []   # timestamps of recent failures from every address
        self.all_until = 0

    def blocked(self, ip):
        with self.lock:
            left = self.until.get(ip, 0) - time.time()
            if left <= 0:
                self.until.pop(ip, None)
            if ip not in ("127.0.0.1", "::1"):
                left = max(left, self.all_until - time.time())
            return int(left) + 1 if left > 0 else 0

    MAX_TRACKED = 5000   # addresses remembered at once; stale ones are swept so memory cannot grow without end

    def _sweep(self, now):
        for ip in [k for k, v in self.fails.items() if now - v[-1] >= self.WINDOW]:
            del self.fails[ip]
        for ip in [k for k, t in self.until.items() if t <= now]:
            del self.until[ip]
        if len(self.fails) > self.MAX_TRACKED:      # still too many recent failures: forget the oldest half
            for ip in sorted(self.fails, key=lambda k: self.fails[k][-1])[:len(self.fails) // 2]:
                del self.fails[ip]

    def fail(self, ip):
        now = time.time()
        with self.lock:
            if len(self.fails) + len(self.until) > self.MAX_TRACKED:
                self._sweep(now)
            self.all_fails = [t for t in self.all_fails if now - t < self.ALL_WINDOW] + [now]
            if len(self.all_fails) >= self.ALL_MAX_FAILS:
                self.all_until = now + self.LOCK
                self.all_fails = []
                sys.stderr.write("[dashboard] WARNING: many failed logins from several addresses; "
                                 "new sign-ins are paused.\n")
            hits = [t for t in self.fails.get(ip, []) if now - t < self.WINDOW] + [now]
            self.fails[ip] = hits
            if len(hits) >= self.MAX_FAILS:
                self.until[ip] = now + self.LOCK
                self.fails.pop(ip, None)

    def ok(self, ip):
        with self.lock:
            self.fails.pop(ip, None)


LOCKOUT = Lockout()
SSE_MAX, SSE_OPEN, SSE_LOCK = 60, 0, threading.Lock()   # each live-update stream keeps a thread

# ---------------------------------------------------------------- login sessions
# A signed cookie ("user|expiry|signature"). The signing key is random and lives only in memory,
# so restarting the dashboard signs everyone out. Basic auth (curl -u) is still accepted.
SESSION_KEY = secrets.token_bytes(32)
COOKIE = "zembo_session"
SESSION_HOURS, REMEMBER_DAYS = 12, 30


REVOKED = {}                   # signature -> expiry of a session that was signed out
REVOKED_LOCK = threading.Lock()
REVOKED_MAX = 10000


def make_session(user, remember):
    exp = int(time.time() + (REMEMBER_DAYS * 86400 if remember else SESSION_HOURS * 3600))
    msg = f"{user}|{exp}|{secrets.token_hex(8)}"      # the random part makes every sign-in its own token
    sig = hmac.new(SESSION_KEY, msg.encode("utf-8"), "sha256").hexdigest()
    return f"{base64.urlsafe_b64encode(msg.encode('utf-8')).decode()}.{sig}", exp


def session_subject(token):
    """Who a session cookie was made for, or None when it is forged, expired or signed out."""
    try:
        raw, sig = token.rsplit(".", 1)
        msg = base64.urlsafe_b64decode(raw.encode()).decode("utf-8")
        good = hmac.new(SESSION_KEY, msg.encode("utf-8"), "sha256").hexdigest()
        name, exp, _ = msg.rsplit("|", 2)
        with REVOKED_LOCK:
            signed_out = sig in REVOKED
        return name if hmac.compare_digest(sig, good) and int(exp) > time.time() and not signed_out else None
    except Exception:
        return None


def check_session(token, user):
    return session_subject(token) == user


def revoke_session(token):
    """Signing out must end the session on the server too, not only delete the browser's copy: a
    cookie that was copied (shared computer, log, backup) stops working at once. Forgotten after its
    own expiry, and on restart the signing key changes anyway, so nothing needs saving."""
    try:
        raw, sig = token.rsplit(".", 1)
        exp = int(base64.urlsafe_b64decode(raw.encode()).decode("utf-8").rsplit("|", 2)[1])
    except Exception:
        return
    now = time.time()
    with REVOKED_LOCK:
        for k in [k for k, e in REVOKED.items() if e <= now]:
            del REVOKED[k]
        if len(REVOKED) < REVOKED_MAX:
            REVOKED[sig] = exp


# Pages a normal user may look at but not change: POST under these addresses is for the admin only (the first part
# after /api/). "mail" is the hand-written mail page, which also sets recipients.
ADMIN_ONLY = ("auto", "notify", "mail", "users")
_NO_USER_HASH = hash_password(secrets.token_hex(16))    # checked for unknown names, so they take as long as real ones

# ---------------------------------------------------------------- HTTP
MAX_CONN = max(10, int(ENV.get("DASHBOARD_MAX_CONN") or 200))


class Server(ThreadingHTTPServer):
    """One thread per connection, but never more than MAX_CONN at once: a flood of connections gets a
    quick "503, try again" instead of exhausting the server's threads and memory."""
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, *args, **kw):
        self.conn_slots = threading.BoundedSemaphore(MAX_CONN)
        super().__init__(*args, **kw)

    def process_request(self, request, client_address):
        if not self.conn_slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nRetry-After: 5\r\n"
                                b"Content-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:                     # the thread could not start: give the slot back
            self.conn_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.conn_slots.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "SiteMonitorDashboard/1.0"
    sys_version = ""          # do not announce the Python version
    timeout = 30              # a connection that sends nothing for 30 s is dropped (slow-connection attacks)
    user = password = password_hash = ""      # the admin's login, from .env
    who, admin = "", False                    # the person behind this request, set by session_ok / sign_in_as

    def sign_in_as(self, name, password):
        """Check a user name and password. Returns what the session is signed for, or None."""
        if self.admin_password_ok(name, password):
            self.who, self.admin = self.user, True
            return self.user
        row = accounts.find(DB_PATH, name)
        salt, want = parse_hash(row["password_hash"] if row else _NO_USER_HASH)
        if not hmac.compare_digest(_scrypt(password, salt), want) or not row:
            return None
        self.who, self.admin = row["username"], False
        return accounts.subject(row)

    def admin_password_ok(self, user, password):
        name_ok = hmac.compare_digest(user.encode("utf-8"), self.user.encode("utf-8"))
        if self.password_hash:     # takes precedence over a plain password
            salt, want = parse_hash(self.password_hash)
            return name_ok & hmac.compare_digest(_scrypt(password, salt), want)
        return name_ok & hmac.compare_digest(password.encode("utf-8"), self.password.encode("utf-8"))

    def log_message(self, fmt, *args):  # quieter console
        # args[0] is an HTTPStatus, not text, when the request itself was refused
        if "/api/" not in str(args[0] if args else "") and not getattr(self, "path", "").startswith("/healthz"):
            line = "".join(c if c.isprintable() else "?" for c in fmt % args)   # no terminal codes in the log
            sys.stderr.write("%s %s\n" % (self.address_string(), line))

    def client_ip(self):
        """The caller's address. Behind a reverse proxy on this machine every request arrives from
        127.0.0.1, so the proxy's X-Forwarded-For is used (its LAST entry: the one the proxy added;
        earlier ones can be forged). A direct caller's header is ignored."""
        ip = self.client_address[0]
        if ip in ("127.0.0.1", "::1"):
            last = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
            if last and len(last) <= 64:
                return last
        return ip

    def did(self, action, site="", detail="", runs=()):
        """Write one line of the Activity page."""
        activity.record(DB_PATH, action, "" if action == "login_failed" else self.who, self.client_ip(), site, detail, runs)

    def end_headers(self):
        self._headers_sent = True
        super().end_headers()

    def session_ok(self):
        try:
            c = SimpleCookie(self.headers.get("Cookie", ""))
            name = session_subject(c[COOKIE].value) if COOKIE in c else None
            if name is None:
                return False
            if name == self.user:
                self.who, self.admin = self.user, True
                return True
            row = accounts.from_subject(DB_PATH, name)      # removed, or a new password: no longer signed in
            if row:
                self.who, self.admin = row["username"], False
            return row is not None
        except Exception:
            return False

    def authorised(self):
        if self.session_ok():
            return True
        h = self.headers.get("Authorization", "")
        if not h.startswith("Basic "):
            return False
        try:
            u, _, p = base64.b64decode(h[6:]).decode("utf-8").partition(":")
            return self.sign_in_as(u, p) is not None
        except Exception:
            return False

    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        # compress text responses (html/css/js/json/csv/svg): about 5x smaller over the network
        gz = (len(body) > 800 and "gzip" in self.headers.get("Accept-Encoding", "")
              and (ctype.startswith("text/") or "json" in ctype or "javascript" in ctype or "svg" in ctype))
        if gz:
            body = gzip.compress(body, 6)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("X-Content-Type-Options", "nosniff")
        # The times stored in monitor.db are this machine's local clock. Tell the page its UTC offset
        # (minutes) so it reads them correctly whatever time zone the server or the browser is in.
        self.send_header("X-Server-UTC-Offset", str(int((time.localtime().tm_gmtoff or 0) // 60)))
        self.send_header("X-Frame-Options", "SAMEORIGIN")        # no embedding by other sites (clickjacking)
        self.send_header("Referrer-Policy", "no-referrer")
        # Everything the app loads comes from this server. Scripts must be files from here (no inline
        # script or style runs, so injected markup cannot execute or restyle the page).
        style_src = "'self' 'unsafe-inline'" if MAIL_DRAFT else "'self'"   # email HTML is styled inline
        self.send_header("Content-Security-Policy",
                         f"default-src 'self'; script-src 'self'; style-src {style_src}; "
                         "img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; "
                         "base-uri 'self'; form-action 'self'; frame-ancestors 'self'")
        if self.headers.get("X-Forwarded-Proto") == "https":
            self.send_header("Strict-Transport-Security", "max-age=15552000")
        # data: never cached; html/js/css: always re-checked (so a new version shows at once);
        # fonts and images: cached for 5 minutes
        if "json" in ctype or "csv" in ctype:
            cache = "no-store"
        elif ctype.startswith(("text/html", "text/css")) or "javascript" in ctype:
            cache = "no-cache"
        else:
            cache = "max-age=300"
        if not (extra and "Cache-Control" in extra):
            self.send_header("Cache-Control", cache)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, data, code=200):
        self.send(code, json.dumps(data).encode("utf-8"))

    def static(self, base, rel):
        path = (base / rel).resolve()
        if base.resolve() not in path.parents or not path.is_file():
            return self.json({"error": "Not found"}, 404)
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".woff2":
            ctype = "font/woff2"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        # ETag: the browser re-checks cheaply and gets "304 Not Modified" when the file is unchanged
        st = path.stat()
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        extra = {"ETag": etag}
        if path.suffix == ".woff2":
            extra["Cache-Control"] = "public, max-age=86400"
        self.send(200, path.read_bytes(), ctype, extra)

    def require_login(self):
        if self.session_ok():       # a valid session is never affected by someone else's wrong passwords
            return True
        ip = self.client_ip()
        wait = LOCKOUT.blocked(ip)
        if wait:  # too many wrong passwords from this address: refuse without checking
            body = b"Too many failed logins. Try again later."
            self.send_response(429)
            self.send_header("Retry-After", str(wait))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            return False
        if self.authorised():
            LOCKOUT.ok(ip)
            return True
        if self.headers.get("Authorization"):  # a wrong Basic password was sent
            LOCKOUT.fail(ip)
            self.did("login_failed")
        # Not signed in: pages go to the login page; API calls get a plain 401 (no browser pop-up)
        path = urlparse(self.path).path
        if path.startswith("/api/") or self.command not in ("GET", "HEAD"):
            self.json({"error": "Login required"}, 401)
            return False
        self.send_response(302)
        self.send_header("Location", "/login")
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        return False

    def secure_cookie(self):
        return "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""

    def login_post(self):
        """POST /login {username,password,remember}: sets the session cookie."""
        ip = self.client_ip()
        wait = LOCKOUT.blocked(ip)
        if wait:
            return self.send(429, json.dumps({"error": f"Too many attempts. Try again in {wait // 60 + 1} min."}).encode(),
                             extra={"Retry-After": str(wait)})
        if self.headers.get("X-Zembo") != "1":
            return self.json({"error": "Missing X-Zembo header"}, 403)
        try:
            n = max(0, int(self.headers.get("Content-Length") or 0))
            body = json.loads(self.rfile.read(min(n, 4096)) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
            u, p = str(body.get("username", "")), str(body.get("password", ""))
        except (ValueError, json.JSONDecodeError):
            return self.json({"error": "Invalid request body"}, 400)
        try:
            subject = self.sign_in_as(u, p)
        except sqlite3.Error as e:
            sys.stderr.write(f"[dashboard] sign-in database error: {e}\n")
            return self.json({"error": "Database error"}, 500)
        except UnicodeEncodeError:      # half of an emoji: cannot be anybody's password
            subject = None
        if subject is not None:
            LOCKOUT.ok(ip)
            token, exp = make_session(subject, bool(body.get("remember")))
            self.did("login")
            age = f"; Max-Age={exp - int(time.time())}" if body.get("remember") else ""
            return self.send(200, b'{"ok":true}', extra={
                "Set-Cookie": f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict{age}{self.secure_cookie()}"})
        LOCKOUT.fail(ip)
        self.did("login_failed")
        time.sleep(0.4)  # slows scripted guessing a little
        return self.json({"error": "Incorrect username or password"}, 401)

    def logout_post(self):
        if self.headers.get("X-Zembo") != "1":
            return self.json({"error": "Missing X-Zembo header"}, 403)
        try:
            c = SimpleCookie(self.headers.get("Cookie", ""))
            if COOKIE in c:
                if self.session_ok():
                    self.did("logout")
                revoke_session(c[COOKIE].value)
        except Exception:
            pass
        return self.send(200, b'{"ok":true}', extra={
            "Set-Cookie": f"{COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0{self.secure_cookie()}"})

    def events(self):
        """Server-Sent Events: run updates and 'new cron result' notices, pushed live."""
        global SSE_OPEN
        with SSE_LOCK:
            if SSE_OPEN >= SSE_MAX:
                return self.json({"error": "Too many live connections"}, 503)
            SSE_OPEN += 1
        try:
            self._events()
        finally:
            with SSE_LOCK:
                SSE_OPEN -= 1

    def _events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")  # nginx: do not buffer this stream
        self.send_header("Connection", "close")
        self.end_headers()
        send = lambda s: (self.wfile.write(s.encode("utf-8")), self.wfile.flush())
        try:
            send("retry: 3000\n\n")
            send("event: hello\ndata: {}\n\n")
            seq, by_cookie = HUB.seq, self.session_ok()
            while True:
                evs, seq = HUB.wait(seq, 15)
                if by_cookie and not self.session_ok():   # signed out or expired: this stream ends too
                    return
                for _, e in evs:
                    send(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n")
                if not evs:
                    send(": keep-alive\n\n")
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    # ---- automatic tests (Random / Scheduled) and who gets their emails
    def auto_get(self, parts):
        if parts == ["api", "notify"]:
            return self.json(dict(notify.overview(DB_PATH), can_edit=self.admin, smtp_ready=bool(ENV.get("SMTP_USER") and ENV.get("SMTP_PASSWORD")),
                                  default_mail_to=mail_drafts.split_addresses(ENV.get("MAIL_TO", ""))))
        if len(parts) == 3 and parts[2] in ("scheduled", "random"):
            return self.json(dict(SCHED.state(parts[2]), can_edit=self.admin))
        if len(parts) == 4 and parts[2] == "round" and parts[3].isdigit():
            d = SCHED.round_detail(whole_id(parts[3]))
            return self.json(d) if d else self.json({"error": "Unknown round"}, 404)
        return self.json({"error": "Not found"}, 404)

    def auto_post(self, parts, body):
        if parts[1] == "auto":
            if len(parts) == 4 and parts[3] == "settings" and parts[2] in ("scheduled", "random"):
                kind, before = parts[2], SCHED.state(parts[2])
                if kind == "scheduled":
                    changed = activity.scheduled_changes(before, SCHED.save_scheduled(body))
                else:
                    SCHED.save_random(body)
                    changed = activity.random_changes(before, SCHED.state(kind))
                if changed:
                    self.did(kind, detail=changed)
                return self.json(SCHED.state(parts[2]))
            return self.json({"error": "Not found"}, 404)
        # notify
        if parts == ["api", "notify", "recipient"]:
            out = notify.add(DB_PATH, body.get("email"), body.get("name"))
            new = out["recipients"][-1]
            self.did("recipient_add", detail=new["email"] + (f" ({new['name']})" if new["name"] else ""))
            return self.json(out)
        if parts == ["api", "notify", "map"]:
            rid, site = body.get("recipient"), body.get("site")
            if isinstance(rid, bool) or not isinstance(rid, int) or not isinstance(site, str):
                raise ValueError("Choose a recipient and a website")
            out = notify.set_map(DB_PATH, rid, site, body.get("enabled"))
            self.did("recipient_sites", "All websites" if site == "*" else BY_TABLE[site]["name"],
                     f"{notify.email_of(DB_PATH, rid)} {'now gets' if body.get('enabled') else 'no longer gets'} the emails")
            return self.json(out)
        if len(parts) >= 4 and parts[2] == "recipient" and parts[3].isdigit():
            rid = whole_id(parts[3])
            if len(parts) == 5 and parts[4] == "delete":
                email = notify.email_of(DB_PATH, rid)
                out = notify.delete(DB_PATH, rid)
                self.did("recipient_remove", detail=email)
                return self.json(out)
            if len(parts) == 4:
                out = notify.update(DB_PATH, rid, body.get("enabled") if "enabled" in body else None,
                                    body.get("name") if "name" in body else None)
                what = []
                if body.get("enabled") is not None:
                    what.append(f"emails turned {'on' if body['enabled'] else 'off'}")
                if body.get("name") is not None:
                    what.append(f"name set to \"{body['name'].strip()}\"")
                if what:
                    self.did("recipient_change", detail=f"{notify.email_of(DB_PATH, rid)}: {', '.join(what)}")
                return self.json(out)
        return self.json({"error": "Not found"}, 404)

    def users_post(self, rest, body):
        """POST /api/users (add), /api/users/<id>/password, /api/users/<id>/remove. Admin only (see ADMIN_ONLY)."""
        if not rest:
            name, action = accounts.add(DB_PATH, body.get("username"), body.get("password"), self.user, hash_password), "user_add"
        elif len(rest) == 2 and rest[0].isdigit() and rest[1] == "password":
            name, action = accounts.set_password(DB_PATH, whole_id(rest[0]), body.get("password"), hash_password), "user_password"
        elif len(rest) == 2 and rest[0].isdigit() and rest[1] == "remove":
            name, action = accounts.remove(DB_PATH, whole_id(rest[0])), "user_remove"
        else:
            return self.json({"error": "Not found"}, 404)
        self.did(action, detail=name)
        return self.json({"username": name, "users": accounts.listing(DB_PATH)})

    def mail_post(self, action, body):
        """POST /api/mail/{preview,send,recipients}: the per-site Mail draft page."""
        table = body.get("site")
        if table not in BY_TABLE:
            return self.json({"error": "Unknown website"}, 400)
        site = BY_TABLE[table]
        if action == "recipients":
            saved = mail_drafts.save_recipients(DB_PATH, table, body.get("recipients") or [])
            self.did("mail_recipients", site["name"], ", ".join(saved) or "none")
            return self.json({"recipients": saved})
        if action not in ("preview", "send"):
            return self.json({"error": "Not found"}, 404)
        row = mail_row(table)
        d = mail_drafts.clean_fields(site, row, body)
        if action == "preview":
            return self.json({"html": mail_drafts.render_html(site, row, d, logo_src=f"/logos/{site['logo']}")})
        recipients = mail_drafts.clean_recipients(body.get("recipients") or [])
        if not recipients:
            raise ValueError("Add at least one recipient")
        mail_drafts.throttle(table)
        try:
            mail_drafts.send(ENV, site, row, d, recipients)
        except ValueError as e:
            mail_drafts.log_send(DB_PATH, table, recipients, d["subject"], "failed", str(e), self.who)
            self.did("mail_failed", site["name"], "to " + ", ".join(recipients))
            raise
        except Exception as e:  # SMTP / network errors: logged, shown to the user
            msg = f"{type(e).__name__}: {e}"[:300]
            mail_drafts.log_send(DB_PATH, table, recipients, d["subject"], "failed", msg, self.who)
            self.did("mail_failed", site["name"], "to " + ", ".join(recipients))
            sys.stderr.write(f"[dashboard] mail send failed: {msg}\n")
            return self.json({"error": "Mail could not be sent. See the server log."}, 502)
        mail_drafts.log_send(DB_PATH, table, recipients, d["subject"], "sent", None, self.who)
        self.did("mail_send", site["name"], "to " + ", ".join(recipients))
        return self.json({"ok": True, "recipients": recipients})

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/login":
            return self.login_post()
        if path == "/logout":
            return self.logout_post()
        if not self.require_login():
            return
        # Browsers attach saved login credentials to any request, so a custom header (which
        # other sites cannot add) is required: this blocks cross-site request forgery.
        if self.headers.get("X-Zembo") != "1":
            return self.json({"error": "Missing X-Zembo header"}, 403)
        parts = [p for p in urlparse(self.path).path.split("/") if p]
        if not self.admin and parts[1:2] and parts[1] in ADMIN_ONLY:
            return self.json({"error": "Only the admin can change this."}, 403)
        try:
            n = max(0, int(self.headers.get("Content-Length") or 0))
            body = json.loads(self.rfile.read(min(n, 32768 if parts[:2] == ["api", "mail"] else 4096)) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self.json({"error": "Invalid request body"}, 400)
        if not isinstance(body, dict):
            return self.json({"error": "Invalid request body"}, 400)
        try:
            if parts == ["api", "manual", "run"]:
                if body.get("all"):
                    res = RUNNER.start_all(self.who)
                elif body.get("site") in BY_TABLE:
                    res = [RUNNER.start(body["site"], self.who)]
                else:
                    return self.json({"error": "Unknown website"}, 400)
                fresh = [r for r, started in res if started]      # a test already running is not a new action
                if fresh:
                    self.did("test_all" if body.get("all") else "test", "" if body.get("all") else fresh[0]["site_name"],
                             f"{len(fresh)} websites" if body.get("all") else "", [r["id"] for r in fresh])
                return self.json({"runs": [r for r, _ in res], "started": sum(1 for _, s in res if s)}, 202)
            if parts == ["api", "sites", "testing"]:
                site, on = body.get("site"), body.get("on")
                if site not in BY_TABLE or not isinstance(on, bool):
                    return self.json({"error": "Choose a website and on or off"}, 400)
                changed = on == (site in monitor_db.paused_sites(DB_PATH))
                monitor_db.set_testing(site, on, self.who, DB_PATH)
                if changed:
                    self.did("testing_on" if on else "testing_off", BY_TABLE[site]["name"])
                HUB.publish({"type": "checks"})   # other open pages refresh themselves
                return self.json({"site": site, "testing": on})
            if parts == ["api", "sites", "add"]:
                res = add_site.add(DB_PATH, body, self.who)
                if res["added"]:
                    self.did("site_add", res["name"], BY_TABLE[res["table"]]["url"])
                    HUB.publish({"type": "checks"})
                else:
                    self.did("site_add_failed", detail=f"{res['record']['url']} did not reply, so it was not added")
                return self.json(res)
            if parts == ["api", "sites", "remove"]:
                gone = BY_TABLE.get(body["site"]) if isinstance(body.get("site"), str) else None
                add_site.remove(DB_PATH, body.get("site"))
                if gone:
                    self.did("site_remove", gone["name"], gone["url"])
                HUB.publish({"type": "checks"})
                return self.json({"removed": body.get("site")})
            if parts == ["api", "diagnose"]:
                # read-only live look at one fixed website; nothing is saved
                if body.get("site") not in BY_TABLE:
                    return self.json({"error": "Unknown website"}, 400)
                if body["site"] in monitor_db.paused_sites(DB_PATH):
                    return self.json({"error": "Testing is switched off for this website."}, 400)
                site = BY_TABLE[body["site"]]
                if site.get("custom"):   # diagnose connects by itself: check where the address leads first
                    u = urlparse(site["url"])
                    allow = netguard.private_allowed(ENV)
                    try:
                        found = socket.getaddrinfo(u.hostname, u.port or 443, proto=socket.IPPROTO_TCP)
                    except OSError:
                        found = []
                    if any(not netguard.address_ok(f[4][0], allow) for f in found):
                        return self.json({"error": netguard.MESSAGE + "."}, 400)
                self.did("diagnose", site["name"])
                return self.json(diagnose.run(site))
            if parts[:2] == ["api", "mail"] and len(parts) == 3:
                if not MAIL_DRAFT:
                    return self.json({"error": "Mail draft is turned off"}, 404)
                return self.mail_post(parts[2], body)
            if parts[:2] == ["api", "users"]:
                return self.users_post(parts[2:], body)
            if parts[:2] == ["api", "auto"] or parts[:2] == ["api", "notify"]:
                return self.auto_post(parts, body)
            return self.json({"error": "Not found"}, 404)
        except ValueError as e:
            return self.json({"error": str(e)}, 400)
        except sqlite3.Error as e:
            sys.stderr.write(f"[dashboard] POST {path} database error: {e}\n")
            return self.json({"error": "Database error"}, 500)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception as e:  # a bug must still answer the page, not drop the connection
            sys.stderr.write(f"[dashboard] POST {path} failed: {type(e).__name__}: {e}\n")
            return self.json({"error": "The server could not do that. Please try again."}, 500)

    def healthz(self):
        ok = True
        try:
            con = db()
            if con is not None:
                con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                con.close()
        except sqlite3.Error:
            ok = False
        if SCHED is not None and SCHED.started and not SCHED.alive():
            ok = False
        return self.json({"ok": ok}, 200 if ok else 503)

    def do_HEAD(self):      # uptime services and proxies ask with HEAD: the same answer without the body
        if urlparse(self.path).path == "/api/events":
            return self.json({"error": "Use GET"}, 405)
        return self.do_GET()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/healthz":
            return self.healthz()
        if path in ("/login", "/login.css", "/login.js", "/theme.js") or path.startswith("/fonts/"):
            if path == "/login" and self.session_ok():  # already signed in
                self.send_response(302)
                self.send_header("Location", "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            rel = "login.html" if path == "/login" else path.lstrip("/")
            return self.static(WEB, rel)
        if not self.require_login():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        parts = [p for p in u.path.split("/") if p]
        try:
            if not parts:
                return self.static(WEB, "index.html")
            if parts[0] == "logos" and len(parts) == 2:
                return self.static(LOGOS, parts[1])
            if parts[0] == "api":
                if parts[1:] == ["overview"]:
                    return self.json(dict(api_overview(), me={"name": self.who, "admin": self.admin}))
                if parts[1:] == ["users"]:
                    if not self.admin:
                        return self.json({"error": "Only the admin can open this page."}, 403)
                    return self.json({"admin": self.user, "users": accounts.listing(DB_PATH)})
                if parts[1:] == ["activity"]:
                    size = min(max(whole(q, "size", 50), 5), 200)
                    return self.json(activity.listing(DB_PATH, q, whole(q, "page", 1), size))
                if parts[1:] == ["activity.csv"]:
                    body = activity.as_csv(DB_PATH, q, csv_safe)
                    if self.command == "GET":
                        self.did("download_activity")
                    return self.send(200, body, "text/csv; charset=utf-8", {
                        "Content-Disposition": f'attachment; filename="activity_{datetime.now():%Y%m%d_%H%M}.csv"'})
                if parts[1:] == ["events"]:
                    return self.events()
                if parts[1:] == ["manual", "runs"]:
                    site = q.get("site")
                    if site and site not in BY_TABLE:
                        return self.json({"error": "Unknown site"}, 404)
                    return self.json({"runs": RUNNER.list(site, q.get("limit") or 15),
                                      "active": RUNNER.active()})
                if len(parts) == 4 and parts[1:3] == ["manual", "run"] and parts[3].isdigit():
                    run = RUNNER.get(whole_id(parts[3]))
                    return self.json(run) if run else self.json({"error": "Unknown run"}, 404)
                if parts[1:2] == ["auto"] or parts[1:2] == ["notify"]:
                    return self.auto_get(parts)
                if len(parts) == 3 and parts[1] == "mail":
                    if not MAIL_DRAFT:
                        return self.json({"error": "Mail draft is turned off"}, 404)
                    data = api_mail(parts[2])
                    return self.json(data) if data else self.json({"error": "Unknown site"}, 404)
                if len(parts) == 3 and parts[1] == "site":
                    data = api_site(parts[2], q)
                    return self.json(data) if data else self.json({"error": "Unknown site"}, 404)
                if len(parts) == 3 and parts[1] == "rows":
                    if parts[2].endswith(".csv") and parts[2][:-4] in BY_TABLE:
                        t = parts[2][:-4]
                        name = f"{t}_{datetime.now():%Y%m%d_%H%M}.csv"
                        if self.command == "GET":
                            self.did("download", BY_TABLE[t]["name"])
                        return self.send(200, rows_csv(t, q), "text/csv; charset=utf-8",
                                         {"Content-Disposition": f'attachment; filename="{name}"'})
                    data = api_rows(parts[2], q)
                    return self.json(data) if data else self.json({"error": "Unknown site"}, 404)
                return self.json({"error": "Not found"}, 404)
            return self.static(WEB, "/".join(parts))
        except ValueError as e:     # e.g. a page size that is not a number
            return self.json({"error": str(e) or "Invalid request"}, 400)
        except sqlite3.Error as e:
            sys.stderr.write(f"[dashboard] GET {u.path} database error: {e}\n")
            return self.json({"error": "Database error"}, 500)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception as e:      # a bug must still answer the page, not drop the connection
            sys.stderr.write(f"[dashboard] GET {u.path} failed: {type(e).__name__}: {e}\n")
            if not getattr(self, "_headers_sent", False):
                return self.json({"error": "The server could not do that. Please try again."}, 500)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=ENV.get("DASHBOARD_HOST") or "127.0.0.1")
    ap.add_argument("--port", type=int, default=int(ENV.get("DASHBOARD_PORT") or 8080))
    ap.add_argument("--hash-password", action="store_true",
                    help="ask for a password, print the DASHBOARD_PASSWORD_HASH line for .env and exit")
    a = ap.parse_args()
    if a.hash_password:
        first = getpass.getpass("New dashboard password: ")
        if len(first) < 10 or first != getpass.getpass("Repeat it: "):
            sys.exit("Use at least 10 characters and type the same password twice.")
        print("DASHBOARD_PASSWORD_HASH=" + hash_password(first))
        return
    Handler.user = ENV.get("DASHBOARD_USER", "")
    Handler.password = ENV.get("DASHBOARD_PASSWORD", "")
    Handler.password_hash = ENV.get("DASHBOARD_PASSWORD_HASH", "")
    if not Handler.user or not (Handler.password or Handler.password_hash):
        sys.exit("DASHBOARD_USER and DASHBOARD_PASSWORD (or DASHBOARD_PASSWORD_HASH) must be set in .env "
                 "(login is required).")
    if Handler.password_hash:
        try:
            parse_hash(Handler.password_hash)
        except ValueError:
            sys.exit("DASHBOARD_PASSWORD_HASH is not valid. Make it with: dashboard.py --hash-password")
    elif len(Handler.password) < 10 or Handler.password.lower() in ("change-me", "changeme", "password", "admin"):
        sys.stderr.write("[dashboard] WARNING: DASHBOARD_PASSWORD is short or a well-known value. "
                         "Use a long, unique password (10+ characters).\n")
    if a.host not in ("127.0.0.1", "::1", "localhost"):
        sys.stderr.write("[dashboard] WARNING: reachable from the network over plain HTTP: the password and the session "
                         "cookie travel unencrypted. Set DASHBOARD_HOST=127.0.0.1 and put HTTPS (nginx) in front.\n")
    # Bind the port first: a second copy started by mistake must fail here, before it can touch the
    # tests (start-up marks unfinished manual and automatic runs as interrupted).
    srv = Server((a.host, a.port), Handler)
    if DB_PATH.exists():
        monitor_db.connect(DB_PATH).close()   # adds any table an older database is missing
        site_list.refresh(DB_PATH)
    # a test must never be stopped while its script is still within its own limits (see deadline.py)
    longest, longest_mail = (deadline.longest_run(ENV.get("TIMEOUT") or 15, m) for m in (False, True))
    add_site.TIMEOUT = max(add_site.TIMEOUT, longest)
    global RUNNER
    RUNNER = manual_tests.Runner(
        DB_PATH, HERE, HUB, max_parallel=int(ENV.get("MANUAL_PARALLEL") or 2),
        timeout=max(int(ENV.get("MANUAL_TIMEOUT") or 120), longest),
        retention_days=int(ENV.get("MANUAL_KEEP_DAYS") or 90))
    activity.setup(DB_PATH, {s["table"]: s["name"] for s in SITES}, int(ENV.get("ACTIVITY_KEEP_DAYS") or 365))
    manual_tests.watch_new_checks(HUB, DB_PATH)
    global SCHED
    SCHED = autotests.Scheduler(DB_PATH, HERE, HUB, env=dict(
        ENV, AUTO_TIMEOUT=max(int(ENV.get("AUTO_TIMEOUT") or 150), longest_mail)))
    if str(ENV.get("AUTO_ENABLED", "true")).strip().lower() not in ("0", "false", "no", "off"):
        SCHED.start()
    backup.start(DB_PATH, ENV.get("BACKUP_DIR") or HERE / "backups",
                 keep=int(ENV.get("BACKUP_KEEP") or 7), hour=int(ENV.get("BACKUP_HOUR") or 3))
    print(f"Dashboard on http://{a.host}:{a.port}  (database: {DB_PATH}"
          f"{'' if DB_PATH.exists() else ', not created yet'})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
