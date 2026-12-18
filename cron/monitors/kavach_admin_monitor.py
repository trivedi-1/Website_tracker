#!/usr/bin/env python3
"""Kavach Admin monitor (single file, Python 3 standard library only).

Site: https://kavach.crompton.co.in/admin/
The site is ONLINE only if BOTH tests pass:
  1. GET the page returns HTTP 200 OK.
  2. Sign-in form: load the form (token + cookie), submit an unregistered email with a dummy
     password, load the form again; it must show the expected "no account" message.
Each test retries once after 5s. The result is emailed on every run (when enabled).

Config: shares the .env in the project root for SMTP, recipients (MAIL_TO),
TIMEOUT, EMAIL_ENABLED and LOG_LEVEL. Site-specific settings are overridden with
the KAVACH_ADMIN_ prefix (e.g. KAVACH_ADMIN_TARGET_URL, KAVACH_ADMIN_LOGIN_EXPECT_TEXT).
Exit codes: 0 = online, 1 = offline, 2 = email failed.

Usage:
  python3 cron/monitors/kavach_admin_monitor.py --dry-run    # check + print email, don't send
  python3 cron/monitors/kavach_admin_monitor.py              # check + send email
  python3 cron/monitors/kavach_admin_monitor.py --no-email   # check only
  python3 cron/monitors/kavach_admin_monitor.py --email      # force send even if EMAIL_ENABLED=false
"""
import argparse
import json
import http.cookiejar
import logging
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from logging.handlers import RotatingFileHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))  # monitor_db.py, email_template.py
import deadline
import email_template
import mailer
import monitor_db

HERE = Path(__file__).resolve().parent.parent.parent  # project root (.env, logs/, monitor.db live there)
SITE_NAME = "Kavach Admin"
PREFIX = "KAVACH_ADMIN"
DEFAULTS = {
    "TARGET_URL": "https://kavach.crompton.co.in/admin/",
    "LOGIN_URL": "https://kavach.crompton.co.in/admin/login",
    "LOGIN_TEST_EMAIL": "abcd@xyzabc.com",
    "LOGIN_EXPECT_TEXT": "We could not find an account associated with this email address",
    "TIMEOUT": "15",
    "SMTP_HOST": "smtp.gmail.com",
    "SMTP_PORT": "587",
    "EMAIL_ENABLED": "true",
    "LOG_FILE": "logs/kavach_admin_monitor.log",
    "LOG_LEVEL": "INFO",
}
SHARED_KEYS = ["TIMEOUT", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD",
               "MAIL_FROM", "MAIL_TO", "EMAIL_ENABLED", "LOG_LEVEL"]
SITE_KEYS = ["TARGET_URL", "LOGIN_URL", "LOGIN_TEST_EMAIL", "LOGIN_EXPECT_TEXT",
             "LOG_FILE", "MAIL_FROM_NAME"]
UA = "Mozilla/5.0 (X11; Linux x86_64) SiteMonitor/1.0"
RETRIES, RETRY_DELAY = 1, 5

log = logging.getLogger("kavach_admin_monitor")
DB_TABLE = "kavach_admin"
LOGO_FILE = "kavach_admin.png"
LOGO_BG = "#ffffff"
ORG = "Crompton"
CHECK_DESC = {
    "Website availability": "The page must respond with HTTP 200 OK.",
    "Login service": "The sign-in form must reject an unregistered email with the expected message.",
    "Page content": "The page must contain the site's expected text (not an error or blank page).",
}


# ---------------------------------------------------------------- config / logging
def load_config(path=HERE / ".env"):
    env = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    env.update(os.environ)
    cfg = dict(DEFAULTS)
    for k in SHARED_KEYS:
        if env.get(k):
            cfg[k] = env[k]
    # Site-specific keys in .env belong to other monitors: only PREFIX_ ones apply.
    for k in SITE_KEYS:
        if env.get(PREFIX + "_" + k):
            cfg[k] = env[PREFIX + "_" + k]
    return cfg


