"""Mail draft for the dashboard: build, preview and send a site's status email by hand.

Uses the same HTML design as the monitor scripts (cron/shared/email_template.py) and the same
SMTP settings from .env. Nothing here runs on a schedule; a mail is only sent when someone
presses Send on the site's "Mail draft" page. Python 3 standard library only.
"""
import re
import smtplib
import ssl
import threading
import time
from datetime import datetime
from email.message import EmailMessage

import email_template
import monitor_db

MAX_RECIPIENTS = 20
MAX_SUBJECT, MAX_INTRO, MAX_LINE = 200, 2000, 500
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")

CHECK_DESC = {
    "Website availability": "The page must respond with HTTP 200 OK.",
    "Login service": "Login API must reject an unregistered email with the expected message.",
    "Page content": "The page must contain the site's expected text (not an error or blank page).",
}

_last_send = {}
_lock = threading.Lock()


# ---------------------------------------------------------------- helpers
def split_addresses(text):
    return [a.strip() for a in re.split(r"[,;\s]+", text or "") if a.strip()]


def clean_recipients(items):
    """Validated, de-duplicated, lower-cased addresses. Raises ValueError on a bad one."""
    out = []
    for a in items or []:
        a = str(a).strip().lower()
        if not a:
            continue
        if len(a) > 254 or not EMAIL_RE.match(a):
            raise ValueError(f"'{a[:60]}' is not a valid email address")
        if a not in out:
            out.append(a)
    if len(out) > MAX_RECIPIENTS:
        raise ValueError(f"At most {MAX_RECIPIENTS} recipients")
    return out


def _text(v, limit, name):
    v = (v or "").replace("\r", "")
    if len(v) > limit:
        raise ValueError(f"{name} is too long (max {limit} characters)")
    return v.strip()


def _check_rows(row):
    """The two checks as (title, passed, rows) from one saved result, like the monitor emails."""
    code = row.get("http_code")
    rows1 = [("HTTP status", f"{code or 'N/A'} {row.get('http_reason') or ''}".strip())]
    detail = row.get("check2_detail") or ""
    if row.get("check2_type") == "login":
        m = re.match(r"http=(\S*) msg=(.*)$", detail, re.S)
        rows2 = [("HTTP status", m.group(1) if m else "N/A"),
                 ("Server message", (m.group(2) if m else detail) or "(none)")]
        title2 = "Login service"
    else:
        m = re.match(r"expect=(.*) found=(\w+)$", detail, re.S)
        rows2 = [("Expected text", m.group(1) if m else detail or "N/A"),
                 ("Found on page", m.group(2) if m else "N/A")]
        title2 = "Page content"
    if row.get("error"):
        rows2.append(("Error", row["error"]))
    return [("Website availability", bool(row.get("homepage_ok")), rows1),
            (title2, bool(row.get("check2_ok")), rows2)]


def defaults(site, row):
    """Default subject / headline / summary for a site's latest result."""
    online = row["status"] == "ONLINE"
    name = site["name"]
    try:
        when = datetime.strptime(row["checked_at"], "%Y-%m-%d %H:%M:%S").strftime("%d %b %Y, %H:%M")
    except (ValueError, TypeError):
        when = datetime.now().strftime("%d %b %Y, %H:%M")
    return {
        "online": online,
        "checked_at": row["checked_at"],
        "source": row.get("source", "scheduled"),
        "subject": f"{name} is {'Online' if online else 'Offline'} - {when}",
        "intro": "",
        "headline": "All systems operational" if online else "Website is down",
        "sub": (f"{name} is up and every health check passed." if online else
                f"{name} failed one or more health checks. Users may be unable to reach it. Please investigate."),
    }


def clean_fields(site, row, f):
    """Merge the user's edited fields over the defaults (empty field = default)."""
    d = defaults(site, row)
    out = dict(d)
    out["subject"] = _text(f.get("subject"), MAX_SUBJECT, "Subject") or d["subject"]
    if "\n" in out["subject"]:
        raise ValueError("Subject must be a single line")
    out["intro"] = _text(f.get("intro"), MAX_INTRO, "Intro message")
    out["headline"] = _text(f.get("headline"), MAX_LINE, "Headline") or d["headline"]
    out["sub"] = _text(f.get("sub"), MAX_LINE, "Summary") or d["sub"]
    return out


