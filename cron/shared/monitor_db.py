#!/usr/bin/env python3
"""Shared SQLite storage for all website monitors (Python 3 standard library only).

One database file (monitor.db in the project root, override with MONITOR_DB env var).
One table per website, every table has the SAME columns:

  id             INTEGER  auto id
  checked_at     TEXT     local time "YYYY-MM-DD HH:MM:SS"
  url            TEXT     URL that was checked
  status         TEXT     ONLINE / OFFLINE
  homepage_ok    INTEGER  1/0  test 1: HTTP 200
  http_code      INTEGER  HTTP status code (NULL if no response)
  http_reason    TEXT     e.g. "OK", "Timeout", "Connection error"
  response_ms    INTEGER  homepage response time
  check2_type    TEXT     "login" (login API test) or "content" (page text test)
  check2_ok      INTEGER  1/0  test 2 result
  check2_detail  TEXT     login message / expected text found
  check2_ms      INTEGER  test 2 response time (same as response_ms for content)
  error          TEXT     error text if any
  email_status   TEXT     sent / disabled / dry-run / failed: <reason>
  email_to       TEXT     recipients the email went to

Deployment rule (on any server):
  - monitor.db exists   -> it is reused; new rows are simply added to it.
  - monitor.db missing  -> the file (and its folder) is created, then all 9 tables.
  - a table is missing  -> only that table is created; existing ones are untouched.
  - a table is missing a column (older DB) -> the column is added; old rows are kept.
  Existing data is never deleted or overwritten.

Manual tests (started from the dashboard) never touch the 9 site tables. They are
stored in ONE extra table, manual_runs (one row per run: status, step, timings and the
same result fields as above). A script is told it is a manual run by the environment
variable ZEMBO_MANUAL_RUN=<run id>; save() then fills that row instead of adding a
cron-history row, so uptime numbers are never affected by manual tests.

Automatic tests (Scheduled / Random, run by dashboard/autotests.py) add more tables, all created
here with CREATE TABLE IF NOT EXISTS: auto_settings, auto_rounds, auto_runs, random_plan,
notify_recipients and notify_map. Those rounds run the normal scripts WITHOUT the manual variable,
so their results go to the 9 site tables like cron rows. The dashboard sets ZEMBO_AUTO_RUN=<auto_runs
id>; save() then also fills that auto_runs row (result, site row id, email status). A failure while
doing so is logged and never stops the monitor.

Run directly to set up / check the database and print row counts:
  python3 monitor_db.py
"""
import logging
import os
import re
import sqlite3
from pathlib import Path

DB_PATH = Path(os.environ.get("MONITOR_DB", Path(__file__).resolve().parent.parent.parent / "monitor.db"))

TABLES = ["e_notesheet", "vipatra", "gpi_website", "central_portal",
          "cugl_customer_care", "cugl_dpng_admin", "cugl_old_admin",
          "mt_mklick", "mirror", "afi_gold", "kavach", "kavach_admin"]

COLUMNS = """
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    checked_at    TEXT    NOT NULL,
    url           TEXT    NOT NULL,
    status        TEXT    NOT NULL,
    homepage_ok   INTEGER NOT NULL,
    http_code     INTEGER,
    http_reason   TEXT,
    response_ms   INTEGER,
    check2_type   TEXT,
    check2_ok     INTEGER,
    check2_detail TEXT,
    check2_ms     INTEGER,
    error         TEXT,
    email_status  TEXT,
    email_to      TEXT
"""
FIELDS = ["checked_at", "url", "status", "homepage_ok", "http_code", "http_reason",
          "response_ms", "check2_type", "check2_ok", "check2_detail", "check2_ms",
          "error", "email_status", "email_to"]


MANUAL_TABLE = "manual_runs"
MANUAL_ENV = "ZEMBO_MANUAL_RUN"
AUTO_ENV = "ZEMBO_AUTO_RUN"   # set by the dashboard's scheduler: the auto_runs row to fill in

