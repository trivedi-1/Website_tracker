#!/usr/bin/env python3
"""Smoke-test the e-notesheet login API by submitting a known-invalid email.

A healthy portal rejects the unregistered email with status=false and a
"not registered" message. Any other outcome (wrong message, status=true,
HTTP/connection error, non-JSON body) means the login path is broken.
Reuses config/logging/email helpers from check_site.py.
"""
import argparse
import json
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

from check_site import load_config, setup_logging, send_email, log, HERE

DEFAULTS = {
    "LOGIN_URL": "https://e-notesheet.aavantikagas.com/v1/accounts/admin_login/",
    "LOGIN_TEST_EMAIL": "abcd@xyzabc.com",
    # Substring expected in the rejection message (case-insensitive).
    "LOGIN_EXPECT_TEXT": "This email id is not registered with us!",
}


def _attempt(url, email, timeout):
    body = json.dumps({"email": email}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) LoginSmokeCheck/1.0"})
    start = time.monotonic()
    r = {"url": url, "email": email, "http_code": None, "raw": "",
         "status_flag": None, "message": "", "error": None}
    try:
        try:
            resp = urllib.request.urlopen(req, timeout=timeout)
            r["http_code"], r["raw"] = resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            # The API returns 400 with a JSON body for an unregistered email.
            r["http_code"], r["raw"] = e.code, e.read().decode("utf-8", "replace")
        try:
            data = json.loads(r["raw"])
            r["status_flag"] = data.get("status")
            r["message"] = data.get("message", "")
        except (ValueError, AttributeError):
            r["error"] = "Response was not valid JSON"
    except urllib.error.URLError as e:
        r["error"] = f"Connection error: {e.reason}"
    except (socket.timeout, TimeoutError):
        r["error"] = f"Timeout: no response within {timeout}s"
    except ssl.SSLError as e:
        r["error"] = f"SSL error: {e}"
    except Exception as e:
        r["error"] = f"{type(e).__name__}: {e}"
    r["response_ms"] = int((time.monotonic() - start) * 1000)
    r["checked_at"] = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    return r


def check_login(url, email, expect_text, timeout=15, retries=1, retry_delay=5):
    r = _attempt(url, email, timeout)
    r["is_healthy"] = _healthy(r, expect_text)
    for _ in range(retries):
        if r["is_healthy"]:
            break
        log.warning("Login check failed (%s), retrying in %ss",
                    r["error"] or r["message"] or r["http_code"], retry_delay)
        time.sleep(retry_delay)
        r = _attempt(url, email, timeout)
        r["is_healthy"] = _healthy(r, expect_text)
    return r


def _healthy(r, expect_text):
    # Login works if the invalid email was cleanly rejected: no transport error,
    # a parsed JSON body, status flag false, and the expected message text.
    if r["error"]:
        return False
    if r["status_flag"] is not False:
        return False
    return expect_text.lower() in (r["message"] or "").lower()


def build_email(r):
    state = "OK" if r["is_healthy"] else "FAIL"
    subject = f"[LOGIN {state}] e-notesheet login check"
    lines = [
        "e-notesheet login smoke test",
        "",
        f"Result:        {'WORKING' if r['is_healthy'] else 'BROKEN'}",
        f"Endpoint:      {r['url']}",
        f"Test email:    {r['email']}  (deliberately unregistered)",
        f"HTTP code:     {r['http_code']}",
        f"status flag:   {r['status_flag']}",
        f"Message:       {r['message']}",
        f"Response time: {r['response_ms']} ms",
        f"Checked at:    {r['checked_at']}",
    ]
    if r["error"]:
        lines.append(f"Error:         {r['error']}")
    return subject, "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="check and print, don't email")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--email", dest="email", action="store_true", default=None,
                   help="force email on (overrides EMAIL_ENABLED)")
    g.add_argument("--no-email", dest="email", action="store_false",
                   help="force email off (overrides EMAIL_ENABLED)")
    args = ap.parse_args()

    cfg = load_config()
    for k, v in DEFAULTS.items():
        cfg.setdefault(k, v)
    setup_logging(cfg)

    log.info("Login check: POST %s with %s", cfg["LOGIN_URL"], cfg["LOGIN_TEST_EMAIL"])
    r = check_login(cfg["LOGIN_URL"], cfg["LOGIN_TEST_EMAIL"],
                    cfg["LOGIN_EXPECT_TEXT"], timeout=float(cfg["TIMEOUT"]))
    subject, body = build_email(r)

    log.log(20 if r["is_healthy"] else 40,
            "LOGIN %s | http=%s status=%s msg=%r | %d ms%s",
            "OK" if r["is_healthy"] else "FAIL", r["http_code"], r["status_flag"],
            r["message"], r["response_ms"], f" | error={r['error']}" if r["error"] else "")

    email_on = args.email if args.email is not None else \
        cfg["EMAIL_ENABLED"].strip().lower() in ("1", "true", "yes", "on")
    if args.dry_run:
        log.info("Dry run: email not sent")
    elif not email_on:
        log.info("Email disabled: not sent")
    else:
        try:
            log.info("Email sent to: %s", ", ".join(send_email(subject, body, cfg)))
        except SystemExit as e:
            log.error("Email not sent: %s", e); sys.exit(2)
        except Exception as e:
            log.exception("Email sending failed: %s", e); sys.exit(2)
    sys.exit(0 if r["is_healthy"] else 1)


if __name__ == "__main__":
    main()
