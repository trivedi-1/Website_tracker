"""Who receives the emails of the automatic (Scheduled / Random) tests. Stdlib only.

Two small tables in monitor.db (created by monitor_db.connect()):
  notify_recipients  one row per address (email, optional name, enabled)
  notify_map         recipient x website on/off  (a website = a "client")

A website's recipients = recipients that are enabled AND ticked for that website. The first
time the dashboard starts, the addresses in .env MAIL_TO are imported once (ticked for every
website) so the default recipient works straight away and can then be changed on the page.
Nothing here sends mail: the monitor script sends it, to the list computed here.
"""
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cron" / "shared"))
import monitor_db
import mail_drafts
from sites import BY_TABLE, SITES

FMT = "%Y-%m-%d %H:%M:%S"
# Addresses reserved for examples (RFC 2606): the placeholders in .env.example. Importing them as real
# recipients would just produce bounce-back mails, so seed() leaves them out.
PLACEHOLDER_DOMAINS = ("example.com", "example.org", "example.net")


@contextmanager
def _db(path):
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=30000")
    try:
        with con:
            yield con
    finally:
        con.close()


def as_bool(v, what="enabled"):
    """Only a real true/false counts: the text "no" must not be read as on."""
    if isinstance(v, bool):
        return v
    raise ValueError(f"'{what}' must be true or false")


def _now():
    return datetime.now().strftime(FMT)


def seed(path, mail_to):
    """Import .env MAIL_TO once (idempotent: remembered in auto_settings)."""
    monitor_db.connect(path).close()
    with _db(path) as con:
        if con.execute("SELECT 1 FROM auto_settings WHERE key='notify_seeded'").fetchone():
            return 0
        n = 0
        for a in mail_drafts.split_addresses(mail_to):
            try:
                a = mail_drafts.clean_recipients([a])[0]
            except (ValueError, IndexError):
                continue
            if a.rsplit("@", 1)[-1] in PLACEHOLDER_DOMAINS:
                continue
            n += _insert(con, a, "Default (.env)") is not None
        con.execute("INSERT OR REPLACE INTO auto_settings(key,value) VALUES ('notify_seeded', '1')")
        return n


def _insert(con, email, name):
    cur = con.execute("INSERT OR IGNORE INTO notify_recipients(email,name,enabled,created_at) "
                      "VALUES (?,?,1,?)", (email, name or "", _now()))
    if cur.rowcount != 1:
        return None
    rid = cur.lastrowid
    con.executemany("INSERT OR IGNORE INTO notify_map(recipient_id,site,enabled) VALUES (?,?,1)",
                    [(rid, s["table"]) for s in SITES])
    return rid


def add_site(path, table):
    """A newly added website is ticked for every recipient, like the built-in ones."""
    with _db(path) as con:
        con.execute("INSERT OR IGNORE INTO notify_map(recipient_id,site,enabled) "
                    "SELECT id, ?, 1 FROM notify_recipients", (table,))


def recipients_for(path, site):
    """Addresses that get the automatic-test email of one website."""
    with _db(path) as con:
        return [r[0] for r in con.execute(
            "SELECT r.email FROM notify_recipients r JOIN notify_map m ON m.recipient_id = r.id "
            "WHERE m.site = ? AND m.enabled = 1 AND r.enabled = 1 ORDER BY r.id", (site,))]


def overview(path):
    """Everything the Email recipients page shows."""
    with _db(path) as con:
        recs = [dict(r) for r in con.execute("SELECT * FROM notify_recipients ORDER BY id")]
        maps = {}
        for m in con.execute("SELECT recipient_id, site, enabled FROM notify_map"):
            maps.setdefault(m["recipient_id"], {})[m["site"]] = bool(m["enabled"])
    for r in recs:
        r["enabled"] = bool(r["enabled"])
        r["sites"] = {s["table"]: maps.get(r["id"], {}).get(s["table"], False) for s in SITES}
    sites = []
    for s in SITES:
        to = [r["email"] for r in recs if r["enabled"] and r["sites"][s["table"]]]
        sites.append({"table": s["table"], "name": s["name"], "org": s["org"], "recipients": to})
    return {"recipients": recs, "sites": sites}


def add(path, email, name=""):
    if not isinstance(email, str) or not isinstance(name or "", str):
        raise ValueError("Enter an email address (text)")
    email = mail_drafts.clean_recipients([email])
    if not email:
        raise ValueError("Enter an email address")
    name = (name or "").strip()
    if len(name) > 80:
        raise ValueError("Name is too long (max 80 characters)")
    with _db(path) as con:
        if _insert(con, email[0], name) is None:
            raise ValueError(f"{email[0]} is already in the list")
    return overview(path)


def email_of(path, rid):
    """The address of one recipient ("" when there is none), for the Activity page."""
    with _db(path) as con:
        r = con.execute("SELECT email FROM notify_recipients WHERE id=?", (rid,)).fetchone()
    return r["email"] if r else ""


def _exists(con, rid):
    if not con.execute("SELECT 1 FROM notify_recipients WHERE id=?", (rid,)).fetchone():
        raise ValueError("Unknown recipient")


def update(path, rid, enabled=None, name=None):
    with _db(path) as con:
        _exists(con, rid)
        if enabled is not None:
            con.execute("UPDATE notify_recipients SET enabled=? WHERE id=?", (1 if as_bool(enabled) else 0, rid))
        if name is not None:
            if not isinstance(name, str):
                raise ValueError("Name must be text")
            name = name.strip()
            if len(name) > 80:
                raise ValueError("Name is too long (max 80 characters)")
            con.execute("UPDATE notify_recipients SET name=? WHERE id=?", (name, rid))
    return overview(path)


def delete(path, rid):
    with _db(path) as con:
        _exists(con, rid)
        con.execute("DELETE FROM notify_map WHERE recipient_id=?", (rid,))
        con.execute("DELETE FROM notify_recipients WHERE id=?", (rid,))
    return overview(path)


def set_map(path, rid, site, enabled):
    """Tick/untick one website for one recipient; site="*" does all websites at once."""
    enabled = as_bool(enabled)
    if site != "*" and site not in BY_TABLE:
        raise ValueError("Unknown website")
    with _db(path) as con:
        _exists(con, rid)
        for t in ([s["table"] for s in SITES] if site == "*" else [site]):
            # (no "ON CONFLICT ... DO UPDATE": that needs SQLite 3.24+, older servers still run in the wild)
            con.execute("INSERT OR IGNORE INTO notify_map(recipient_id,site,enabled) VALUES (?,?,?)",
                        (rid, t, 1 if enabled else 0))
            con.execute("UPDATE notify_map SET enabled=? WHERE recipient_id=? AND site=?",
                        (1 if enabled else 0, rid, t))
    return overview(path)