# Automatic tests (dashboard Scheduled / Random pages) and who gets their emails. All additive.
AUTO_DDL = [
    "CREATE TABLE IF NOT EXISTS auto_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    # one row per round (= one history entry); UNIQUE claims a slot exactly once
    "CREATE TABLE IF NOT EXISTS auto_rounds (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, "
    "slot TEXT NOT NULL, planned_for TEXT NOT NULL, status TEXT NOT NULL, started_at TEXT, "
    "finished_at TEXT, total INTEGER, passed INTEGER, failed INTEGER, note TEXT, "
    "UNIQUE (kind, slot, planned_for))",
    # one row per website in a round
    "CREATE TABLE IF NOT EXISTS auto_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, round_id INTEGER NOT NULL, "
    "site TEXT NOT NULL, status TEXT NOT NULL, step TEXT, started_at TEXT, finished_at TEXT, "
    "exit_code INTEGER, result_status TEXT, http_code INTEGER, response_ms INTEGER, check2_ok INTEGER, "
    "error TEXT, email_status TEXT, email_to TEXT, site_row_id INTEGER)",
    "CREATE INDEX IF NOT EXISTS idx_auto_runs_round ON auto_runs(round_id)",
    "CREATE TABLE IF NOT EXISTS random_plan (id INTEGER PRIMARY KEY AUTOINCREMENT, window_start TEXT NOT NULL, "
    "window_end TEXT NOT NULL, planned_for TEXT NOT NULL, state TEXT NOT NULL, round_id INTEGER)",
    "CREATE TABLE IF NOT EXISTS notify_recipients (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "email TEXT NOT NULL UNIQUE, name TEXT, enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT)",
    "CREATE TABLE IF NOT EXISTS notify_map (recipient_id INTEGER NOT NULL, site TEXT NOT NULL, "
    "enabled INTEGER NOT NULL DEFAULT 1, PRIMARY KEY (recipient_id, site))",
    # websites whose testing is switched off on the dashboard: a row here means "do not test"
    "CREATE TABLE IF NOT EXISTS site_paused (site TEXT PRIMARY KEY, paused_at TEXT NOT NULL, paused_by TEXT)",
    # websites added on the dashboard; each gets its own result table custom_<id>. Removing one only sets
    # removed_at: its saved results stay, and its id is never used again.
    "CREATE TABLE IF NOT EXISTS custom_sites (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
    "org TEXT NOT NULL, url TEXT NOT NULL, expect_text TEXT, login_url TEXT, login_expect TEXT, "
    "added_at TEXT, added_by TEXT, removed_at TEXT)",
    # the Activity page: one row per thing done on the dashboard. run_ids: the manual_runs it started
    "CREATE TABLE IF NOT EXISTS activity_log (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, "
    "user TEXT, ip TEXT, action TEXT NOT NULL, site TEXT, detail TEXT, run_ids TEXT)",
    "CREATE INDEX IF NOT EXISTS idx_activity_at ON activity_log(at)",
    # normal users of the dashboard (the admin is the login in .env); stamp: changes to end their open sessions
    "CREATE TABLE IF NOT EXISTS dashboard_users (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "username TEXT NOT NULL UNIQUE COLLATE NOCASE, password_hash TEXT NOT NULL, stamp TEXT NOT NULL, created_at TEXT)",
]
CUSTOM_PREFIX = "custom_"
MAX_CUSTOM = 50
ADDED_STATUS = "not sent (first test)"   # email_status of the result saved while adding a website
MANUAL_DDL = """
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    site          TEXT    NOT NULL,
    status        TEXT    NOT NULL,
    step          TEXT,
    requested_at  TEXT    NOT NULL,
    started_at    TEXT,
    finished_at   TEXT,
    triggered_by  TEXT,
    exit_code     INTEGER,
    result_status TEXT,
    url           TEXT,
    homepage_ok   INTEGER,
    http_code     INTEGER,
    http_reason   TEXT,
    response_ms   INTEGER,
    check2_type   TEXT,
    check2_ok     INTEGER,
    check2_detail TEXT,
    check2_ms     INTEGER,
    error         TEXT
"""
# record key -> manual_runs column (only "status" differs: it is the run state there)
MANUAL_RESULT = {"status": "result_status", "url": "url", "homepage_ok": "homepage_ok",
                 "http_code": "http_code", "http_reason": "http_reason",
                 "response_ms": "response_ms", "check2_type": "check2_type",
                 "check2_ok": "check2_ok", "check2_detail": "check2_detail",
                 "check2_ms": "check2_ms", "error": "error"}

# Everything the monitors and the dashboard create (database, logs, backups) lists email recipients or
# outage history: private to the account that runs them, however they were started (cron, service, hand).
os.umask(0o077)

log = logging.getLogger("monitor_db")

