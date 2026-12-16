"""The Activity page: a history of what was done on the dashboard (who, when, from where, what changed).

One row per action in the `activity_log` table. Only finished actions are written, never passwords or what was
typed as a user name at a failed sign-in. Recording must never stop the action itself: a database problem here is
written to the server log and the action still succeeds.
"""
import csv
import io
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

FMT = "%Y-%m-%d %H:%M:%S"
MAX_ROWS = 100_000      # a flood of failed sign-ins must not fill the disk
# action: (group, what the page says)
ACTIONS = {
    "login": ("signin", "Signed in"),
    "login_failed": ("signin", "Failed sign-in"),
    "logout": ("signin", "Signed out"),
    "test": ("tests", "Ran a test"),
    "test_all": ("tests", "Tested all websites"),
    "diagnose": ("tests", "Checked why it is down"),
    "site_add": ("websites", "Added a website"),
    "site_add_failed": ("websites", "Tried to add a website"),
    "site_remove": ("websites", "Removed a website"),
    "testing_on": ("websites", "Switched testing on"),
    "testing_off": ("websites", "Switched testing off"),
    "scheduled": ("settings", "Changed Scheduled test"),
    "random": ("settings", "Changed Random test"),
    "recipient_add": ("emails", "Added a recipient"),
    "recipient_change": ("emails", "Changed a recipient"),
    "recipient_remove": ("emails", "Removed a recipient"),
    "recipient_sites": ("emails", "Changed who gets emails"),
    "mail_recipients": ("emails", "Saved mail recipients"),
    "mail_send": ("emails", "Sent a mail"),
    "mail_failed": ("emails", "Mail could not be sent"),
    "user_add": ("users", "Added a user"),
    "user_password": ("users", "Set a user's password"),
    "user_remove": ("users", "Removed a user"),
    "download": ("downloads", "Downloaded checks (CSV)"),
    "download_activity": ("downloads", "Downloaded the activity history (CSV)"),
}
GROUPS = {g for g, _ in ACTIONS.values()}
_last_purge = {}
_lock = threading.Lock()


def _db(path):
    con = sqlite3.connect(str(path), timeout=5)
    con.row_factory = sqlite3.Row
    return con


def record(path, action, user="", ip="", site="", detail="", runs=()):
    try:
        if not Path(path).exists():
            return
        con = _db(path)
        try:
            with con:
                con.execute("INSERT INTO activity_log(at,user,ip,action,site,detail,run_ids) VALUES (?,?,?,?,?,?,?)",
                            (datetime.now().strftime(FMT), user, ip, action, str(site or "")[:200],
                             str(detail or "")[:600], ",".join(str(r) for r in runs)))
        finally:
            con.close()
    except sqlite3.Error as e:
        sys.stderr.write(f"[activity] could not record {action}: {e}\n")


def setup(path, names, keep_days=365):
    """Start-up: bring in what older versions already saved (once), then delete old rows now and every day."""
    with _lock:
        started = str(path) in _last_purge
        _last_purge[str(path)] = keep_days
    _backfill(path, names)
    _purge(path, keep_days)
    if not started:
        def daily():
            while True:
                time.sleep(86400)
                _purge(path, _last_purge[str(path)])
        threading.Thread(target=daily, daemon=True, name="activity-purge").start()


def _purge(path, keep_days):
    try:
        if not Path(path).exists():
            return
        con = _db(path)
        try:
            with con:
                con.execute("DELETE FROM activity_log WHERE at < ?",
                            ((datetime.now() - timedelta(days=max(1, keep_days))).strftime(FMT),))
                con.execute("DELETE FROM activity_log WHERE id <= (SELECT MAX(id) FROM activity_log) - ?", (MAX_ROWS,))
        finally:
            con.close()
    except sqlite3.Error as e:
        sys.stderr.write(f"[activity] clean-up failed: {e}\n")


def _backfill(path, names):
    """Manual tests, added/removed websites and switched-off websites were already stored with a user name and a
    time before this page existed. Copy them in once, so the history does not start empty."""
    try:
        if not Path(path).exists():
            return
        con = _db(path)
        try:
            with con:
                # claimed first, in the same transaction: two dashboards starting together copy it once
                if not con.execute("INSERT OR IGNORE INTO auto_settings(key,value) VALUES ('activity_backfill','1')").rowcount:
                    return
                rows = []
                custom = {f"custom_{r['id']}": r for r in con.execute("SELECT * FROM custom_sites")}
                name = lambda t: custom[t]["name"] if t in custom else names.get(t, t)
                for r in con.execute("SELECT id, site, requested_at, triggered_by FROM manual_runs"):
                    rows.append((r["requested_at"], r["triggered_by"] or "", "test", name(r["site"]), "", str(r["id"])))
                for r in custom.values():
                    if r["added_at"]:
                        rows.append((r["added_at"], r["added_by"] or "", "site_add", r["name"], r["url"], ""))
                    if r["removed_at"]:
                        rows.append((r["removed_at"], "", "site_remove", r["name"], r["url"], ""))
                for r in con.execute("SELECT site, paused_at, paused_by FROM site_paused"):
                    rows.append((r["paused_at"], r["paused_by"] or "", "testing_off", name(r["site"]), "", ""))
                con.executemany("INSERT INTO activity_log(at,user,action,site,detail,run_ids) VALUES (?,?,?,?,?,?)",
                                sorted(rows))
        finally:
            con.close()
    except sqlite3.Error as e:
        sys.stderr.write(f"[activity] could not read the older history: {e}\n")


