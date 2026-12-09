#!/usr/bin/env python3
"""Portal health check: homepage 200 OK AND login rejects an invalid email.

The portal is ONLINE only if BOTH pass:
  1. GET homepage returns HTTP 200 OK.
  2. POST invalid email to the login API returns the "not registered" message.
Otherwise the portal is OFFLINE. Either way an email is sent (when enabled).
"""
import argparse
import sys
from datetime import datetime

from check_site import load_config, setup_logging, send_email, log, check_site
import check_login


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
    for k, v in check_login.DEFAULTS.items():
        cfg.setdefault(k, v)
    setup_logging(cfg)
    timeout = float(cfg["TIMEOUT"])

    # Test 1: homepage returns 200 OK.
    log.info("Test 1/2: homepage %s", cfg["TARGET_URL"])
    site = check_site(cfg["TARGET_URL"], timeout=timeout)
    log.log(20 if site["is_up"] else 40, "  homepage: %s | code=%s %s | %d ms%s",
            "PASS" if site["is_up"] else "FAIL", site["status_code"], site["reason"],
            site["response_ms"], f" | error={site['error']}" if site["error"] else "")

    # Test 2: login rejects an invalid email with the expected message.
    log.info("Test 2/2: login %s", cfg["LOGIN_URL"])
    login = check_login.check_login(cfg["LOGIN_URL"], cfg["LOGIN_TEST_EMAIL"],
                                    cfg["LOGIN_EXPECT_TEXT"], timeout=timeout)
    log.log(20 if login["is_healthy"] else 40,
            "  login: %s | http=%s status=%s msg=%r%s",
            "PASS" if login["is_healthy"] else "FAIL", login["http_code"],
            login["status_flag"], login["message"],
            f" | error={login['error']}" if login["error"] else "")

    online = site["is_up"] and login["is_healthy"]
    log.log(20 if online else 40, "PORTAL %s", "ONLINE" if online else "OFFLINE")

    subject, body = build_email(online, site, login)
    email_on = args.email if args.email is not None else \
        cfg["EMAIL_ENABLED"].strip().lower() in ("1", "true", "yes", "on")
    if args.dry_run:
        log.info("Dry run: email not sent\n\n%s\n%s", subject, body)
    elif not email_on:
        log.info("Email disabled: not sent")
    else:
        try:
            log.info("Email sent to: %s", ", ".join(send_email(subject, body, cfg)))
        except SystemExit as e:
            log.error("Email not sent: %s", e); sys.exit(2)
        except Exception as e:
            log.exception("Email sending failed: %s", e); sys.exit(2)
    sys.exit(0 if online else 1)


def build_email(online, site, login):
    state = "ONLINE" if online else "OFFLINE"
    subject = f"[PORTAL {state}] e-notesheet.aavantikagas.com"
    yn = lambda ok: "PASS" if ok else "FAIL"
    lines = [
        f"Portal status: {state}",
        "",
        f"Test 1 - Homepage 200 OK .......... {yn(site['is_up'])}",
        f"    HTTP code:     {site['status_code']} {site['reason']}",
        f"    Response time: {site['response_ms']} ms",
    ]
    if site["error"]:
        lines.append(f"    Error:         {site['error']}")
    lines += [
        "",
        f"Test 2 - Login rejects invalid email ... {yn(login['is_healthy'])}",
        f"    HTTP code:     {login['http_code']}",
        f"    status flag:   {login['status_flag']}",
        f"    Message:       {login['message']}",
        f"    Response time: {login['response_ms']} ms",
    ]
    if login["error"]:
        lines.append(f"    Error:         {login['error']}")
    lines += ["", f"Checked at: {datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')}"]
    return subject, "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
