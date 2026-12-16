"""Faults found in the 2026-12-16 audit: each test failed before its fix."""
import http.client
import io
import json
import os
import smtplib
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from contextlib import redirect_stderr
from datetime import datetime, timedelta
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import _setup
import autotests
import dashboard
import deadline
import mailer
import manual_tests
import monitor_db

CFG = {"SMTP_HOST": "mail.test", "SMTP_PORT": "587", "SMTP_USER": "u", "SMTP_PASSWORD": "p"}


class Mailer(unittest.TestCase):
    def deliver(self, smtp, to=("a@x.in", "b@x.in")):
        with mock.patch("smtplib.SMTP", smtp), mock.patch("time.sleep"):
            return mailer.deliver(CFG, EmailMessage(), list(to), mock.Mock())

    def test_a_temporary_failure_is_tried_once_more(self):
        good = mock.Mock(**{"send_message.return_value": {}})
        smtp = mock.Mock(side_effect=[ConnectionRefusedError("down"), good])
        self.assertEqual(self.deliver(smtp), ["a@x.in", "b@x.in"])
        self.assertEqual(smtp.call_count, 2)

    def test_gives_up_after_the_second_try(self):
        smtp = mock.Mock(side_effect=socket.timeout("slow"))
        with self.assertRaises(OSError):
            self.deliver(smtp)
        self.assertEqual(smtp.call_count, 2)

    def test_a_wrong_password_is_not_repeated(self):
        smtp = mock.Mock(return_value=mock.Mock(**{"login.side_effect": smtplib.SMTPAuthenticationError(535, b"no")}))
        with self.assertRaises(smtplib.SMTPAuthenticationError):
            self.deliver(smtp)
        self.assertEqual(smtp.call_count, 1)

    def test_never_sent_twice_when_the_line_breaks_after_sending_began(self):
        smtp = mock.Mock(return_value=mock.Mock(**{"send_message.side_effect": smtplib.SMTPServerDisconnected("gone")}))
        with self.assertRaises(smtplib.SMTPServerDisconnected):
            self.deliver(smtp)
        self.assertEqual(smtp.call_count, 1)

    def test_a_failed_goodbye_is_still_sent_and_refused_people_are_left_out(self):
        smtp = mock.Mock(return_value=mock.Mock(**{"send_message.return_value": {"b@x.in": (550, b"no")},
                                                   "quit.side_effect": smtplib.SMTPServerDisconnected("bye")}))
        self.assertEqual(self.deliver(smtp), ["a@x.in"])


class OddLoginReplies(unittest.TestCase):
    def test_a_message_that_is_not_text_is_recorded_not_a_crash(self):
        class Odd(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, body):
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.reply(b"<html>ok</html>")

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.reply(b'{"status": false, "message": {"email": ["Enter a valid address"]}}')

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Odd)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        for script, prefix, table in (("portal_monitor.py", "ENOTESHEET_", "e_notesheet"),
                                      ("vipatra_monitor.py", "VIPATRA_", "vipatra")):
            with self.subTest(script=script):
                db = _setup.TMP / f"odd-{table}.db"
                env = dict(os.environ, MONITOR_DB=str(db), TIMEOUT="3", **{
                    prefix + "TARGET_URL": base + "/", prefix + "LOGIN_URL": base + "/login",
                    prefix + "LOG_FILE": str(_setup.TMP / f"odd-{table}.log")})
                r = subprocess.run([sys.executable, str(_setup.ROOT / "cron" / "monitors" / script), "--no-email"],
                                   env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 1, r.stdout[-400:])
                con = sqlite3.connect(db)
                rows = con.execute(f"SELECT status, check2_detail FROM {table}").fetchall()
                con.close()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0][0], "OFFLINE")
                self.assertIn("Enter a valid address", rows[0][1])


class TimeLimits(unittest.TestCase):
    def test_a_script_may_use_all_of_its_own_limits(self):
        # 2 tests x 2 tries x (2 x 15 s) + 2 pauses of 5 s = 130 s: more than the old 120 s limit
        self.assertGreaterEqual(deadline.longest_run(15), 130)
        self.assertGreaterEqual(deadline.longest_run("30", email=True), 250 + 75)
        self.assertEqual(deadline.longest_run("nonsense"), deadline.longest_run(15))


class OpenIncident(unittest.TestCase):
    def test_same_answer_as_the_full_history(self):
        path = _setup.fresh_db("incident.db")
        con = sqlite3.connect(path)
        con.row_factory = sqlite3.Row
        self.addCleanup(con.close)
        for pattern in ("", "+", "-", "+-", "-+", "+--", "-+--", "--+"):
            con.execute("DELETE FROM mirror")
            for i, c in enumerate(pattern):
                con.execute("INSERT INTO mirror(checked_at,url,status,homepage_ok) VALUES (?,'u',?,1)",
                            (f"2026-12-0{i + 1} 09:00:00", "ONLINE" if c == "+" else "OFFLINE"))
            full = dashboard.incidents(con, "mirror", limit=1)
            want = full[0] if full and full[0]["ongoing"] else None
            got = dashboard.open_incident(con, "mirror")
            self.assertEqual(got and (got["start"], got["checks"]), want and (want["start"], want["checks"]), pattern)


