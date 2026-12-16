"""Normal users: they can do everything except change the admin's pages, and the server itself refuses it."""
import base64
import json
import sqlite3
import unittest
from unittest import mock

import _setup  # noqa: F401  (paths)
import activity
import dashboard
import manual_tests
from test_hardening import Http as _Http

PW = "ravi-long-password"


class Accounts(_Http):
    def setUp(self):
        with sqlite3.connect(self.db) as con:
            con.execute("DELETE FROM dashboard_users")
            con.execute("DELETE FROM activity_log")
        dashboard.LOCKOUT.ok("127.0.0.1")
        slow = mock.patch.object(dashboard.time, "sleep")
        slow.start()
        self.addCleanup(slow.stop)
        self.admin = self.sign_in()

    def post(self, path, body, cookie):
        r, data = self.ask("POST", path, body, cookie)
        return r.status, json.loads(data)

    def get(self, path, cookie):
        r, data = self.ask("GET", path, cookie=cookie)
        return r.status, json.loads(data)

    def login(self, name, password):
        r, _ = self.ask("POST", "/login", {"username": name, "password": password})
        return r.getheader("Set-Cookie").split(";")[0] if r.status == 200 else None

    def add_ravi(self):
        status, d = self.post("/api/users", {"username": "ravi", "password": PW}, self.admin)
        self.assertEqual(status, 200, d)
        return d["users"][0]["id"], self.login("ravi", PW)

    def test_a_user_sees_the_admin_pages_but_cannot_change_them(self):
        _, ravi = self.add_ravi()
        for path in ("/api/auto/random", "/api/auto/scheduled", "/api/notify"):
            self.assertEqual([self.get(path, c)[1]["can_edit"] for c in (ravi, self.admin)], [False, True])
        before = [self.get(p, self.admin)[1] for p in ("/api/auto/random", "/api/auto/scheduled", "/api/notify")]
        for path, body in (("/api/auto/random/settings", {"enabled": True, "count": 9, "interval_hours": 9}),
                           ("/api/auto/scheduled/settings", {"enabled": False}),
                           ("//api//auto/random/settings", {"enabled": True, "count": 9, "interval_hours": 9}),
                           ("/api/notify/recipient", {"email": "x@example.com"}), ("/api/notify/recipient/1", {"enabled": False}),
                           ("/api/notify/recipient/1/delete", {}), ("/api/notify/map", {"recipient": 1, "site": "*", "enabled": False}),
                           ("/api/mail/recipients", {}), ("/api/users", {"username": "evil", "password": PW}),
                           ("/api/users/1/password", {"password": PW}), ("/api/users/1/remove", {})):
            self.assertIn(self.post(path, body, ravi)[0], (401, 403) if path.startswith("//") else (403,), path)
        self.assertEqual(self.get("/api/users", ravi)[0], 403)
        after = [self.get(p, self.admin)[1] for p in ("/api/auto/random", "/api/auto/scheduled", "/api/notify")]
        for a, b, keys in zip(before, after, (("enabled", "count", "interval_hours"), ("enabled", "slots"), ("recipients",))):
            self.assertEqual([a[k] for k in keys], [b[k] for k in keys])

    def test_a_user_can_do_the_rest_under_their_own_name(self):
        _, ravi = self.add_ravi()
        self.assertEqual(self.get("/api/overview", ravi)[1]["me"], {"name": "ravi", "admin": False})
        self.assertEqual(self.get("/api/overview", self.admin)[1]["me"], {"name": "jürgen", "admin": True})
        with mock.patch.object(manual_tests.Runner, "start", return_value=({"id": 1, "site_name": "Mirror"}, True)) as start, \
             mock.patch.object(dashboard.add_site, "add", side_effect=ValueError("reached")):
            self.assertEqual(self.post("/api/manual/run", {"site": "mirror"}, ravi)[0], 202)
            self.assertEqual(self.post("/api/sites/add", {"url": "https://a.example.com"}, ravi), (400, {"error": "reached"}))
        start.assert_called_with("mirror", "ravi")
        rows = activity.listing(self.db, {}, 1, 50)["rows"]
        self.assertEqual([(r["user"], r["action"]) for r in rows[:2]], [("ravi", "test"), ("ravi", "login")])

    def test_removal_and_a_new_password_end_open_sessions(self):
        uid, old = self.add_ravi()
        self.assertEqual(self.post(f"/api/users/{uid}/password", {"password": "another-password"}, self.admin)[0], 200)
        self.assertEqual(self.get("/api/overview", old)[0], 401)
        self.assertIsNone(self.login("ravi", PW))
        new = self.login("RAVI", "another-password")
        self.assertEqual(self.get("/api/overview", new)[1]["me"]["name"], "ravi")
        self.post(f"/api/users/{uid}/remove", {}, self.admin)
        self.assertEqual(self.get("/api/overview", new)[0], 401)
        _, again = self.add_ravi()      # the same name later is a different person
        self.assertEqual((self.get("/api/overview", new)[0], self.get("/api/overview", again)[0]), (401, 200))

    def test_bad_names_and_passwords_are_refused_and_never_stored(self):
        self.add_ravi()
        for name, password in (("ravi", PW), ("Ravi", PW), ("ab", PW), ("a b c", PW), ("a\nbcd", PW), (None, PW),
                               ("priya", "short"), ("priya", None), ("priya", "x" * 201)):
            self.assertEqual(self.post("/api/users", {"username": name, "password": password}, self.admin)[0], 400, name)
        with mock.patch.object(dashboard.Handler, "user", "boss"):
            boss = self.login("boss", "a-long-test-password-1")
            self.assertEqual(self.post("/api/users", {"username": "BOSS", "password": PW}, boss)[0], 400)
        with sqlite3.connect(self.db) as con:
            stored = repr([con.execute(f"SELECT * FROM {t}").fetchall() for t in ("dashboard_users", "activity_log")])
        self.assertNotIn(PW, stored)
        self.assertIsNone(self.login("nobody", PW))
        self.assertIsNone(self.login("ravi", "\ud83d"))

    def test_basic_sign_in_has_the_same_limits(self):
        self.add_ravi()
        c = __import__("http.client", fromlist=["x"]).HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=20)
        self.addCleanup(c.close)
        c.request("POST", "/api/auto/scheduled/settings", "{}",
                  {"X-Zembo": "1", "Authorization": "Basic " + base64.b64encode(f"ravi:{PW}".encode()).decode()})
        self.assertEqual(c.getresponse().status, 403)


for _name in [n for n in dir(_Http) if n.startswith("test")]:     # they run in test_hardening.py
    setattr(Accounts, _name, None)
del _Http

if __name__ == "__main__":
    unittest.main()
