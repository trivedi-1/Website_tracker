"""Hand one email to the SMTP server, for every monitor script (Python 3 standard library only).

An alert that is lost because the mail server had a bad moment is the worst kind of failure here, so a
temporary problem (no connection, a 4xx "try again later" answer) is tried once more after a short pause.
A permanent answer (wrong password, refused sender) is not repeated, and neither is a connection that
broke after the message was on its way: it may have been accepted, and nobody wants the alert twice.
"""
import logging
import smtplib
import ssl
import time

ATTEMPTS, RETRY_DELAY = 2, 15


def _temporary(e, sending):
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return all(400 <= code < 500 for code, _ in e.recipients.values())
    if isinstance(e, smtplib.SMTPResponseException):
        return 400 <= e.smtp_code < 500
    if isinstance(e, (ssl.SSLCertVerificationError, smtplib.SMTPNotSupportedError)):
        return False
    return not sending and isinstance(e, OSError)     # SMTPException is an OSError too


def _send_once(cfg, msg, state):
    s = smtplib.SMTP(cfg["SMTP_HOST"], int(cfg["SMTP_PORT"]), timeout=30)
    try:
        s.starttls(context=ssl.create_default_context())
        s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
        state["sending"] = True
        return s.send_message(msg)
    finally:
        try:            # a goodbye that goes wrong does not undo a message that was accepted
            s.quit()
        except (OSError, smtplib.SMTPException):
            s.close()


def deliver(cfg, msg, recipients, log=None):
    """Send msg. Returns the recipients the server accepted; raises when it could not be sent."""
    log = log or logging.getLogger("mailer")
    for attempt in range(1, ATTEMPTS + 1):
        state = {"sending": False}
        try:
            refused = _send_once(cfg, msg, state) or {}
            break
        except Exception as e:
            if attempt == ATTEMPTS or not _temporary(e, state["sending"]):
                raise
            log.warning("Email not sent yet (%s: %s), trying again in %ss", type(e).__name__, e, RETRY_DELAY)
            time.sleep(RETRY_DELAY)
    if refused:
        log.error("The mail server refused these recipients: %s", ", ".join(refused))
    return [r for r in recipients if r not in refused]