class SchedulerUpkeep(unittest.TestCase):
    def test_old_history_goes_while_running_and_the_heartbeat_tells_the_truth(self):
        path = _setup.fresh_db("upkeep.db")
        clock = [datetime(2026, 1, 1, 12, 0)]
        s = autotests.Scheduler(path, _setup.ROOT, manual_tests.Hub(), env={"AUTO_KEEP_DAYS": "10"}, clock=lambda: clock[0])
        s.save_scheduled({"enabled": False})
        self.assertFalse(s.any_enabled())
        with s._db() as con:
            con.execute("INSERT INTO auto_rounds(kind,slot,planned_for,status) VALUES ('random','r1','2026-01-01 09:00:00','completed')")
        clock[0] += timedelta(days=11)
        s.tick()
        with s._db() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM auto_rounds").fetchone()[0], 0)
        self.assertFalse(s.alive())            # no thread: not alive, however fresh the last look is


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = _setup.fresh_db("hard-http.db")
        cls.saved = (dashboard.DB_PATH, dashboard.RUNNER, dashboard.SCHED, dashboard.Handler.user, dashboard.Handler.password)
        dashboard.DB_PATH = cls.db
        dashboard.Handler.user, dashboard.Handler.password = "jürgen", "a-long-test-password-1"
        dashboard.RUNNER = manual_tests.Runner(cls.db, _setup.ROOT, dashboard.HUB)
        dashboard.SCHED = autotests.Scheduler(cls.db, _setup.ROOT, dashboard.HUB)
        cls.srv = dashboard.Server(("127.0.0.1", 0), dashboard.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        (dashboard.DB_PATH, dashboard.RUNNER, dashboard.SCHED, dashboard.Handler.user, dashboard.Handler.password) = cls.saved

    def ask(self, method, path, body=None, cookie=None, read=True):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=20)
        self.addCleanup(c.close)
        h = {"X-Zembo": "1"}
        if cookie:
            h["Cookie"] = cookie
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        return (r, r.read()) if read else r

    def sign_in(self):
        r, _ = self.ask("POST", "/login", {"username": "jürgen", "password": "a-long-test-password-1"})
        self.assertEqual(r.status, 200)
        return r.getheader("Set-Cookie").split(";")[0]

    def test_a_user_name_with_accents_can_stay_signed_in(self):
        r, _ = self.ask("GET", "/api/overview", cookie=self.sign_in())
        self.assertEqual(r.status, 200)

    def test_head_gets_headers_and_no_body(self):
        r, body = self.ask("HEAD", "/login")
        self.assertEqual((r.status, body), (200, b""))
        self.assertGreater(int(r.getheader("Content-Length")), 0)
        self.assertEqual(self.ask("HEAD", "/")[0].status, 302)
        self.assertEqual(self.ask("HEAD", "/api/overview")[0].status, 401)

    def test_an_unknown_method_is_answered(self):
        err = io.StringIO()
        with redirect_stderr(err):
            r, _ = self.ask("PUT", "/login")
        self.assertEqual(r.status, 501)
        self.assertNotIn("Traceback", err.getvalue())

    def test_healthz_needs_no_login_and_reports_a_dead_scheduler(self):
        r, body = self.ask("GET", "/healthz")
        self.assertEqual((r.status, json.loads(body)), (200, {"ok": True}))
        dashboard.SCHED.started = True         # switched on, but its thread is gone
        try:
            self.assertEqual(self.ask("GET", "/healthz")[0].status, 503)
        finally:
            dashboard.SCHED.started = False

    def test_a_huge_id_is_not_found_instead_of_a_server_error(self):
        cookie = self.sign_in()
        for path in ("/api/auto/round/", "/api/manual/run/"):
            self.assertEqual(self.ask("GET", path + "9" * 30, cookie=cookie)[0].status, 404)

    def test_signing_out_ends_the_live_stream(self):
        cookie = self.sign_in()
        r = self.ask("GET", "/api/events", cookie=cookie, read=False)
        self.assertEqual(r.status, 200)
        self.assertIn(b"retry", r.fp.readline())
        self.ask("POST", "/logout", {}, cookie=cookie)
        time.sleep(0.2)
        dashboard.HUB.publish({"type": "checks", "secret": 1})
        self.assertNotIn(b"secret", r.read())  # ends, and without the event


if __name__ == "__main__":
    unittest.main()
