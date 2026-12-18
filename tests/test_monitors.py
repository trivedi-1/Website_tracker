"""Runs the real monitor scripts against a fake website on this machine (no internet, no email).

Each script is started exactly like cron or the dashboard starts it, with --no-email and a throwaway
database, and its exit code and saved row are checked. The fake site answers every script's two checks."""
import os
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import _setup
from sites import SITES

PAGE = (b"<html><title>Godfrey Phillips - PNG Portal - CUGL PNG</title>"
        b'<form method="post"><input type="hidden" name="_token" value="t0k3n"></form></html>')
ALERT = b'<div class="alert" id="login-error" role="alert"> We could not find an account associated with this email address. </div>'

# one reply that satisfies every script's "expected text" (they look for a phrase inside the message)
MESSAGE = ("This email id is not registered with us! Invalid User Incorrect login credentials "
           "does not exist Invalid User ID Invalid User Id and Password Authentication failed")
PREFIX = {"portal_monitor.py": "ENOTESHEET_", "vipatra_monitor.py": "VIPATRA_", "gpi_website_monitor.py": "GPI_",
          "central_portal_monitor.py": "CENTRAL_", "mirror_monitor.py": "MIRROR_", "mt_mklick_monitor.py": "MT_MKLICK_",
          "cugl_customer_care_monitor.py": "CUGL_CC_", "cugl_dpng_admin_monitor.py": "CUGL_DPNG_",
          "cugl_old_admin_monitor.py": "CUGL_OLD_", "afi_gold_monitor.py": "AFI_GOLD_",
          "kavach_monitor.py": "KAVACH_", "kavach_admin_monitor.py": "KAVACH_ADMIN_"}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _drip(self):
        """Headers at once, then one byte every 0.3 s for a very long time: a site that never finishes."""
        self.send_response(200)
        self.send_header("Content-Length", "100000")
        self.end_headers()
        try:
            for _ in range(2000):
                self.wfile.write(b"x")
                self.wfile.flush()
                time.sleep(0.3)
        except OSError:
            pass

    def do_GET(self):
        if self.path == "/500":
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path == "/drip":
            self._drip()
        else:
            page = PAGE + (ALERT if "flash=1" in (self.headers.get("Cookie") or "") else b"")   # the form's message
            self.send_response(200)
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/login-drip":
            return self._drip()
        body = ('{"status": false, "message": "%s"}' % MESSAGE).encode()
        self.send_response(400)
        self.send_header("Set-Cookie", "flash=1; Path=/")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class MonitorScripts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        cls.srv.daemon_threads = True
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def run_script(self, script, target="/", login="/login", timeout=3):
        d = _setup.TMP / f"mon-{script}-{target.strip('/') or 'ok'}-{login.strip('/')}"
        d.mkdir(exist_ok=True)
        p = PREFIX[script]
        env = dict(os.environ, MONITOR_DB=str(d / "m.db"), TIMEOUT=str(timeout), EMAIL_ENABLED="false",
                   **{p + "TARGET_URL": self.base + target, p + "LOGIN_URL": self.base + login,
                      p + "LOG_FILE": str(d / "m.log")})
        t0 = time.monotonic()
        r = subprocess.run([sys.executable, str(_setup.ROOT / "cron" / "monitors" / script), "--no-email"],
                           env=env, cwd=str(d), capture_output=True, text=True, timeout=90)
        table = next(s["table"] for s in SITES if s["script"] == script)
        con = sqlite3.connect(d / "m.db")
        con.row_factory = sqlite3.Row
        row = con.execute(f"SELECT * FROM {table} ORDER BY id DESC LIMIT 1").fetchone()
        con.close()
        return r.returncode, row, time.monotonic() - t0

    def test_every_script_reports_a_healthy_site_online(self):
        for script in PREFIX:
            with self.subTest(script=script):
                code, row, _ = self.run_script(script)
                self.assertEqual(code, 0)
                self.assertEqual((row["status"], row["homepage_ok"], row["check2_ok"], row["http_code"]), ("ONLINE", 1, 1, 200))
                self.assertEqual(row["email_status"], "disabled")

    def test_error_page_is_offline_with_exit_code_1(self):
        code, row, _ = self.run_script("portal_monitor.py", target="/500")
        self.assertEqual(code, 1)
        self.assertEqual((row["status"], row["homepage_ok"], row["http_code"]), ("OFFLINE", 0, 500))

    def test_site_that_never_finishes_cannot_hold_a_script_forever(self):
        # headers arrive, then the page trickles in one byte at a time: urllib's per-wait timeout never fires
        code, row, took = self.run_script("gpi_website_monitor.py", target="/drip", timeout=2)
        self.assertEqual(code, 1)
        self.assertEqual(row["status"], "OFFLINE")
        self.assertLess(took, 30, "the overall limit (2 x TIMEOUT per attempt, two attempts) did not stop it")

    def test_login_reply_that_never_finishes_is_also_stopped(self):
        code, row, took = self.run_script("vipatra_monitor.py", login="/login-drip", timeout=2)
        self.assertEqual(code, 1)
        self.assertEqual((row["status"], row["homepage_ok"], row["check2_ok"]), ("OFFLINE", 1, 0))
        self.assertLess(took, 30)


if __name__ == "__main__":
    unittest.main()
