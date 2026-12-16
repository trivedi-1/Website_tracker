"""Normal users of the dashboard, created by the admin on the Users page.

The admin is the login in .env and is not stored here. A normal user can do everything on the dashboard except change
the Random test, the Scheduled test, the Email recipients and the users: those rules are in dashboard.py (ADMIN_ONLY).
"""
import re
import secrets
import sqlite3
from datetime import datetime
from pathlib import Path

import monitor_db

FMT = "%Y-%m-%d %H:%M:%S"
MIN_PASSWORD = 10


def _db(path):
    con = sqlite3.connect(str(path), timeout=10)
    con.row_factory = sqlite3.Row
    return con


def _one(path, where, value):
    """One user, or None (also when the database or its table does not exist yet)."""
    if not Path(path).exists():
        return None
    con = _db(path)
    try:
        return con.execute(f"SELECT * FROM dashboard_users WHERE {where}=?", (value,)).fetchone()
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            return None
        raise
    finally:
        con.close()


def find(path, username):
    return _one(path, "username", username)


def subject(row):
    """What the session cookie is signed for. The stamp changes with the password, so a reset or a removal ends every
    open session of that user. The line break keeps it apart from any admin name."""
    return f"user\n{row['id']}\n{row['stamp']}"


def from_subject(path, text):
    parts = text.split("\n")
    if len(parts) != 3 or parts[0] != "user" or not parts[1].isdigit():
        return None
    row = _one(path, "id", int(parts[1]))
    return row if row and secrets.compare_digest(row["stamp"], parts[2]) else None


def listing(path):
    if not Path(path).exists():
        return []
    con = _db(path)
    try:
        return [dict(r) for r in con.execute(
            "SELECT id, username, created_at FROM dashboard_users ORDER BY username COLLATE NOCASE")]
    finally:
        con.close()


def check_password(value):
    if not isinstance(value, str) or len(value) < MIN_PASSWORD:
        raise ValueError(f"The password needs at least {MIN_PASSWORD} characters")
    if len(value) > 200:
        raise ValueError("The password is too long (max 200 characters)")
    return value


def add(path, username, password, admin, make_hash):
    name = username.strip() if isinstance(username, str) else ""
    if not re.fullmatch(r"[A-Za-z0-9._@-]{3,60}", name):
        raise ValueError("The username needs 3 to 60 letters, numbers or . _ - @ (no spaces)")
    check_password(password)
    if name.lower() == admin.lower():
        raise ValueError("This username is already used by the admin")
    con = monitor_db.connect(path)
    try:
        with con:
            con.execute("INSERT INTO dashboard_users(username,password_hash,stamp,created_at) VALUES (?,?,?,?)",
                        (name, make_hash(password), secrets.token_hex(8), datetime.now().strftime(FMT)))
    except sqlite3.IntegrityError:
        raise ValueError("This username already exists")
    finally:
        con.close()
    return name


def _change(path, uid, sql, args):
    row = _one(path, "id", uid)
    if not row:
        raise ValueError("This user no longer exists")
    con = _db(path)
    try:
        with con:
            con.execute(sql, args + (uid,))
    finally:
        con.close()
    return row["username"]


def set_password(path, uid, password, make_hash):
    check_password(password)
    return _change(path, uid, "UPDATE dashboard_users SET password_hash=?, stamp=? WHERE id=?",
                   (make_hash(password), secrets.token_hex(8)))


def remove(path, uid):
    return _change(path, uid, "DELETE FROM dashboard_users WHERE id=?", ())
