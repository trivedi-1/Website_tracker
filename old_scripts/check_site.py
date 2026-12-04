#!/usr/bin/env python3
"""Check a website's HTTP status and email the result to recipients."""
import argparse
import logging
from logging.handlers import RotatingFileHandler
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULTS = {
    "TARGET_URL": "https://e-notesheet.aavantikagas.com/",
    "TIMEOUT": "15",
    "SMTP_HOST": "smtp.gmail.com",
    "SMTP_PORT": "587",
    "EMAIL_ENABLED": "true",
    "LOG_FILE": str(HERE / "logs" / "check_site.log"),
    "LOG_LEVEL": "INFO",
}
log = logging.getLogger("check_site")


def setup_logging(cfg):
    level = getattr(logging, cfg["LOG_LEVEL"].upper(), logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    log.setLevel(level)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    log.addHandler(console)
    log_path = Path(cfg["LOG_FILE"])
    if not log_path.is_absolute():
        log_path = HERE / log_path
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
        fh.setFormatter(fmt)
        log.addHandler(fh)
    except OSError as e:
        log.warning("Cannot write log file %s: %s (console only)", log_path, e)


def load_config(path=HERE / "config.env"):
    cfg = dict(DEFAULTS)
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip().strip('"').strip("'")
    for k in list(cfg) + ["SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM", "MAIL_TO"]:
        if k in os.environ:
            cfg[k] = os.environ[k]
    return cfg


def _attempt(url, timeout):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) SiteStatusChecker/1.0"})
    start = time.monotonic()
    result = {"url": url, "status_code": None, "reason": "", "error": None}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            result["status_code"] = resp.status
            result["reason"] = resp.reason
    except urllib.error.HTTPError as e:
        result["status_code"] = e.code
        result["reason"] = e.reason
    except urllib.error.URLError as e:
        result["reason"] = "Connection error"
        result["error"] = str(e.reason)
    except (socket.timeout, TimeoutError):
        result["reason"] = "Timeout"
        result["error"] = f"No response within {timeout}s"
    except ssl.SSLError as e:
        result["reason"] = "SSL error"
        result["error"] = str(e)
    except Exception as e:  # never crash before emailing
        result["reason"] = type(e).__name__
        result["error"] = str(e)
    result["response_ms"] = int((time.monotonic() - start) * 1000)
    result["checked_at"] = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    result["is_up"] = result["status_code"] == 200
    log.debug("Attempt %s -> code=%s reason=%s error=%s (%d ms)", url, result["status_code"],
              result["reason"], result["error"], result["response_ms"])
    return result


def check_site(url, timeout=15, retries=1, retry_delay=5):
    result = _attempt(url, timeout)
    for _ in range(retries):
        if result["is_up"]:
            break
        log.warning("Check failed (%s %s), retrying in %ss", result["status_code"],
                    result["reason"], retry_delay)
        time.sleep(retry_delay)
        result = _attempt(url, timeout)
    return result


def build_email(r):
    state = "UP" if r["is_up"] else "DOWN"
    code = r["status_code"] if r["status_code"] is not None else "N/A"
    subject = f"[{state}] e-notesheet - {code} {r['reason']}".strip()
    lines = [
        f"Website status report",
        "",
        f"URL:           {r['url']}",
        f"Status:        {state}",
        f"HTTP code:     {code} {r['reason']}",
        f"Response time: {r['response_ms']} ms",
        f"Checked at:    {r['checked_at']}",
    ]
    if r["error"]:
        lines.append(f"Error:         {r['error']}")
    return subject, "\n".join(lines) + "\n"


def send_email(subject, body, cfg):
    recipients = [a.strip() for a in cfg.get("MAIL_TO", "").split(",") if a.strip()]
    missing = [k for k in ("SMTP_USER", "SMTP_PASSWORD") if not cfg.get(k)]
    if missing or not recipients:
        raise SystemExit(f"Missing config: {', '.join(missing + ([] if recipients else ['MAIL_TO']))}")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg.get("MAIL_FROM") or cfg["SMTP_USER"]
    msg["To"] = ", ".join(recipients)
    msg.set_content(body)
    with smtplib.SMTP(cfg["SMTP_HOST"], int(cfg["SMTP_PORT"]), timeout=30) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
        s.send_message(msg)
    return recipients


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="print the email instead of sending")
    ap.add_argument("--url", help="override TARGET_URL")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--email", dest="email", action="store_true", default=None,
                   help="force email on (overrides EMAIL_ENABLED)")
    g.add_argument("--no-email", dest="email", action="store_false",
                   help="force email off (overrides EMAIL_ENABLED)")
    args = ap.parse_args()

    cfg = load_config()
    setup_logging(cfg)
    url = args.url or cfg["TARGET_URL"]
    log.info("Checking %s", url)
    result = check_site(url, timeout=float(cfg["TIMEOUT"]))
    subject, body = build_email(result)

    level = logging.INFO if result["is_up"] else logging.ERROR
    log.log(level, "%s | code=%s %s | %d ms%s", "UP" if result["is_up"] else "DOWN",
            result["status_code"], result["reason"], result["response_ms"],
            f" | error={result['error']}" if result["error"] else "")
    log.debug("Email subject: %s\n%s", subject, body)

    email_on = args.email if args.email is not None else \
        cfg["EMAIL_ENABLED"].strip().lower() in ("1", "true", "yes", "on")
    if args.dry_run:
        log.info("Dry run: email not sent")
    elif not email_on:
        log.info("Email disabled: not sent")
    else:
        try:
            sent_to = send_email(subject, body, cfg)
            log.info("Email sent to: %s", ", ".join(sent_to))
        except SystemExit as e:
            log.error("Email not sent: %s", e)
            sys.exit(2)
        except Exception as e:
            log.exception("Email sending failed: %s", e)
            sys.exit(2)
    sys.exit(0 if result["is_up"] else 1)


if __name__ == "__main__":
    main()