def setup_logging(cfg):
    level = getattr(logging, cfg["LOG_LEVEL"].upper(), logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    log.setLevel(level)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    log.addHandler(console)
    log_path = Path(cfg["LOG_FILE"])
    if not log_path.is_absolute():
        log_path = HERE / log_path  # so cron writes to the same place
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
        fh.setFormatter(fmt)
        log.addHandler(fh)
    except OSError as e:
        log.warning("Cannot write log file %s: %s (console only)", log_path, e)


def now_str():
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


# ---------------------------------------------------------------- test 1: homepage
def _site_attempt(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    start = time.monotonic()
    deadline.arm(timeout * 2)   # overall limit: a site that trickles data cannot hold this script forever
    r = {"url": url, "status_code": None, "reason": "", "error": None}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            r["status_code"], r["reason"] = resp.status, resp.reason
    except urllib.error.HTTPError as e:
        r["status_code"], r["reason"] = e.code, e.reason
    except urllib.error.URLError as e:
        r["reason"], r["error"] = "Connection error", str(e.reason)
    except (socket.timeout, TimeoutError):
        r["reason"], r["error"] = "Timeout", f"No response within {timeout}s"
    except ssl.SSLError as e:
        r["reason"], r["error"] = "SSL error", str(e)
    except Exception as e:  # never crash before emailing
        r["reason"], r["error"] = type(e).__name__, str(e)
    deadline.disarm()
    r["response_ms"] = int((time.monotonic() - start) * 1000)
    r["is_up"] = r["status_code"] == 200
    log.debug("Homepage attempt -> %s", r)
    return r


def with_retry(fn, ok_key, label):
    r = fn()
    for _ in range(RETRIES):
        if r[ok_key]:
            break
        log.warning("%s check failed, retrying in %ss", label, RETRY_DELAY)
        time.sleep(RETRY_DELAY)
        r = fn()
    return r


def check_site(url, timeout):
    return with_retry(lambda: _site_attempt(url, timeout), "is_up", "Homepage")


# ---------------------------------------------------------------- test 2: sign-in form
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None   # the answer to the form is a redirect: we read it, then load the form ourselves


def _plain(html):
    """Visible text of a piece of HTML."""
    import html as _html
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", html)).split())


def _login_attempt(url, email, expect_text, timeout, page_url):
    start = time.monotonic()
    deadline.arm(timeout * 2)   # overall limit: a site that trickles data cannot hold this script forever
    r = {"url": url, "http_code": None, "raw": "", "status_flag": None, "message": "", "error": None}
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
                                         _NoRedirect)

    def fetch(req):
        try:
            with opener.open(req, timeout=timeout) as resp:
                return resp.status, resp.read(1_000_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:   # 302 after the form, or an error page
            return e.code, e.read(1_000_000).decode("utf-8", "replace")

    def shown(html):
        m = re.search(r'id="login-error"[^>]*>(.*?)</div>', html, re.S)
        return _plain(m.group(1)) if m else ""

    try:
        _, form = fetch(urllib.request.Request(page_url, headers={"User-Agent": UA}))
        token = re.search(r'name="_token"\s+value="([^"]+)"', form)
        if not token:
            r["error"] = "The sign-in form has no security token"
        else:
            body = urllib.parse.urlencode({"_token": token.group(1), "email": email,
                                           "password": "Monitor@12345"}).encode()
            r["http_code"], answer = fetch(urllib.request.Request(url, data=body, method="POST", headers={
                "User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"}))
            message = shown(answer)
            if not message:   # the message comes with the next page view
                _, again = fetch(urllib.request.Request(page_url, headers={"User-Agent": UA}))
                message = shown(again)
            r["raw"], r["message"] = message, message
            if message:
                r["status_flag"] = False
            else:
                r["error"] = "The form did not show a rejection message"
    except urllib.error.URLError as e:
        r["error"] = f"Connection error: {e.reason}"
    except (socket.timeout, TimeoutError):
        r["error"] = f"Timeout: no response within {timeout}s"
    except ssl.SSLError as e:
        r["error"] = f"SSL error: {e}"
    except Exception as e:
        r["error"] = f"{type(e).__name__}: {e}"
    deadline.disarm()
    r["response_ms"] = int((time.monotonic() - start) * 1000)
    r["is_healthy"] = (not r["error"] and r["status_flag"] is False
                       and expect_text.lower() in (r["message"] or "").lower())
    log.debug("Login attempt -> %s", r)
    return r


def check_login(url, email, expect_text, timeout, page_url):
    return with_retry(lambda: _login_attempt(url, email, expect_text, timeout, page_url),
                      "is_healthy", "Login")


# ---------------------------------------------------------------- email
def build_email(online, site, login):
    """Return (subject, plain-text body, HTML body)."""
    state = "Online" if online else "Offline"
    checked = now_str()
    subject = f"{SITE_NAME} is {state} - {datetime.now().strftime('%d %b %Y, %H:%M')}"
    summary = ("All health checks passed. The site is up and the login service is responding normally."
               if online else
               "One or more health checks failed. The site may be unavailable to users. Please investigate.")
    site_rows = [("HTTP status", f"{site['status_code'] or 'N/A'} {site['reason']}".strip())]
    if site["error"]:
        site_rows.append(("Error", site["error"]))
    login_rows = [("HTTP status", login["http_code"] or "N/A"),
                  ("Server message", login["message"] or "(none)")]
    if login["error"]:
        login_rows.append(("Error", login["error"]))
    checks = [("Website availability", site["is_up"], site_rows),
              ("Login service", login["is_healthy"], login_rows)]

    lines = [f"{SITE_NAME} Status: {state.upper()}", "", summary, ""]
    for i, (title, ok, rows) in enumerate(checks, 1):
        lines.append(f"{i}. {title}: {'PASSED' if ok else 'FAILED'}")
        lines += [f"   {k}: {v}" for k, v in rows]
        lines.append("")
    lines += [f"Checked at: {checked}", "",
              f"This is an automated message from the {SITE_NAME} monitor. Please do not reply."]
    text = "\n".join(lines) + "\n"

    html_body = email_template.render(
        site_name=SITE_NAME, online=online, checked_at=checked,
        checks=[(t, CHECK_DESC.get(t, ""), ok, rows) for t, ok, rows in checks],
        http_code=site["status_code"],
        logo_bg=LOGO_BG, org=ORG)
    return subject, text, html_body


def send_email(subject, body, cfg, html_body=None):
    recipients = [a.strip() for a in cfg.get("MAIL_TO", "").split(",") if a.strip()]
    missing = [k for k in ("SMTP_USER", "SMTP_PASSWORD") if not cfg.get(k)]
    if not recipients:
        missing.append("MAIL_TO")
    if missing:
        raise ValueError(f"Missing config: {', '.join(missing)}")
    msg = EmailMessage()
    msg["Subject"] = subject
    sender = cfg.get("MAIL_FROM") or cfg["SMTP_USER"]
    msg["From"] = f'{cfg.get("MAIL_FROM_NAME", SITE_NAME + " Monitor")} <{sender}>'
    msg["To"] = ", ".join(recipients)
    msg.set_content(body)
    if html_body:
        email_template.attach_html(msg, html_body, LOGO_FILE)
    return mailer.deliver(cfg, msg, recipients, log)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="check and print, don't email")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--email", dest="email", action="store_true", default=None,
                   help="force email on (overrides EMAIL_ENABLED)")
    g.add_argument("--no-email", dest="email", action="store_false",
                   help="force email off (overrides EMAIL_ENABLED)")
    args = ap.parse_args()

    cfg = load_config()
    setup_logging(cfg)
    monitor_db.log = log  # database messages go to this script's log
    if monitor_db.testing_off(DB_TABLE):
        log.info("%s: testing is switched off on the dashboard, nothing was tested", SITE_NAME)
        sys.exit(0)
    timeout = float(cfg["TIMEOUT"])

    log.info("Test 1/2: homepage %s", cfg["TARGET_URL"])
    site = check_site(cfg["TARGET_URL"], timeout)
    log.log(logging.INFO if site["is_up"] else logging.ERROR,
            "  homepage: %s | code=%s %s | %d ms%s",
            "PASS" if site["is_up"] else "FAIL", site["status_code"], site["reason"],
            site["response_ms"], f" | error={site['error']}" if site["error"] else "")

    log.info("Test 2/2: login %s", cfg["LOGIN_URL"])
    login = check_login(cfg["LOGIN_URL"], cfg["LOGIN_TEST_EMAIL"],
                        cfg["LOGIN_EXPECT_TEXT"], timeout, cfg["TARGET_URL"])
    log.log(logging.INFO if login["is_healthy"] else logging.ERROR,
            "  login: %s | http=%s status=%s msg=%r | %d ms%s",
            "PASS" if login["is_healthy"] else "FAIL", login["http_code"],
            login["status_flag"], login["message"], login["response_ms"],
            f" | error={login['error']}" if login["error"] else "")

    online = site["is_up"] and login["is_healthy"]
    log.log(logging.INFO if online else logging.ERROR,
            "%s %s", SITE_NAME.upper(), "ONLINE" if online else "OFFLINE")

    subject, body, html_body = build_email(online, site, login)
    record = {
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "url": site["url"], "status": "ONLINE" if online else "OFFLINE",
        "homepage_ok": int(site["is_up"]), "http_code": site["status_code"],
        "http_reason": site["reason"], "response_ms": site["response_ms"],
        "check2_type": "login", "check2_ok": int(login["is_healthy"]),
        "check2_detail": f"http={login['http_code']} msg={login['message'] or '(none)'}",
        "check2_ms": login["response_ms"],
        "error": "; ".join(e for e in (site["error"], login["error"]) if e) or None,
    }
    email_on = args.email if args.email is not None else \
        cfg["EMAIL_ENABLED"].strip().lower() in ("1", "true", "yes", "on")
    code = 0 if online else 1
    if args.dry_run:
        log.info("Dry run: email not sent\n\n%s\n%s", subject, body)
        record["email_status"] = "dry-run"
        log.info("HTML preview: %s", email_template.write_preview(
            HERE / "logs" / f"email_preview_{DB_TABLE}.html", html_body, LOGO_FILE))
    elif not email_on:
        log.info("Email disabled: not sent")
        record["email_status"] = "disabled"
    else:
        try:
            record["email_to"] = ", ".join(send_email(subject, body, cfg, html_body))
            record["email_status"] = "sent"
            log.info("Email sent to: %s", record["email_to"])
        except ValueError as e:
            log.error("Email not sent: %s", e)
            record["email_status"], code = f"failed: {e}", 2
        except Exception as e:
            log.exception("Email sending failed: %s", e)
            record["email_status"], code = f"failed: {e}", 2
    try:
        monitor_db.save(DB_TABLE, record)
        log.info("Saved to database table '%s'", DB_TABLE)
    except Exception as e:  # never let the database stop the monitor
        log.error("Database save failed: %s", e)
    sys.exit(code)


if __name__ == "__main__":
    main()
