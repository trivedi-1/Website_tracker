import random
import sqlite3
import unittest
from datetime import date, datetime, timedelta

import _setup
import autotests
import manual_tests


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def new_scheduler(name, start):
    db = _setup.fresh_db(name)
    clock = Clock(start)
    s = autotests.Scheduler(db, _setup.ROOT, manual_tests.Hub(), env={}, clock=clock, rng=random.Random(1))
    s._round = lambda kind, rid, run_ids: s.active.pop(kind, None)       # no real websites in a unit test
    return s, clock, db


def count(db, sql, *args):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql, args).fetchone()[0]
    finally:
        con.close()


class DrawTimes(unittest.TestCase):
    def test_count_bounds_gaps_and_order(self):
        rng = random.Random(7)
        start = datetime(2026, 12, 11, 8)
        for count_, hours in ((1, 1), (3, 6), (10, 1), (50, 1), (50, 168)):
            end = start + timedelta(hours=hours)
            t = autotests.draw_times(start, end, count_, rng)
            self.assertEqual(len(t), min(count_, hours * 3600 // 60))
            self.assertEqual(t, sorted(t))
            self.assertTrue(all(start <= x < end for x in t))
            self.assertTrue(all((b - a).total_seconds() >= 60 for a, b in zip(t, t[1:])))

    def test_window_too_small(self):
        s = datetime(2026, 12, 11, 8)
        self.assertEqual(autotests.draw_times(s, s + timedelta(seconds=30), 3, random.Random(1)), [])


class Validation(unittest.TestCase):
    CUR = {"enabled": True, "slots": [{"id": i, "label": l, "time": t, "enabled": True} for i, l, t in autotests.SLOT_DEFAULTS]}

    def test_times(self):
        for ok in ("09:00", "07:05", "23:59", "00:00"):
            autotests.valid_hhmm(ok)
        for bad in ("24:00", "12:60", "noon", "", "9", "9:05", "09:0", "09:00:00", None, 900):
            with self.assertRaises(ValueError):
                autotests.valid_hhmm(bad)

    def test_scheduled_settings(self):
        out = autotests.clean_scheduled({"slots": [{"id": "morning", "time": "07:30"}]}, self.CUR)
        self.assertEqual(out["slots"][0]["time"], "07:30")
        with self.assertRaises(ValueError):       # two enabled slots at one time
            autotests.clean_scheduled({"slots": [{"id": "night", "time": "09:00"}]}, self.CUR)
        with self.assertRaises(ValueError):       # "no" is not false
            autotests.clean_scheduled({"enabled": "no"}, self.CUR)
        with self.assertRaises(ValueError):
            autotests.clean_scheduled({"slots": "x"}, self.CUR)

    def test_random_settings(self):
        cur = {"enabled": False, "count": 3, "interval_hours": 6}
        self.assertEqual(autotests.clean_random({"enabled": True, "count": "5"}, cur),
                         {"enabled": True, "count": 5, "interval_hours": 6})
        for bad in ({"count": 0}, {"count": 51}, {"count": 2.5}, {"count": True}, {"count": "x"},
                    {"interval_hours": 169}, {"interval_hours": 0}, {"enabled": "yes"}):
            with self.assertRaises(ValueError, msg=bad):
                autotests.clean_random(bad, cur)


class SchedulerRuns(unittest.TestCase):
    def morning(self, h=9, m=0, s=0):
        """Server-local time of h:m:s IST on 11 Dec 2026."""
        return autotests.slot_fire(date(2026, 12, 11), f"{h:02d}:{m:02d}") + timedelta(seconds=s)

    def test_a_slot_runs_exactly_once(self):
        s, clock, db = new_scheduler("sch1.db", self.morning(8))
        clock.t = self.morning(9, 0, 30)
        for _ in range(5):                       # the scheduler ticks every 10 s
            s.tick()
        self.assertEqual(count(db, "SELECT COUNT(*) FROM auto_rounds WHERE kind='scheduled' AND slot='morning'"), 1)
        self.assertEqual(count(db, "SELECT COUNT(*) FROM auto_runs"), 12)          # one per website
        s2 = autotests.Scheduler(db, _setup.ROOT, manual_tests.Hub(), env={}, clock=clock)   # a restart
        s2._round = lambda *a: None
        s2.tick()
        self.assertEqual(count(db, "SELECT COUNT(*) FROM auto_rounds WHERE slot='morning'"), 1)

    def test_too_late_is_recorded_as_missed_not_run(self):
        s, clock, db = new_scheduler("sch2.db", self.morning(8))
        clock.t = self.morning(9, 45)            # 45 min late, grace is 30
        s.tick()
        self.assertEqual(count(db, "SELECT status FROM auto_rounds WHERE slot='morning'"), "missed")
        self.assertEqual(count(db, "SELECT COUNT(*) FROM auto_runs"), 0)

    def test_nothing_before_the_time_and_when_switched_off(self):
        s, clock, db = new_scheduler("sch3.db", self.morning(8))
        clock.t = self.morning(8, 59)
        s.tick()
        self.assertEqual(count(db, "SELECT COUNT(*) FROM auto_rounds"), 0)
        s.save_scheduled({"enabled": False})
        clock.t = self.morning(9, 0, 10)
        s.tick()
        self.assertEqual(count(db, "SELECT COUNT(*) FROM auto_rounds"), 0)

    def test_restart_marks_unfinished_rounds_interrupted_and_never_reruns(self):
        s, clock, db = new_scheduler("sch4.db", self.morning(8))
        clock.t = self.morning(9, 0, 5)
        s.tick()
        con = sqlite3.connect(db)
        con.execute("UPDATE auto_rounds SET status='running'")
        con.execute("UPDATE auto_runs SET status='running'")
        con.commit()
        con.close()
        s2 = autotests.Scheduler(db, _setup.ROOT, manual_tests.Hub(), env={}, clock=clock)
        s2._round = lambda *a: None
        self.assertEqual(count(db, "SELECT status FROM auto_rounds"), "interrupted")
        self.assertEqual(count(db, "SELECT COUNT(*) FROM auto_runs WHERE status='interrupted'"), 12)
        s2.tick()
        self.assertEqual(count(db, "SELECT COUNT(*) FROM auto_rounds"), 1)


class RandomPlan(unittest.TestCase):
    def test_plan_replan_and_disable(self):
        start = autotests.slot_fire(date(2026, 12, 11), "10:00")
        s, clock, db = new_scheduler("rnd1.db", start)
        s.save_random({"enabled": True, "count": 3, "interval_hours": 2})
        pend = "SELECT COUNT(*) FROM random_plan WHERE state='pending'"
        self.assertEqual(count(db, pend), 3)
        self.assertEqual(count(db, "SELECT COUNT(*) FROM random_plan WHERE planned_for < ? OR planned_for > ?",
                               autotests.fmt(start), autotests.fmt(start + timedelta(hours=2))), 0)
        s.save_random({"count": 5})              # saving re-plans from now: the old times are dropped
        self.assertEqual(count(db, pend), 5)
        s.save_random({"enabled": False})
        self.assertEqual(count(db, pend), 0)

    def test_due_time_runs_once_and_next_window_starts(self):
        start = autotests.slot_fire(date(2026, 12, 11), "10:00")
        s, clock, db = new_scheduler("rnd2.db", start)
        s.save_random({"enabled": True, "count": 2, "interval_hours": 1})
        clock.t = start + timedelta(minutes=61)  # the 1-hour window is over: its two times have fallen due
        s.tick()
        s.tick()
        done = count(db, "SELECT COUNT(*) FROM auto_rounds WHERE kind='random'")
        self.assertEqual(done, 2)                                                  # each planned time handled once
        self.assertEqual(count(db, "SELECT COUNT(*) FROM random_plan WHERE state='pending'"), 2)   # next window planned


if __name__ == "__main__":
    unittest.main()