# Settings only the dashboard needs. The monitor scripts never read them, so a test the dashboard
# starts does not inherit them (a script's log or crash report can then never contain the login).
DASHBOARD_ONLY_ENV = ("DASHBOARD_USER", "DASHBOARD_PASSWORD", "DASHBOARD_PASSWORD_HASH")


def child_env(**extra):
    """The environment for a monitor script started by the dashboard: this process's environment
    without the dashboard login, plus `extra`."""
    env = {k: v for k, v in os.environ.items() if k not in DASHBOARD_ONLY_ENV}
    env.update(extra)
    return env

# (name, type) for every column except id, used to add columns missing from an older DB.
_COL_DEFS = [(m.group(1), m.group(2)) for m in
             re.finditer(r"^\s*(\w+)\s+(INTEGER|TEXT)", COLUMNS, re.M) if m.group(1) != "id"]


def connect(path=None):
    """Open the database, creating the file/tables/columns only if they are missing."""
    path = Path(path or DB_PATH)
    is_new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    try:  # WAL: the dashboard, cron scripts and manual runs can read/write at the same time
        con.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:
        pass
    con.execute("PRAGMA busy_timeout=30000")
    if is_new:
        log.info("Database not found, created new file: %s", path)
    # it lists the email recipients: private to this account (cron and the dashboard run as the same user).
    # Also tightens a database created before this rule.
    for f in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        try:
            if f.stat().st_mode & 0o077:
                os.chmod(f, 0o600)
        except OSError:
            pass
    with con:
        existing = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        con.execute(next(d for d in AUTO_DDL if "custom_sites" in d))
        added = [f"{CUSTOM_PREFIX}{int(r[0])}" for r in
                 con.execute("SELECT id FROM custom_sites WHERE removed_at IS NULL")]
        for t in TABLES + added:
            if t not in existing:
                con.execute(f"CREATE TABLE {t} ({COLUMNS})")
                if not is_new:
                    log.info("Table '%s' was missing, created it", t)
            else:
                have = {r[1] for r in con.execute(f"PRAGMA table_info({t})")}
                for name, typ in _COL_DEFS:
                    if name not in have:
                        con.execute(f"ALTER TABLE {t} ADD COLUMN {name} {typ}")
                        log.info("Table '%s': added missing column '%s'", t, name)
            con.execute(f"CREATE INDEX IF NOT EXISTS idx_{t}_checked_at ON {t}(checked_at)")
        con.execute(f"CREATE TABLE IF NOT EXISTS {MANUAL_TABLE} ({MANUAL_DDL})")
        con.execute(f"CREATE INDEX IF NOT EXISTS idx_{MANUAL_TABLE}_site ON {MANUAL_TABLE}(site, id)")
        # dashboard "Mail draft" page: saved recipients per site and a log of mails sent by hand
        con.execute("CREATE TABLE IF NOT EXISTS mail_recipients ("
                    "site TEXT NOT NULL, email TEXT NOT NULL, added_at TEXT, PRIMARY KEY (site, email))")
        con.execute("CREATE TABLE IF NOT EXISTS mail_log (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "site TEXT NOT NULL, sent_at TEXT NOT NULL, recipients TEXT, subject TEXT, "
                    "status TEXT, error TEXT, sent_by TEXT)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_mail_log_site ON mail_log(site, id)")
        for ddl in AUTO_DDL:
            con.execute(ddl)
    return con


def custom_sites(path=None):
    """The websites added on the dashboard (and not removed), oldest first."""
    path = Path(path or DB_PATH)
    if not path.exists():
        return []
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute("SELECT * FROM custom_sites WHERE removed_at IS NULL ORDER BY id").fetchall()
        return [dict(r, table=f"{CUSTOM_PREFIX}{r['id']}") for r in rows]
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            return []
        raise
    finally:
        con.close()


def all_tables(path=None):
    """Every website's result table: the built-in ones and the added ones."""
    return TABLES + [s["table"] for s in custom_sites(path)]


def add_custom(site, user="", path=None):
    """Register one website and create its result table. Returns the table name."""
    con = connect(path)
    try:
        with con:
            if con.execute("SELECT COUNT(*) FROM custom_sites WHERE removed_at IS NULL").fetchone()[0] >= MAX_CUSTOM:
                raise ValueError(f"At most {MAX_CUSTOM} websites can be added.")
            cur = con.execute(
                "INSERT INTO custom_sites (name, org, url, expect_text, login_url, login_expect, added_at, added_by) "
                "VALUES (?, ?, ?, ?, ?, ?, datetime('now', 'localtime'), ?)",
                [site.get(k) for k in ("name", "org", "url", "expect_text", "login_url", "login_expect")]
                + [user[:60]])
            table = f"{CUSTOM_PREFIX}{cur.lastrowid}"
    finally:
        con.close()
    connect(path).close()   # creates the new table
    return table


