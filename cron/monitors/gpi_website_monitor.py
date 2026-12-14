#!/usr/bin/env python3
"""GPI Corporate Website monitor (single file, Python 3 standard library only).

Site: https://www.godfreyphillips.co.in/
The site is ONLINE only if BOTH tests pass:
  1. GET the page returns HTTP 200 OK.
  2. The page content contains the expected text (Godfrey Phillips), so a blank page,
     default server page or error page is not counted as online.
Each test retries once after 5s. The result is emailed on every run (when enabled).

Config: shares the .env in the project root for SMTP, recipients (MAIL_TO),
TIMEOUT, EMAIL_ENABLED and LOG_LEVEL. Site-specific settings are overridden with
the GPI_ prefix (e.g. GPI_TARGET_URL, GPI_EXPECT_TEXT).
Exit codes: 0 = online, 1 = offline, 2 = email failed.

Usage:
  python3 cron/monitors/gpi_website_monitor.py --dry-run    # check + print email, don't send
  python3 cron/monitors/gpi_website_monitor.py              # check + send email
  python3 cron/monitors/gpi_website_monitor.py --no-email   # check only
  python3 cron/monitors/gpi_website_monitor.py --email      # force send even if EMAIL_ENABLED=false
"""
import argparse
import html
import logging
import os
import smtplib
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from logging.handlers import RotatingFileHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))  # monitor_db.py, email_template.py
import deadline
import email_template
import monitor_db

HERE = Path(__file__).resolve().parent.parent.parent  # project root (.env, logs/, monitor.db live there)
SITE_NAME = "GPI Corporate Website"
PREFIX = "GPI"
DEFAULTS = {
    "TARGET_URL": "https://www.godfreyphillips.co.in/",
    "EXPECT_TEXT": "Godfrey Phillips",
    "TIMEOUT": "15",
    "SMTP_HOST": "smtp.gmail.com",
    "SMTP_PORT": "587",
    "EMAIL_ENABLED": "true",
    "LOG_FILE": "logs/gpi_website_monitor.log",
    "LOG_LEVEL": "INFO",
}
SHARED_KEYS = ["TIMEOUT", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD",
               "MAIL_FROM", "MAIL_TO", "EMAIL_ENABLED", "LOG_LEVEL"]
SITE_KEYS = ["TARGET_URL", "EXPECT_TEXT", "LOG_FILE", "MAIL_FROM_NAME"]
UA = "Mozilla/5.0 (X11; Linux x86_64) SiteMonitor/1.0"
RETRIES, RETRY_DELAY = 1, 5

log = logging.getLogger("gpi_website_monitor")
DB_TABLE = "gpi_website"
LOGO_FILE = "gpi.png"
LOGO_BG = "#1e293b"
ORG = "Godfrey Phillips India Limited"
CHECK_DESC = {
    "Website availability": "The page must respond with HTTP 200 OK.",
    "Login service": "Login API must reject an unregistered email with the expected message.",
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


# ---------------------------------------------------------------- checks
def _attempt(url, expect, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    start = time.monotonic()
    deadline.arm(timeout * 2)   # overall limit: a site that trickles data cannot hold this script forever
    r = {"url": url, "status_code": None, "reason": "", "error": None, "body": ""}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            r["status_code"], r["reason"] = resp.status, resp.reason
            r["body"] = resp.read(2_000_000).decode("utf-8", "replace")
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
    r["content_ok"] = r["is_up"] and expect.lower() in r["body"].lower()
    r["size"] = len(r["body"])
    log.debug("Attempt -> %s", {k: v for k, v in r.items() if k != "body"})
    return r


def check(url, expect, timeout):
    r = _attempt(url, expect, timeout)
    for _ in range(RETRIES):
        if r["content_ok"]:
            break
        log.warning("Check failed, retrying in %ss", RETRY_DELAY)
        time.sleep(RETRY_DELAY)
        r = _attempt(url, expect, timeout)
    return r


# ---------------------------------------------------------------- email
def build_email(online, r, expect):
    """Return (subject, plain-text body, HTML body)."""
    state = "Online" if online else "Offline"
    checked = now_str()
    subject = f"{SITE_NAME} is {state} - {datetime.now().strftime('%d %b %Y, %H:%M')}"
    summary = ("All health checks passed. The site is up and serving the expected page."
               if online else
               "One or more health checks failed. The site may be unavailable to users. Please investigate.")
    site_rows = [("HTTP status", f"{r['status_code'] or 'N/A'} {r['reason']}".strip())]
    if r["error"]:
        site_rows.append(("Error", r["error"]))
    content_rows = [("Expected text", expect),
                    ("Found", "Yes" if r["content_ok"] else "No")]
    checks = [("Website availability", r["is_up"], site_rows),
              ("Page content", r["content_ok"], content_rows)]

    lines = [f"{SITE_NAME} Status: {state.upper()}", "", summary, ""]
    for i, (title, ok, rows) in enumerate(checks, 1):
        lines.append(f"{i}. {title}: {'PASSED' if ok else 'FAILED'}")
        lines += [f"   {k}: {v}" for k, v in rows]
        lines.append("")
    lines += [f"Checked at: {checked}", "",
              f"This is an automated message from the {SITE_NAME} monitor. Please do not reply."]
    text = "\n".join(lines) + "\n"

    html_body = email_template.render(
        site_name=SITE_NAME, link=r["url"], online=online, checked_at=checked,
        checks=[(t, CHECK_DESC.get(t, ""), ok, rows) for t, ok, rows in checks],
        http_code=r["status_code"],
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
    with smtplib.SMTP(cfg["SMTP_HOST"], int(cfg["SMTP_PORT"]), timeout=30) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
        s.send_message(msg)
    return recipients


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
    url, expect = cfg["TARGET_URL"], cfg["EXPECT_TEXT"]

    log.info("Checking %s: %s", SITE_NAME, url)
    r = check(url, expect, float(cfg["TIMEOUT"]))
    log.log(logging.INFO if r["is_up"] else logging.ERROR,
            "  Test 1/2 homepage: %s | code=%s %s | %d ms%s",
            "PASS" if r["is_up"] else "FAIL", r["status_code"], r["reason"],
            r["response_ms"], f" | error={r['error']}" if r["error"] else "")
    log.log(logging.INFO if r["content_ok"] else logging.ERROR,
            "  Test 2/2 content: %s | expect=%r | %d bytes",
            "PASS" if r["content_ok"] else "FAIL", expect, r["size"])

    online = r["content_ok"]
    log.log(logging.INFO if online else logging.ERROR,
            "%s %s", SITE_NAME.upper(), "ONLINE" if online else "OFFLINE")

    subject, body, html_body = build_email(online, r, expect)
    record = {
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "url": r["url"], "status": "ONLINE" if online else "OFFLINE",
        "homepage_ok": int(r["is_up"]), "http_code": r["status_code"],
        "http_reason": r["reason"], "response_ms": r["response_ms"],
        "check2_type": "content", "check2_ok": int(r["content_ok"]),
        "check2_detail": f"expect={expect!r} found={'yes' if r['content_ok'] else 'no'}",
        "check2_ms": r["response_ms"], "error": r["error"],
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
