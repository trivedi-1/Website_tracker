"""A website whose testing is switched off is skipped by every kind of test."""
import sqlite3
import subprocess
import sys
import time
import unittest
from datetime import datetime

import _setup
import autotests
import manual_tests
import monitor_db
from sites import SITES

OFF = "gpi_website"


class SiteSwitch(unittest.TestCase):
    def setUp(self):
        self.db = _setup.fresh_db(f"switch-{self.id().rsplit('.', 1)[-1]}.db")

    def test_switch_off_and_on(self):
        self.assertEqual(monitor_db.paused_sites(self.db), set())
        monitor_db.set_testing(OFF, False, "tester", self.db)
        monitor_db.set_testing(OFF, False, "tester", self.db)   # twice is fine
        self.assertEqual(monitor_db.paused_sites(self.db), {OFF})
        monitor_db.set_testing(OFF, True, "tester", self.db)
        self.assertEqual(monitor_db.paused_sites(self.db), set())
        with self.assertRaises(ValueError):
            monitor_db.set_testing("nope", False, "tester", self.db)

    def test_manual_tests_skip_it(self):
        monitor_db.set_testing(OFF, False, path=self.db)
        runner = manual_tests.Runner(self.db, _setup.ROOT, manual_tests.Hub())
        with self.assertRaises(ValueError):
            runner.start(OFF)
        started = []
        runner.start = lambda t, user="": started.append(t)   # do not contact real websites
        runner.start_all()
        self.assertEqual(sorted(started), sorted(s["table"] for s in SITES if s["table"] != OFF))

    def test_switched_off_while_waiting_is_not_a_failure(self):
        runner = manual_tests.Runner(self.db, _setup.ROOT, manual_tests.Hub(), max_parallel=1)
        runner.slots.acquire()                                # keep the test queued
        run, _ = runner.start(OFF)
        monitor_db.set_testing(OFF, False, path=self.db)
        runner.slots.release()
        for _ in range(100):
            if runner.get(run["id"])["status"] not in manual_tests.ACTIVE:
                break
            time.sleep(0.05)
        self.assertEqual(runner.get(run["id"])["status"], "interrupted")

    def test_database_from_before_the_switch(self):
        con = sqlite3.connect(self.db)
        with con:
            con.execute("DROP TABLE site_paused")
        con.close()
        self.assertEqual(monitor_db.paused_sites(self.db), set())
        monitor_db.set_testing(OFF, False, path=self.db)
        self.assertEqual(monitor_db.paused_sites(self.db), {OFF})

    def test_automatic_rounds_skip_it(self):
        sched = autotests.Scheduler(self.db, _setup.ROOT, manual_tests.Hub())
        sched._round = lambda *a: None                        # do not contact real websites
        monitor_db.set_testing(OFF, False, path=self.db)
        rid = sched._start_round("scheduled", "morning", autotests.fmt(datetime.now()))
        d = sched.round_detail(rid)
        self.assertEqual(d["total"], len(SITES) - 1)
        self.assertNotIn(OFF, [r["site"] for r in d["runs"]])
        for s in SITES:
            monitor_db.set_testing(s["table"], False, path=self.db)
        rid = sched._start_round("random", "r1", autotests.fmt(datetime.now()))
        d = sched.round_detail(rid)
        self.assertEqual((d["status"], d["runs"]), ("skipped", []))

    def test_cron_script_tests_nothing(self):
        monitor_db.set_testing(OFF, False, path=self.db)
        script = _setup.ROOT / "cron" / "monitors" / "gpi_website_monitor.py"
        p = subprocess.run([sys.executable, str(script), "--no-email"], capture_output=True, text=True,
                           timeout=60, env=monitor_db.child_env(MONITOR_DB=str(self.db)))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("switched off", p.stdout)
        con = monitor_db.connect(self.db)
        try:
            self.assertEqual(con.execute(f"SELECT COUNT(*) FROM {OFF}").fetchone()[0], 0)
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
