"""The Activity page: every action leaves one line, refused actions leave none, and nothing secret is kept."""
import sqlite3
import unittest
from unittest import mock

import _setup
import activity
import dashboard
import manual_tests
import monitor_db
import sites
from test_hardening import Http as _Http

PASSWORD = "a-long-test-password-1"


class Activity(_Http):
    def setUp(self):
        with sqlite3.connect(self.db) as con:
            con.execute("DELETE FROM activity_log")
        dashboard.LOCKOUT.ok("127.0.0.1")
        self.cookie = self.sign_in()

    def rows(self, **q):
        return activity.listing(self.db, q, 1, 200)["rows"]

    def actions(self):
        return [r["action"] for r in self.rows()][::-1]

    def post(self, path, body, want=200):
        r, data = self.ask("POST", path, body, self.cookie)
        self.assertEqual(r.status, want, data)

    def test_every_kind_of_action_is_recorded(self):
        with mock.patch.object(manual_tests.Runner, "start", return_value=({"id": 7, "site_name": "Mirror"}, True)), \
             mock.patch.object(manual_tests.Runner, "start_all", return_value=[({"id": 8}, True), ({"id": 9}, False)]), \
             mock.patch.object(dashboard.diagnose, "run", return_value={}):
            self.post("/api/manual/run", {"site": "mirror"}, 202)
            self.post("/api/manual/run", {"all": True}, 202)
            self.post("/api/diagnose", {"site": "mirror"})
        self.post("/api/sites/testing", {"site": "mirror", "on": False})
        self.post("/api/sites/testing", {"site": "mirror", "on": False})       # nothing changed: no line
        self.post("/api/sites/testing", {"site": "mirror", "on": True})
        self.post("/api/auto/random/settings", {"enabled": False, "count": 5, "interval_hours": 2})
        self.post("/api/auto/random/settings", {"enabled": False, "count": 5, "interval_hours": 2})
        self.post("/api/auto/scheduled/settings", {"slots": [{"id": "morning", "time": "08:30", "enabled": True}]})
        self.post("/api/notify/recipient", {"email": "new@example.com", "name": "New"})
        rid = dashboard.notify.overview(self.db)["recipients"][-1]["id"]
        self.post("/api/notify/map", {"recipient": rid, "site": "mirror", "enabled": False})
        self.post(f"/api/notify/recipient/{rid}", {"enabled": False})
        self.post(f"/api/notify/recipient/{rid}/delete", {})
        self.assertEqual(self.ask("GET", "/api/rows/mirror.csv", cookie=self.cookie)[0].status, 200)
        self.ask("HEAD", "/api/rows/mirror.csv", cookie=self.cookie)
        self.post("/logout", {})
        self.assertEqual(self.actions(), [
            "login", "test", "test_all", "diagnose", "testing_off", "testing_on", "random", "scheduled", "recipient_add",
            "recipient_sites", "recipient_change", "recipient_remove", "download", "logout"])
        by = {r["action"]: r for r in self.rows()}
        self.assertEqual((by["test"]["user"], by["test"]["ip"], by["test"]["site"]), ("jürgen", "127.0.0.1", "Mirror"))
        self.assertEqual(by["scheduled"]["detail"], "Morning Test 09:00 to 08:30")
        self.assertIn("number of tests", by["random"]["detail"])
        self.assertEqual(by["recipient_sites"]["detail"], "new@example.com no longer gets the emails")
        self.assertEqual(by["recipient_remove"]["detail"], "new@example.com")

    def test_adding_and_removing_a_website_keeps_its_address(self):
        record = {"checked_at": "2026-12-16 10:00:00", "url": "https://a.example.com", "status": "ONLINE", "homepage_ok": 1,
                  "http_code": 200, "error": None}
        self.addCleanup(sites.refresh, _setup.fresh_db("activity-empty.db"))
        with mock.patch.object(dashboard.add_site, "probe", return_value={"record": record, "second": "", "title": "Shop"}):
            self.post("/api/sites/add", {"url": "https://a.example.com"})
        table = next(s["table"] for s in sites.SITES if s.get("custom"))
        self.post("/api/sites/remove", {"site": table})
        gone = dict(record, url="https://b.example.com", http_code=None)
        with mock.patch.object(dashboard.add_site, "probe", return_value={"record": gone, "second": "", "title": ""}):
            self.post("/api/sites/add", {"url": "https://b.example.com"})
        self.assertEqual([(r["action"], r["site"]) for r in self.rows()][::-1][1:],
                         [("site_add", "Shop"), ("site_remove", "Shop"), ("site_add_failed", "")])
        self.assertEqual(len(self.rows(q="https://a.example.com")), 2)

    def test_refused_actions_and_secrets_are_not_recorded(self):
        self.post("/api/sites/testing", {"site": "nope", "on": True}, 400)
        self.post("/api/sites/add", {"url": "not an address"}, 400)
        self.post("/api/sites/remove", {"site": ["x"]}, 400)
        with mock.patch.object(dashboard.time, "sleep"):
            self.ask("POST", "/login", {"username": "typed-a-secret-here", "password": "wrong-secret"})
        self.assertEqual(self.actions(), ["login", "login_failed"])
        with sqlite3.connect(self.db) as con:
            everything = repr(con.execute("SELECT * FROM activity_log").fetchall())
        self.assertNotIn("secret", everything)
        self.assertNotIn(PASSWORD, everything)

    def test_the_page_needs_a_sign_in_and_filters(self):
        self.assertEqual(self.ask("GET", "/api/activity")[0].status, 401)
        self.assertEqual(self.ask("GET", "/api/activity.csv")[0].status, 401)
        self.assertEqual(self.ask("GET", "/api/activity?page=x", cookie=self.cookie)[0].status, 400)
        activity.record(self.db, "site_add", "admin", "", "=1+1", "100% ok")
        self.assertEqual([r["action"] for r in self.rows(group="websites")], ["site_add"])
        self.assertEqual(len(self.rows(q="0% o")), 1)
        self.assertEqual(self.rows(q="%%"), [])
        self.assertEqual(self.rows(to="2001-01-01"), [])
        self.assertEqual(self.rows(q="Added a web")[0]["action"], "site_add")
        _, body = self.ask("GET", "/api/activity.csv", cookie=self.cookie)
        self.assertIn(b"'=1+1", body)

    def test_a_database_problem_does_not_stop_the_action(self):
        self.addCleanup(monitor_db.set_testing, "vipatra", True, "", self.db)
        with mock.patch.object(activity, "_db", side_effect=sqlite3.OperationalError("locked")), mock.patch("sys.stderr"):
            self.post("/api/sites/testing", {"site": "vipatra", "on": False})
        self.assertIn("vipatra", monitor_db.paused_sites(self.db))


class OldHistory(unittest.TestCase):
    def test_saved_tests_are_copied_once_and_old_rows_expire(self):
        db = _setup.fresh_db("activity-old.db")
        with sqlite3.connect(db) as con:
            add = "INSERT INTO manual_runs(site,status,requested_at,triggered_by) VALUES ('mirror',?,?,'admin')"
            con.execute(add, ("passed", "2001-01-01 10:00:00"))
            con.execute(add, ("failed", activity.datetime.now().strftime(activity.FMT)))
        for _ in range(2):
            activity.setup(db, {"mirror": "Mirror"}, 365)
        rows = activity.listing(db, {}, 1, 50)["rows"]
        self.assertEqual([(r["action"], r["site"], r["result"]["failed"]) for r in rows], [("test", "Mirror", 1)])


# the parent's own tests run in test_hardening.py, not twice
for _name in [n for n in dir(_Http) if n.startswith("test")]:
    setattr(Activity, _name, None)
del _Http

if __name__ == "__main__":
    unittest.main()
