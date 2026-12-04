#!/usr/bin/env python3
"""Shared SQLite storage for all website monitors (Python 3 standard library only).

One database file (monitor.db next to this file, override with MONITOR_DB env var).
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

Run directly to set up / check the database and print row counts:
  python3 monitor_db.py
"""
import logging
import os
import re
import sqlite3
from pathlib import Path

DB_PATH = Path(os.environ.get("MONITOR_DB", Path(__file__).resolve().parent / "monitor.db"))

TABLES = ["e_notesheet", "vipatra", "gpi_website", "central_portal",
          "cugl_customer_care", "cugl_dpng_admin", "cugl_old_admin",
          "mt_mklick", "mirror"]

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


log = logging.getLogger("monitor_db")

# (name, type) for every column except id, used to add columns missing from an older DB.
_COL_DEFS = [(m.group(1), m.group(2)) for m in
             re.finditer(r"^\s*(\w+)\s+(INTEGER|TEXT)", COLUMNS, re.M) if m.group(1) != "id"]


def connect(path=None):
    """Open the database, creating the file/tables/columns only if they are missing."""
    path = Path(path or DB_PATH)
    is_new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    if is_new:
        log.info("Database not found, created new file: %s", path)
    with con:
        existing = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in TABLES:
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
    return con


def save(table, record, path=None):
    """Append one run's result to the site's table (never deletes existing rows)."""
    if table not in TABLES:
        raise ValueError(f"Unknown table: {table}")
    con = connect(path)
    try:
        with con:
            con.execute(f"INSERT INTO {table} ({', '.join(FIELDS)}) VALUES "
                        f"({', '.join('?' * len(FIELDS))})",
                        [record.get(f) for f in FIELDS])
    finally:
        con.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    con = connect()
    print(f"Database: {DB_PATH}")
    for t in TABLES:
        n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        last = con.execute(f"SELECT checked_at, status FROM {t} ORDER BY id DESC LIMIT 1").fetchone()
        print(f"  {t:20s} rows={n:<5d} last={last[0] + ' ' + last[1] if last else '-'}")
    con.close()
