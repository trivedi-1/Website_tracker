"""Websites added from the dashboard: the address guard, the two tests, and every kind of run."""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import _setup
import add_site
import autotests
import diagnose
import mail_drafts
import manual_tests
import monitor_db
import netguard
import notify
import sites

sys.path.insert(0, str(_setup.ROOT / "cron" / "monitors"))
import custom_monitor


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body, ctype="text/html", extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/away":
            return self.reply(302, b"", extra=[("Location", "file:///etc/passwd")])
        self.reply(200, b"<html><head><title>My Test &amp; Site</title></head><body>hello</body></html>")

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/boom":
            return self.reply(500, b"error: email not registered handler crashed")
        message = "Utilisateur n\u2019existe pas" if self.path == "/fr" else "Email not registered"
        self.reply(400, json.dumps({"status": False, "message": message}).encode(), "application/json")


class AddSite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.db = _setup.fresh_db(f"add-{self.id().rsplit('.', 1)[-1]}.db")
        env = mock.patch.dict(os.environ, {"ALLOW_PRIVATE_SITES": "true", "MONITOR_DB": str(self.db)})
        env.start()
        self.addCleanup(env.stop)
        sites.refresh(self.db)
        self.addCleanup(sites.refresh, _setup.fresh_db("add-empty.db"))

    def add(self, **body):
        return add_site.add(self.db, dict({"url": self.base + "/"}, **body), "tester")

    def rows(self, table):
        con = sqlite3.connect(self.db)
        try:
            return con.execute(f"SELECT status, check2_type, check2_ok FROM {table}").fetchall()
        finally:
            con.close()

    def test_address_guard(self):
        for bad in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "::ffff:127.0.0.1",
                    "fd00::1", "100.64.0.1", "0.0.0.0"):
            self.assertFalse(netguard.address_ok(bad), bad)
        self.assertTrue(netguard.address_ok("8.8.8.8"))
        self.assertTrue(netguard.address_ok("10.0.0.5", allow_private=True))
        self.assertFalse(netguard.address_ok("169.254.169.254", allow_private=True))

    def test_private_address_is_refused(self):
        with mock.patch.dict(os.environ, {"ALLOW_PRIVATE_SITES": "false"}):
            with self.assertRaisesRegex(ValueError, "private or internal"):
                self.add()
        self.assertEqual(monitor_db.custom_sites(self.db), [])

    def test_bad_input(self):
        for body in ({}, {"url": "ftp://example.com"}, {"url": "file:///etc/passwd"}, {"url": "http://a:b@example.com"},
                     {"url": "nonsense"}, {"url": 5}, {"url": "example.com", "login_url": "example.com/api"},
                     {"url": "example.com", "name": "x" * 61}, {"url": sites.BUILTIN[0]["url"]}):
            with self.assertRaises(ValueError, msg=body):
                add_site.add(self.db, body)

    def test_add_with_content_check(self):
        notify.add(self.db, "a@b.co")
        res = self.add()
        t = res["table"]
        self.assertTrue(res["added"])
        self.assertEqual((res["name"], res["expect_text"]), ("My Test & Site", "My Test & Site"))
        self.assertEqual(self.rows(t), [("ONLINE", "content", 1)])
        self.assertEqual(sites.BY_TABLE[t]["check"], "content")
        self.assertEqual(notify.recipients_for(self.db, t), ["a@b.co"])
        with self.assertRaisesRegex(ValueError, "already monitored"):
            self.add()

    def test_add_with_login_check(self):
        res = self.add(name="Portal", login_url=self.base + "/api/login", login_expect="not registered")
        self.assertEqual(self.rows(res["table"]), [("ONLINE", "login", 1)])
        self.assertEqual(res["record"]["check2_detail"], "http=400 msg=Email not registered")

    def test_unreachable_needs_confirmation(self):
        url = "http://127.0.0.1:1/"
        self.assertFalse(add_site.add(self.db, {"url": url})["added"])
        self.assertEqual(monitor_db.custom_sites(self.db), [])
        self.assertTrue(add_site.add(self.db, {"url": url, "force": True})["added"])
        self.assertEqual(self.rows("custom_1"), [("OFFLINE", "content", 0)])

    def test_redirect_to_a_file_is_refused(self):
        r = add_site.add(self.db, {"url": self.base + "/away"})
        self.assertFalse(r["record"]["homepage_ok"])
        self.assertNotIn("root:", json.dumps(r))

    def test_every_kind_of_run_and_removal(self):
        t = self.add()["table"]
        runner = manual_tests.Runner(self.db, _setup.ROOT, manual_tests.Hub(), timeout=60)
        run, _ = runner.start(t)
        for _ in range(100):
            if runner.get(run["id"])["status"] not in manual_tests.ACTIVE:
                break
            time.sleep(0.2)
        self.assertEqual(runner.get(run["id"])["status"], "passed")

        sched = autotests.Scheduler(self.db, _setup.ROOT, manual_tests.Hub())
        script = _setup.ROOT / "cron" / "monitors" / "custom_monitor.py"
        cron = subprocess.run([sys.executable, str(script), "--all", "--no-email"], capture_output=True,
                              text=True, env=dict(os.environ), timeout=60)
        self.assertEqual(cron.returncode, 0, cron.stdout + cron.stderr)
        self.assertEqual(len(self.rows(t)), 2)          # the first check and the cron run
        code, problem, _ = sched._exec_site("scheduled", 0, 0, t)
        self.assertEqual((code, problem), (0, None))

        monitor_db.set_testing(t, False, "tester", self.db)
        with self.assertRaisesRegex(ValueError, "switched off"):
            runner.start(t)

        add_site.remove(self.db, t)
        self.assertNotIn(t, sites.BY_TABLE)
        self.assertEqual(len(self.rows(t)), 3)          # results are kept
        with self.assertRaises(ValueError):
            add_site.remove(self.db, sites.BUILTIN[0]["table"])
        self.assertNotEqual(self.add()["table"], t)     # an id is never reused

    def test_login_reply(self):
        self.assertTrue(custom_monitor.login(self.base + "/fr", "n\u2019existe pas", 5, True)["ok"])
        with mock.patch.object(custom_monitor, "RETRIES", 0):
            self.assertFalse(custom_monitor.login(self.base + "/boom", "not registered", 5, True)["ok"])

    def test_nothing_reaches_a_refused_address(self):
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        closed = free.getsockname()[1]
        free.close()
        for url in (self.base + "/", f"http://127.0.0.1:{closed}/"):   # open and closed port look the same
            with self.assertRaisesRegex(Exception, "private or internal"):
                netguard.opener(False).open(url, timeout=3)
        out = diagnose._http(self.base + "/", diagnose.UA_MONITOR, 3, netguard.opener(False))
        self.assertIsNone(out["status"])
        self.assertIn("private or internal", out["error"])

    def test_adding_is_not_mistaken_for_cron(self):
        t = self.add()["table"]
        sched = autotests.Scheduler(self.db, _setup.ROOT, manual_tests.Hub())
        self.assertEqual(sched.other_checks()["count"], 0)
        monitor_db.save(t, dict(custom_monitor.to_record(
            {"url": self.base}, {"ok": True, "status_code": 200, "reason": "OK", "response_ms": 1, "error": None},
            {"ok": True, "type": "content", "detail": "", "ms": 1, "error": None}), email_status="disabled"), self.db)
        sched._other = None
        self.assertEqual(sched.other_checks()["count"], 1)       # a real cron run still counts

    def test_full_scheduled_round_and_history_after_removal(self):
        t = self.add(name="Round Site")["table"]
        for s in sites.BUILTIN:       # keep the round local: only the added website is switched on
            monitor_db.set_testing(s["table"], False, "tester", self.db)
        sched = autotests.Scheduler(self.db, _setup.ROOT, manual_tests.Hub())
        rid = sched._start_round("scheduled", "morning", "2026-01-01 09:00:00")
        for _ in range(150):
            if sched.round_detail(rid)["status"] != "running":
                break
            time.sleep(0.2)
        d = sched.round_detail(rid)
        self.assertEqual((d["status"], d["total"], d["passed"]), ("completed", 1, 1))
        add_site.remove(self.db, t)
        self.assertEqual(sched.round_detail(rid)["runs"][0]["site_name"], "Round Site")

    def test_emails(self):
        t = self.add(name='Caf\u00e9 "North"')["table"]
        site = monitor_db.custom_sites(self.db)[0]
        cfg = dict(custom_monitor.DEFAULTS, SMTP_USER="u@b.co", SMTP_PASSWORD="x", MAIL_TO="a@b.co",
                   ALLOW_PRIVATE_SITES="true")
        args = mock.Mock(email=True, dry_run=False)
        with mock.patch("smtplib.SMTP") as smtp, mock.patch.object(monitor_db, "DB_PATH", self.db):
            smtp.return_value.send_message.return_value = {}
            self.assertEqual(custom_monitor.monitor(site, cfg, args), 0)
        msg = smtp.return_value.send_message.call_args[0][0]
        self.assertEqual(msg["To"], "a@b.co")
        sender = msg["From"].addresses[0]
        self.assertEqual((sender.display_name, sender.addr_spec), ("Caf\u00e9 North Monitor", "u@b.co"))
        self.assertIn('Caf\u00e9 "North" is Online', str(msg["Subject"]))
        self.assertNotIn("<img", msg.get_body(("html",)).get_content())
        self.assertEqual([r[0] for r in self.rows(t)], ["ONLINE", "ONLINE"])   # first test, then this run
        row = {"checked_at": "2026-01-01 10:00:00", "status": "ONLINE", "url": site["url"], "homepage_ok": 1,
               "http_code": 200, "check2_type": "content", "check2_ok": 1, "check2_detail": "page is not blank"}
        info = sites.BY_TABLE[t]     # the hand-written Mail draft page (switched off by default)
        draft = mail_drafts.clean_fields(info, row, {})
        with mock.patch("smtplib.SMTP"):
            mail_drafts.send({"SMTP_USER": "u@b.co", "SMTP_PASSWORD": "x"}, info, row, draft, ["a@b.co"])
        self.assertNotIn("<img", mail_drafts.render_html(info, row, draft, logo_src="/logos/"))

    def test_database_from_before(self):
        con = sqlite3.connect(self.db)
        con.execute("DROP TABLE custom_sites")
        con.commit()
        con.close()
        self.assertEqual(monitor_db.custom_sites(self.db), [])
        self.assertTrue(self.add()["added"])


if __name__ == "__main__":
    unittest.main()