# ---------------------------------------------------------------- render / send
def render_html(site, row, d, logo_src=None):
    kw = {"logo_src": logo_src} if logo_src else {}
    if not site.get("logo"):      # a website added on the dashboard: leave the logo box out
        kw = {"logo_src": None}
    checks = [(t, CHECK_DESC.get(t, ""), ok, rows) for t, ok, rows in _check_rows(row)]
    return email_template.render(
        site_name=site["name"], online=d["online"], checks=checks, checked_at=d["checked_at"],
        http_code=row.get("http_code"), logo_bg=site.get("logo_bg", "#ffffff"),
        org=site.get("org", "Automated monitoring"),
        intro=d["intro"] or None, headline=d["headline"], sub=d["sub"], **kw)


def render_text(site, row, d):
    lines = []
    if d["intro"]:
        lines += [d["intro"], ""]
    lines += [f"{site['name']} status: {'ONLINE' if d['online'] else 'OFFLINE'}", "", d["sub"], ""]
    for i, (title, ok, rows) in enumerate(_check_rows(row), 1):
        lines.append(f"{i}. {title}: {'PASSED' if ok else 'FAILED'}")
        lines += [f"   {k}: {v}" for k, v in rows]
        lines.append("")
    lines += [f"Checked at: {d['checked_at']}", "",
              f"This message was sent from the {site['name']} monitoring dashboard."]
    return "\n".join(lines) + "\n"


def send(cfg, site, row, d, recipients):
    """Send the drafted email over SMTP (same settings as the monitor scripts)."""
    missing = [k for k in ("SMTP_USER", "SMTP_PASSWORD") if not cfg.get(k)]
    if missing:
        raise ValueError(f"Mail is not configured on the server (missing {', '.join(missing)} in .env)")
    sender = cfg.get("MAIL_FROM") or cfg["SMTP_USER"]
    msg = EmailMessage()
    msg["Subject"] = d["subject"]
    msg["From"] = f'{cfg.get("MAIL_FROM_NAME") or site["name"] + " Monitor"} <{sender}>'
    msg["To"] = ", ".join(recipients)
    msg.set_content(render_text(site, row, d))
    email_template.attach_html(msg, render_html(site, row, d), site["logo"])
    with smtplib.SMTP(cfg.get("SMTP_HOST") or "smtp.gmail.com", int(cfg.get("SMTP_PORT") or 587),
                      timeout=30) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
        s.send_message(msg)


def throttle(table, seconds=5):
    """One send per site every few seconds (guards against double clicks)."""
    with _lock:
        now = time.monotonic()
        if now - _last_send.get(table, -1e9) < seconds:
            raise ValueError("A mail for this website was just sent. Wait a few seconds.")
        _last_send[table] = now


# ---------------------------------------------------------------- stored data (writable)
def _con(db_path):
    return monitor_db.connect(db_path)


def saved_recipients(con, table):
    try:
        return [r[0] for r in con.execute(
            "SELECT email FROM mail_recipients WHERE site=? ORDER BY added_at, email", (table,))]
    except Exception:
        return []


def save_recipients(db_path, table, emails):
    emails = clean_recipients(emails)
    con = _con(db_path)
    try:
        with con:
            con.execute("DELETE FROM mail_recipients WHERE site=?", (table,))
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            con.executemany("INSERT INTO mail_recipients(site,email,added_at) VALUES (?,?,?)",
                            [(table, e, now) for e in emails])
    finally:
        con.close()
    return emails


def history(con, table, limit=20):
    try:
        return [dict(zip(("id", "sent_at", "recipients", "subject", "status", "error", "sent_by"), r))
                for r in con.execute(
                    "SELECT id,sent_at,recipients,subject,status,error,sent_by FROM mail_log "
                    "WHERE site=? ORDER BY id DESC LIMIT ?", (table, limit))]
    except Exception:
        return []


def log_send(db_path, table, recipients, subject, status, error, user):
    con = _con(db_path)
    try:
        with con:
            con.execute("INSERT INTO mail_log(site,sent_at,recipients,subject,status,error,sent_by) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (table, datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                         ", ".join(recipients), subject, status, error, user))
    finally:
        con.close()
