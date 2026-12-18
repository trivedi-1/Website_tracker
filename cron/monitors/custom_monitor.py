#!/usr/bin/env python3
"""Monitor for the websites added on the dashboard's "Add website" page (standard library only).

A website is ONLINE only if BOTH tests pass, the same two tests as the other monitors:
  1. GET the page returns HTTP 200 OK.
  2. Login check, when a login API address was given: POSTing an unregistered email and a dummy
     password must be answered with the expected text.
     Otherwise content check: the page contains the expected text (or, without one, is not blank).
Each test retries once after 5s. Email settings are shared with the other monitors (.env).
Exit codes: 0 = online, 1 = offline, 2 = email failed.

Usage:
  python3 cron/monitors/custom_monitor.py                       # every added website (for cron)
  python3 cron/monitors/custom_monitor.py --site custom_1       # one website
  add --no-email, --email or --dry-run as with the other monitors
"""
import argparse
import html
import json
import logging
import os
import re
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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
import deadline
import email_template
import mailer
import monitor_db
import netguard
import site_logo

HERE = Path(__file__).resolve().parent.parent.parent  # project root (.env, logs/, monitor.db live there)
DEFAULTS = {"TIMEOUT": "15", "SMTP_HOST": "smtp.gmail.com", "SMTP_PORT": "587",
            "EMAIL_ENABLED": "true", "LOG_LEVEL": "INFO"}
KEYS = ["TIMEOUT", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM", "MAIL_TO",
        "EMAIL_ENABLED", "LOG_LEVEL", "ALLOW_PRIVATE_SITES"]
UA = "Mozilla/5.0 (X11; Linux x86_64) SiteMonitor/1.0"
LOGIN_EMAIL = "abcd@xyzabc.com"
RETRIES, RETRY_DELAY = 1, 5

log = logging.getLogger("custom_monitor")


def load_config(path=HERE / ".env"):
    env = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    env.update(os.environ)
    cfg = dict(DEFAULTS)
    cfg.update({k: env[k] for k in KEYS if env.get(k)})
    return cfg


def setup_logging(cfg, to_file=True):
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    log.setLevel(getattr(logging, cfg["LOG_LEVEL"].upper(), logging.INFO))
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    log.addHandler(console)
    if not to_file:
        return
    path = HERE / "logs" / "custom_monitor.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
        fh.setFormatter(fmt)
        log.addHandler(fh)
    except OSError as e:
        log.warning("Cannot write log file %s: %s (console only)", path, e)