def _where(q):
    where, args = [], []
    if q.get("group") in GROUPS:
        acts = [a for a, (g, _) in ACTIONS.items() if g == q["group"]]
        where.append(f"action IN ({','.join('?' * len(acts))})")
        args += acts
    if q.get("from"):
        where.append("at >= ?")
        args.append(q["from"][:10] + " 00:00:00")
    if q.get("to"):
        where.append("at <= ?")
        args.append(q["to"][:10] + " 23:59:59")
    text = (q.get("q") or "").strip()[:100]
    if text:
        like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        acts = [a for a, (_, label) in ACTIONS.items() if text.lower() in label.lower()]
        where.append("(site LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\' OR user LIKE ? ESCAPE '\\' OR ip LIKE ? ESCAPE '\\'"
                     + (f" OR action IN ({','.join('?' * len(acts))})" if acts else "") + ")")
        args += [like] * 4 + acts
    return ("WHERE " + " AND ".join(where)) if where else "", args


def _shape(con, rows):
    """Add the label, and the result of the tests a row started (read live, so it fills in when they finish)."""
    out, ids = [], set()
    for r in rows:
        d = dict(r)
        d["runs"] = [int(i) for i in (d.pop("run_ids") or "").split(",") if i]
        d["group"], d["label"] = ACTIONS.get(d["action"], ("", d["action"]))
        ids.update(d["runs"])
        out.append(d)
    status, ids = {}, sorted(ids)
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        status.update(con.execute(f"SELECT id, status FROM manual_runs WHERE id IN ({','.join('?' * len(part))})", part).fetchall())
    for d in out:
        st = [status[i] for i in d.pop("runs") if i in status]     # old test rows are deleted after MANUAL_KEEP_DAYS
        busy = sum(s in ("queued", "running") for s in st)
        d["result"] = {"total": len(st), "passed": st.count("passed"), "running": busy,
                       "failed": st.count("failed"), "other": len(st) - busy - st.count("passed") - st.count("failed")} if st else None
    return out


def listing(path, q, page, size):
    if not Path(path).exists():
        return {"total": 0, "rows": [], "page": 1, "pages": 1, "size": size}
    con = _db(path)
    try:
        where, args = _where(q)
        total = con.execute(f"SELECT COUNT(*) FROM activity_log {where}", args).fetchone()[0]
        pages = max(1, -(-total // size))
        page = min(max(page, 1), pages)
        rows = con.execute(f"SELECT * FROM activity_log {where} ORDER BY at DESC, id DESC LIMIT ? OFFSET ?",
                           args + [size, (page - 1) * size]).fetchall()
        return {"total": total, "rows": _shape(con, rows), "page": page, "pages": pages, "size": size}
    finally:
        con.close()


def result_text(r):
    if not r:
        return ""
    if r["running"]:
        return "Running"
    if r["total"] == 1:
        return "Passed" if r["passed"] else "Failed" if r["failed"] else "Could not finish"
    return f"{r['passed']} of {r['total']} passed"


def as_csv(path, q, safe):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["time", "user", "ip", "action", "website", "details", "result"])
    if Path(path).exists():
        con = _db(path)
        try:
            where, args = _where(q)
            rows = con.execute(f"SELECT * FROM activity_log {where} ORDER BY at DESC, id DESC", args).fetchall()
            for d in _shape(con, rows):
                w.writerow([safe(v) for v in (d["at"], d["user"], d["ip"], d["label"], d["site"], d["detail"],
                                              result_text(d["result"]))])
        finally:
            con.close()
    return buf.getvalue().encode("utf-8")


# ---------------------------------------------------------------- "what changed", in words
def _on(v):
    return "on" if v else "off"


def scheduled_changes(old, new):
    out = []
    if old["enabled"] != new["enabled"]:
        out.append(f"turned {_on(new['enabled'])}")
    before = {s["id"]: s for s in old["slots"]}
    for s in new["slots"]:
        o = before.get(s["id"], s)
        if o["time"] != s["time"]:
            out.append(f"{s['label']} {o['time']} to {s['time']}")
        if o["enabled"] != s["enabled"]:
            out.append(f"{s['label']} {_on(s['enabled'])}")
    return ", ".join(out)


def random_changes(old, new):
    out = []
    if old["enabled"] != new["enabled"]:
        out.append(f"turned {_on(new['enabled'])}")
    if old["count"] != new["count"]:
        out.append(f"number of tests {old['count']} to {new['count']}")
    if old["interval_hours"] != new["interval_hours"]:
        out.append(f"interval {old['interval_hours']} h to {new['interval_hours']} h")
    return ", ".join(out)