def remove_custom(table, path=None):
    """Take an added website off the dashboard. Its saved results are kept."""
    if table not in {s["table"] for s in custom_sites(path)}:
        raise ValueError("Only a website you added can be removed.")
    con = connect(path)
    try:
        with con:
            con.execute("UPDATE custom_sites SET removed_at=datetime('now', 'localtime') WHERE id=?",
                        (int(table[len(CUSTOM_PREFIX):]),))
            con.execute("DELETE FROM site_paused WHERE site=?", (table,))
            con.execute("DELETE FROM notify_map WHERE site=?", (table,))
    finally:
        con.close()


def paused_sites(path=None):
    """Tables of the websites whose testing is switched off on the dashboard."""
    path = Path(path or DB_PATH)
    if not path.exists():
        return set()
    con = sqlite3.connect(path, timeout=30)
    try:
        return {r[0] for r in con.execute("SELECT site FROM site_paused")}
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):   # a database from before the switch existed
            return set()
        raise
    finally:
        con.close()


def testing_off(table, path=None):
    """For the monitor scripts: a database problem must never stop a check, so it counts as "on"."""
    try:
        return table in paused_sites(path)
    except sqlite3.Error as e:
        log.error("Could not read the testing switch: %s", e)
        return False


def set_testing(table, on, user="", path=None):
    if table not in TABLES and table not in all_tables(path):
        raise ValueError("Unknown website")
    con = connect(path)
    try:
        with con:
            if on:
                con.execute("DELETE FROM site_paused WHERE site=?", (table,))
            else:
                con.execute("INSERT OR REPLACE INTO site_paused(site, paused_at, paused_by) "
                            "VALUES (?, datetime('now', 'localtime'), ?)", (table, user[:60]))
    finally:
        con.close()


def save(table, record, path=None):
    """Append one run's result to the site's table (never deletes existing rows)."""
    if table not in TABLES and table not in all_tables(path):
        raise ValueError(f"Unknown table: {table}")
    run_id = os.environ.get(MANUAL_ENV)
    if run_id:  # started from the dashboard: record on the manual run, not in cron history
        return save_manual(int(run_id), table, record, path)
    con = connect(path)
    try:
        with con:
            cur = con.execute(f"INSERT INTO {table} ({', '.join(FIELDS)}) VALUES "
                              f"({', '.join('?' * len(FIELDS))})",
                              [record.get(f) for f in FIELDS])
            auto_id = os.environ.get(AUTO_ENV)
            if auto_id and auto_id.isdigit():  # started by the scheduler: tell its auto_runs row
                try:
                    con.execute("UPDATE auto_runs SET result_status=?, http_code=?, response_ms=?, "
                                "check2_ok=?, error=?, email_status=?, email_to=?, site_row_id=? "
                                "WHERE id=? AND site=?",
                                (record.get("status"), record.get("http_code"), record.get("response_ms"),
                                 record.get("check2_ok"), record.get("error"), record.get("email_status"),
                                 record.get("email_to"), cur.lastrowid, int(auto_id), table))
                except sqlite3.Error as e:  # never let this stop the monitor
                    log.error("auto_runs update failed: %s", e)
    finally:
        con.close()


def save_manual(run_id, table, record, path=None):
    """Attach one manual run's result to its manual_runs row (site tables are untouched)."""
    cols = list(MANUAL_RESULT.values())
    con = connect(path)
    try:
        with con:
            cur = con.execute(
                f"UPDATE {MANUAL_TABLE} SET " + ", ".join(f"{c}=?" for c in cols) +
                " WHERE id=? AND site=?",
                [record.get(k) for k in MANUAL_RESULT] + [run_id, table])
            if cur.rowcount != 1:
                raise ValueError(f"Manual run {run_id} for '{table}' not found")
    finally:
        con.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    con = connect()
    print(f"Database: {DB_PATH}")
    for t in all_tables():
        n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        last = con.execute(f"SELECT checked_at, status FROM {t} ORDER BY id DESC LIMIT 1").fetchone()
        print(f"  {t:20s} rows={n:<5d} last={last[0] + ' ' + last[1] if last else '-'}")
    con.close()