# ---------------------------------------------------------------- the two tests
def _request(url, timeout, allow_private, payload=None):
    headers = {"User-Agent": UA}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    r = {"url": url, "status_code": None, "reason": "", "error": None, "body": ""}
    start = time.monotonic()
    deadline.arm(timeout * 2)   # overall limit: a site that trickles data cannot hold this script forever
    try:
        req = urllib.request.Request(url, data=payload, headers=headers,
                                     method="POST" if payload is not None else "GET")
        try:
            with netguard.opener(allow_private).open(req, timeout=timeout) as resp:
                r["status_code"], r["reason"] = resp.status, resp.reason
                r["body"] = resp.read(2_000_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:   # a login API often answers 400 with the message we want
            r["status_code"], r["reason"] = e.code, e.reason
            r["body"] = e.read(1_000_000).decode("utf-8", "replace")
    except urllib.error.URLError as e:
        r["reason"], r["error"] = "Connection error", str(e.reason)
    except (socket.timeout, TimeoutError):
        r["reason"], r["error"] = "Timeout", f"No response within {timeout}s"
    except ssl.SSLError as e:
        r["reason"], r["error"] = "SSL error", str(e)
    except Exception as e:  # never crash before saving the result
        r["reason"], r["error"] = type(e).__name__, str(e)
    finally:
        deadline.disarm()
    r["response_ms"] = int((time.monotonic() - start) * 1000)
    return r


def _retry(fn, label):
    r = fn()
    for _ in range(RETRIES):
        if r["ok"]:
            break
        log.warning("%s check failed, retrying in %ss", label, RETRY_DELAY)
        time.sleep(RETRY_DELAY)
        r = fn()
    return r


def page_title(body):
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", body[:200_000])
    return " ".join(html.unescape(m.group(1)).split())[:120] if m else ""


def homepage(url, timeout, allow_private=False):
    def attempt():
        r = _request(url, timeout, allow_private)
        r["ok"] = r["status_code"] == 200
        return r
    return _retry(attempt, "Homepage")


def content(page, expect):
    """Test 2 for a website without a login: judged from the page test 1 fetched."""
    body = page["body"]
    if expect:
        low = expect.lower()
        found = page["ok"] and (low in body.lower() or low in " ".join(html.unescape(body).split()).lower())
        detail = f"expect={expect!r} found={'yes' if found else 'no'}"
    else:
        found = page["ok"] and bool(body.strip())
        detail = "page is not blank" if found else "page is blank or did not load"
    return {"type": "content", "ok": bool(found), "detail": detail, "ms": page["response_ms"],
            "error": None, "message": detail}


def login(url, expect, timeout, allow_private=False):
    payload = json.dumps({"email": LOGIN_EMAIL, "username": LOGIN_EMAIL,
                          "password": "Monitor@12345"}).encode()

    def attempt():
        r = _request(url, timeout, allow_private, payload)
        raw = text = " ".join(r["body"].split())
        try:
            data = json.loads(r["body"])
            data = data["data"] if isinstance(data.get("data"), dict) else data
            text = str(data.get("message") or data.get("massage") or data.get("detail") or text)
        except (ValueError, AttributeError, TypeError):
            pass
        text = " ".join(text.split())
        # looked for in the reply as sent and in its message (JSON may write "é" as an escape);
        # a server error is a failure even when its text happens to match
        r["ok"] = (not r["error"] and (r["status_code"] or 500) < 500
                   and any(expect.lower() in t.lower() for t in (raw, text)))
        message = "the reply is a web page, not a login reply" if text.startswith("<") else text[:120]
        return {"type": "login", "ok": r["ok"], "ms": r["response_ms"], "error": r["error"],
                "message": message, "detail": f"http={r['status_code']} msg={message or '(none)'}"}
    return _retry(attempt, "Login")


def run_checks(site, cfg):
    """Run both tests for one website record. Returns (homepage result, second result)."""
    timeout, allow = float(cfg["TIMEOUT"]), netguard.private_allowed(cfg)
    log.info("Test 1/2: homepage %s", site["url"])
    page = homepage(site["url"], timeout, allow)
    log.log(logging.INFO if page["ok"] else logging.ERROR, "  homepage: %s | code=%s %s | %d ms%s",
            "PASS" if page["ok"] else "FAIL", page["status_code"], page["reason"], page["response_ms"],
            f" | error={page['error']}" if page["error"] else "")
    kind = "login" if site.get("login_url") else "content"
    log.info("Test 2/2: %s", kind)
    second = (login(site["login_url"], site.get("login_expect") or "", timeout, allow) if kind == "login"
              else content(page, site.get("expect_text") or ""))
    log.log(logging.INFO if second["ok"] else logging.ERROR, "  %s: %s | %s",
            kind, "PASS" if second["ok"] else "FAIL", second["detail"])
    return page, second


def to_record(site, page, second):
    online = page["ok"] and second["ok"]
    return {
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "url": site["url"], "status": "ONLINE" if online else "OFFLINE",
        "homepage_ok": int(page["ok"]), "http_code": page["status_code"],
        "http_reason": page["reason"], "response_ms": page["response_ms"],
        "check2_type": second["type"], "check2_ok": int(second["ok"]),
        "check2_detail": second["detail"], "check2_ms": second["ms"],
        "error": "; ".join(e for e in (page["error"], second["error"]) if e) or None,
    }


# ---------------------------------------------------------------- email
def build_email(site, page, second):
    online = page["ok"] and second["ok"]
    name, state = site["name"], "Online" if online else "Offline"
    checked = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    site_rows = [("HTTP status", f"{page['status_code'] or 'N/A'} {page['reason']}".strip())]
    if page["error"]:
        site_rows.append(("Error", page["error"]))
    if second["type"] == "login":
        title, desc = "Login service", "Login API must answer an unregistered email with the expected message."
        rows = [("Server reply", second["message"] or "(none)")]
    else:
        title, desc = "Page content", "The page must contain the expected text (not an error or blank page)."
        rows = [("Result", second["detail"])]
    if second["error"]:
        rows.append(("Error", second["error"]))
    checks = [("Website availability", "The page must respond with HTTP 200 OK.", page["ok"], site_rows),
              (title, desc, second["ok"], rows)]
    lines = [f"{name} Status: {state.upper()}", ""]
    for i, (t, _, ok, r) in enumerate(checks, 1):
        lines.append(f"{i}. {t}: {'PASSED' if ok else 'FAILED'}")
        lines += [f"   {k}: {v}" for k, v in r]
        lines.append("")
    lines += [f"Checked at: {checked}", "", f"This is an automated message from the {name} monitor. Please do not reply."]
    body = email_template.render(site_name=name, link=site["url"], online=online, checked_at=checked,
                                 checks=checks, http_code=page["status_code"], org=site["org"],
                                 logo_src=f"cid:{email_template.LOGO_CID}" if site_logo.find(site.get("table", "")) else None)
    return (f"{name} is {state} - {datetime.now().strftime('%d %b %Y, %H:%M')}",
            "\n".join(lines) + "\n", body)


def send_email(subject, body, cfg, html_body, name, table=""):
    recipients = [a.strip() for a in cfg.get("MAIL_TO", "").split(",") if a.strip()]
    missing = [k for k in ("SMTP_USER", "SMTP_PASSWORD") if not cfg.get(k)]
    if not recipients:
        missing.append("MAIL_TO")
    if missing:
        raise ValueError(f"Missing config: {', '.join(missing)}")
    msg = EmailMessage()
    msg["Subject"] = subject
    sender = cfg.get("MAIL_FROM") or cfg["SMTP_USER"]
    display = "".join(c for c in name if c not in '"<>\\\r\n')
    msg["From"] = f'"{display} Monitor" <{sender}>'
    msg["To"] = ", ".join(recipients)
    msg.set_content(body)
    msg.add_alternative(html_body, subtype="html")
    logo = site_logo.find(table)
    if logo:
        data = (site_logo.LOGO_DIR / logo).read_bytes()
        msg.get_payload()[-1].add_related(data, maintype="image", subtype={"jpg": "jpeg"}.get(logo[-3:], logo[-3:]),
                                          cid=f"<{email_template.LOGO_CID}>", filename=logo, disposition="inline")
    return mailer.deliver(cfg, msg, recipients, log)


# ---------------------------------------------------------------- main
def monitor(site, cfg, args):
    """Test one added website, email and save the result. Returns the exit code."""
    table = site["table"]
    if monitor_db.testing_off(table):
        log.info("%s: testing is switched off on the dashboard, nothing was tested", site["name"])
        return 0
    page, second = run_checks(site, cfg)
    record = to_record(site, page, second)
    log.info("%s %s", site["name"].upper(), record["status"])
    subject, body, html_body = build_email(site, page, second)
    email_on = args.email if args.email is not None else \
        cfg["EMAIL_ENABLED"].strip().lower() in ("1", "true", "yes", "on")
    code = 0 if record["status"] == "ONLINE" else 1
    if args.dry_run:
        log.info("Dry run: email not sent\n\n%s\n%s", subject, body)
        record["email_status"] = "dry-run"
    elif not email_on:
        log.info("Email disabled: not sent")
        record["email_status"] = "disabled"
    else:
        try:
            record["email_to"] = ", ".join(send_email(subject, body, cfg, html_body, site["name"], table))
            record["email_status"] = "sent"
            log.info("Email sent to: %s", record["email_to"])
        except ValueError as e:
            log.error("Email not sent: %s", e)
            record["email_status"], code = f"failed: {e}", 2
        except Exception as e:
            log.exception("Email sending failed: %s", e)
            record["email_status"], code = f"failed: {e}", 2
    try:
        monitor_db.save(table, record)
        log.info("Saved to database table '%s'", table)
    except Exception as e:  # never let the database stop the monitor
        log.error("Database save failed: %s", e)
    return code


def probe(cfg):
    """Used by the dashboard before adding a website: test the record on stdin, save nothing, and
    print the result as the last line."""
    site = json.load(sys.stdin)
    page, second = run_checks(site, cfg)
    print("RESULT " + json.dumps({"record": to_record(site, page, second), "title": page_title(page["body"]),
                                  "second": {k: second[k] for k in ("type", "ok", "message")}}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--site", help="one added website, e.g. custom_1")
    what.add_argument("--all", action="store_true", help="every added website (the default)")
    what.add_argument("--probe", action="store_true", help="used by the dashboard before adding a website")
    ap.add_argument("--dry-run", action="store_true", help="check and print, don't email")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--email", dest="email", action="store_true", default=None, help="force email on")
    g.add_argument("--no-email", dest="email", action="store_false", help="force email off")
    args = ap.parse_args()

    cfg = load_config()
    setup_logging(cfg, to_file=not args.probe)
    monitor_db.log = log
    if args.probe:
        return probe(cfg)
    sites = monitor_db.custom_sites()
    if args.site:
        sites = [s for s in sites if s["table"] == args.site]
        if not sites:
            sys.exit(f"No added website is called {args.site}")
    codes = [monitor(s, cfg, args) for s in sites]
    sys.exit(max(codes, default=0))


if __name__ == "__main__":
    main()
