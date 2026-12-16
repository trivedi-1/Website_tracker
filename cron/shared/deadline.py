"""An overall time limit for one network check (Python 3 standard library only).

urllib's `timeout` is applied to every single wait (connect, each read), not to the whole request,
so a website that answers and then sends one byte every few seconds can keep a monitor script
running for as long as it likes. arm() sets a clock that raises TimeoutError in the script's own
thread when the whole check takes too long; the monitors already turn TimeoutError into a normal
"Timeout" result (FAIL, shown in the email and the database). disarm() always stops the clock.

Unix only (it uses SIGALRM). Anywhere else, or outside the main thread, it does nothing and the
per-wait timeout is all that applies.
"""
import signal
import threading


def _expired(signum, frame):
    raise TimeoutError("overall time limit for this check was reached")


def arm(seconds):
    """Start the clock for one check. Returns True when it is running."""
    if not hasattr(signal, "setitimer") or threading.current_thread() is not threading.main_thread():
        return False
    try:
        signal.signal(signal.SIGALRM, _expired)
        signal.setitimer(signal.ITIMER_REAL, max(1.0, float(seconds)))
        return True
    except (ValueError, OSError):
        return False


def disarm():
    """Stop the clock (safe to call when it is not running)."""
    if hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread():
        try:
            signal.setitimer(signal.ITIMER_REAL, 0)
        except (ValueError, OSError):
            pass


def longest_run(timeout, email=False):
    """Seconds a healthy monitor script may need at most: two tests, each tried twice with a limit of
    2 x timeout and a 5 s pause, plus start-up, plus (email) an email that needs its second try. Whoever
    starts a script must not stop it sooner, or a website that hangs would leave no result and no alert."""
    try:
        timeout = max(1.0, float(timeout))
    except (TypeError, ValueError):
        timeout = 15.0
    return int(8 * timeout + 10 + 10 + (100 if email else 0))
