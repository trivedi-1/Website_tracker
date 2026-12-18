"""Add or remove a website from the dashboard (Python 3 standard library only).

The two tests are run by cron/monitors/custom_monitor.py in a subprocess, the same code that
tests the website afterwards. A website that gives no reply at all is not added unless the
user says to add it anyway (it may simply be down).
"""
import json
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cron" / "shared"))
import monitor_db
import netguard
import notify
import site_logo
import sites

SCRIPT = Path(__file__).resolve().parent.parent / "cron" / "monitors" / "custom_monitor.py"
TIMEOUT = 150   # both tests with their retries, even against a website that answers very slowly
_slots = threading.Semaphore(2)
_save = threading.Lock()


def _text(value, limit, what):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{what} must be text")
    value = " ".join(value.split())
    if len(value) > limit:
        raise ValueError(f"{what} is too long (max {limit} characters)")
    if not value.isprintable():
        raise ValueError(f"{what} contains characters that are not allowed")
    return value


def clean_url(value, what="Website address"):
    url = _text(value, 500, what)
    if not url:
        raise ValueError(f"Enter the {what.lower()}")
    if " " in url:
        raise ValueError(f"{what} must not contain spaces")
    if "://" not in url:
        url = "https://" + url
    try:
        u = urlsplit(url)
        u.port                      # raises for a port that is not a number
    except ValueError:
        raise ValueError(f"{what} is not a valid address")
    if u.scheme.lower() not in ("http", "https") or not u.hostname or "." not in u.hostname and ":" not in u.hostname:
        raise ValueError(f"{what} must be a web address such as https://www.example.com")
    if u.username or u.password:
        raise ValueError(f"{what} must not contain a user name or password")
    return url


def _same(url):
    u = urlsplit(url)
    return (u.scheme.lower(), u.netloc.lower(), u.path.rstrip("/"), u.query, u.fragment.rstrip("/"))


def clean(body):
    site = {"url": clean_url(body.get("url")), "name": _text(body.get("name"), 60, "Name"),
            "org": _text(body.get("org"), 60, "Group") or "Added websites",
            "expect_text": _text(body.get("expect_text"), 120, "Page text"),
            "login_url": _text(body.get("login_url"), 500, "Login API address"),
            "login_expect": _text(body.get("login_expect"), 120, "Login reply text")}
    if site["login_url"]:
        site["login_url"] = clean_url(site["login_url"], "Login API address")
        if not site["login_expect"]:
            raise ValueError("Enter the text the login API replies with")
    elif site["login_expect"]:
        raise ValueError("Enter the login API address too")
    return site


def _duplicate(url):
    return next((s for s in sites.SITES if _same(s["url"]) == _same(url)), None)


def probe(db_path, site):
    if not _slots.acquire(blocking=False):
        raise ValueError("Other websites are being tested for adding. Try again in a minute.")
    try:
        env = monitor_db.child_env(PYTHONUNBUFFERED="1", MONITOR_DB=str(db_path))
        try:
            p = subprocess.run([sys.executable, str(SCRIPT), "--probe"], input=json.dumps(site), env=env,
                               capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            raise ValueError("The test took too long and was stopped. Please try again.")
        for line in reversed(p.stdout.splitlines()):
            if line.startswith("RESULT "):
                return json.loads(line[7:])
        sys.stderr.write(f"[dashboard] website test failed: {p.stderr[-500:]}\n")
        raise ValueError("The test could not run. See the server log.")
    finally:
        _slots.release()


def add(db_path, body, user=""):
    site = clean(body)
    known = _duplicate(site["url"])
    if known:
        raise ValueError(f"This address is already monitored as \"{known['name']}\".")
    result = probe(db_path, site)
    record = result["record"]
    shown = {"record": record, "second": result["second"]}
    if record["error"] and "private or internal network" in record["error"]:
        raise ValueError("This address points to a private or internal network, which is not allowed.")
    if record["http_code"] is None and body.get("force") is not True:
        return dict(shown, added=False)
    title = result["title"] if record["http_code"] == 200 else ""
    host = urlsplit(site["url"]).hostname
    readable = "".join(c for c in title if c.isprintable())[:60].strip()   # the name goes into email headers
    site["name"] = site["name"] or readable or (host[4:] if host.startswith("www.") else host)[:60]
    if not site["login_url"] and not site["expect_text"] and title:
        site["expect_text"] = title     # from now on the page must still show its own title
    with _save:
        if _duplicate(site["url"]):
            raise ValueError("This address is already monitored.")
        table = monitor_db.add_custom(site, user, db_path)
        record["email_status"] = monitor_db.ADDED_STATUS
        monitor_db.save(table, record, db_path)
        notify.add_site(db_path, table)
        site_logo.fetch(site["url"], table, netguard.private_allowed())
        sites.refresh(db_path)
    return dict(shown, added=True, table=table, name=site["name"], expect_text=site["expect_text"])


def remove(db_path, table):
    with _save:
        if not isinstance(table, str):
            raise ValueError("Unknown website")
        monitor_db.remove_custom(table, db_path)
        sites.refresh(db_path)
