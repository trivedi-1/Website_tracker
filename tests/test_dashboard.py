import http.client
import json
import re
import socket
import sqlite3
import threading
import time
import unittest

import _setup
import dashboard

USER, PASSWORD = "tester", "a-long-test-password-1"


class Sessions(unittest.TestCase):
    def test_roundtrip_tamper_expiry_and_user(self):
        token, exp = dashboard.make_session(USER, False)
        self.assertTrue(dashboard.check_session(token, USER))
        self.assertFalse(dashboard.check_session(token, "someone-else"))
        self.assertFalse(dashboard.check_session(token[:-2] + ("aa" if token[-2:] != "aa" else "bb"), USER))
        self.assertFalse(dashboard.check_session("garbage", USER))
        self.assertFalse(dashboard.check_session("", USER))
        real = time.time
        try:
            dashboard.time.time = lambda: real() + 13 * 3600         # past the 12 h session
            self.assertFalse(dashboard.check_session(token, USER))
            long_token, _ = dashboard.make_session(USER, True)
            self.assertTrue(dashboard.check_session(long_token, USER))   # "keep me signed in" lasts 30 days
        finally:
            dashboard.time.time = real

    def test_every_sign_in_is_its_own_token_and_sign_out_revokes_only_that_one(self):
        a, _ = dashboard.make_session(USER, False)
        b, _ = dashboard.make_session(USER, False)
        self.assertNotEqual(a, b)
        dashboard.revoke_session(a)
        self.assertFalse(dashboard.check_session(a, USER))
        self.assertTrue(dashboard.check_session(b, USER))
        dashboard.revoke_session("not a token")                      # must not raise


class Lockout(unittest.TestCase):
    def test_blocks_after_five_and_resets_on_success(self):
        lo = dashboard.Lockout()
        for _ in range(4):
            lo.fail("1.2.3.4")
        self.assertEqual(lo.blocked("1.2.3.4"), 0)
        lo.fail("1.2.3.4")
        self.assertGreater(lo.blocked("1.2.3.4"), 0)
        self.assertEqual(lo.blocked("5.6.7.8"), 0)                   # other visitors are not affected
        lo2 = dashboard.Lockout()
        for _ in range(4):
            lo2.fail("a")
        lo2.ok("a")
        lo2.fail("a")
        self.assertEqual(lo2.blocked("a"), 0)

    def test_memory_stays_bounded(self):
        lo = dashboard.Lockout()
        for i in range(dashboard.Lockout.MAX_TRACKED * 2):
            lo.fail(f"10.0.{i // 256}.{i % 256}.{i}")
        self.assertLessEqual(len(lo.fails) + len(lo.until), dashboard.Lockout.MAX_TRACKED + 1)


class SearchText(unittest.TestCase):
    def test_percent_underscore_and_backslash_are_plain_characters(self):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE t (id, checked_at, status, error, check2_detail, http_reason)")
        for i, e in enumerate(["50% off", "5000 off", "a_b", "axb", "c:\\dir", "plain"]):
            con.execute("INSERT INTO t VALUES (?,?,?,?,?,?)", (i, "2026-12-11 09:00:00", "ONLINE", e, "", ""))

        def find(text):
            where, args, _ = dashboard.rows_query("t", {"q": text})
            return sorted(r[0] for r in con.execute(f"SELECT error FROM t {where}", args))
        self.assertEqual(find("%"), ["50% off"])
        self.assertEqual(find("_"), ["a_b"])
        self.assertEqual(find("a_b"), ["a_b"])
        self.assertEqual(find("\\"), ["c:\\dir"])
        self.assertEqual(find("off"), ["50% off", "5000 off"])

    def test_spreadsheet_formulas_are_defused(self):
        for v in ("=1+1", "+cmd", "-2", "@sum", "\tx"):
            self.assertTrue(dashboard.csv_safe(v).startswith("'"))
        self.assertEqual(dashboard.csv_safe("fine"), "fine")
        self.assertEqual(dashboard.csv_safe(5), 5)


class Http(unittest.TestCase):
    """A real server on a random local port."""

    @classmethod
    def setUpClass(cls):
        dashboard.Handler.user, dashboard.Handler.password = USER, PASSWORD
        dashboard.Handler.log_message = lambda *a, **k: None          # keep the test output readable
        cls.srv = dashboard.Server(("127.0.0.1", 0), dashboard.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        dashboard.LOCKOUT = dashboard.Lockout()      # each test starts with a clean slate

    def call(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body)
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, data, h)
        r = c.getresponse()
        out = (r.status, {k.lower(): v for k, v in r.getheaders()}, r.read())
        c.close()
        return out

    def sign_in(self, remember=False):
        st, h, _ = self.call("POST", "/login", {"username": USER, "password": PASSWORD, "remember": remember}, {"X-Zembo": "1"})
        self.assertEqual(st, 200)
        return h["set-cookie"].split(";")[0]

    def test_anonymous_visitors_only_get_the_sign_in_files(self):
        self.assertEqual(self.call("GET", "/")[0], 302)
        self.assertEqual(self.call("GET", "/app.js")[0], 302)
        self.assertEqual(self.call("GET", "/api/overview")[0], 401)
        self.assertEqual(self.call("POST", "/api/manual/run", {"all": True}, {"X-Zembo": "1"})[0], 401)
        for public in ("/login", "/login.css", "/login.js", "/theme.js", "/fonts/dmsans-var-latin.woff2"):
            self.assertEqual(self.call("GET", public)[0], 200, public)

    def test_sign_in_cookie_flags_and_wrong_passwords(self):
        st, h, _ = self.call("POST", "/login", {"username": USER, "password": "wrong"}, {"X-Zembo": "1"})
        self.assertEqual(st, 401)
        self.assertEqual(self.call("POST", "/login", {"username": USER, "password": PASSWORD})[0], 403)   # no X-Zembo
        st, h, _ = self.call("POST", "/login", {"username": USER, "password": PASSWORD, "remember": True}, {"X-Zembo": "1"})
        self.assertEqual(st, 200)
        cookie = h["set-cookie"]
        for flag in ("HttpOnly", "SameSite=Strict", "Max-Age="):
            self.assertIn(flag, cookie)
        self.assertEqual(self.call("GET", "/api/overview", headers={"Cookie": cookie.split(";")[0]})[0], 200)

    def test_sign_out_really_ends_the_session(self):
        cookie = self.sign_in()
        self.assertEqual(self.call("GET", "/api/overview", headers={"Cookie": cookie})[0], 200)
        self.assertEqual(self.call("POST", "/logout", {}, {"X-Zembo": "1", "Cookie": cookie})[0], 200)
        self.assertEqual(self.call("GET", "/api/overview", headers={"Cookie": cookie})[0], 401)   # a copied cookie is dead

    def test_post_needs_the_custom_header_even_when_signed_in(self):
        cookie = self.sign_in()
        self.assertEqual(self.call("POST", "/api/diagnose", {"site": "mirror"}, {"Cookie": cookie})[0], 403)

    def test_six_wrong_passwords_lock_the_visitor_out(self):
        codes = [self.call("POST", "/login", {"username": USER, "password": f"bad{i}"}, {"X-Zembo": "1"})[0] for i in range(6)]
        self.assertEqual(codes[:5], [401] * 5)
        self.assertEqual(codes[5], 429)
        self.assertEqual(self.call("POST", "/login", {"username": USER, "password": PASSWORD}, {"X-Zembo": "1"})[0], 429)

    def test_wrong_passwords_from_many_addresses_pause_new_sign_ins(self):
        cookie = self.sign_in()
        codes = [self.call("POST", "/login", {"username": USER, "password": "bad"},
                           {"X-Zembo": "1", "X-Forwarded-For": f"203.0.113.{i}"})[0] for i in range(50)]
        self.assertEqual(codes, [401] * 50)
        good = {"username": USER, "password": PASSWORD}
        fresh = {"X-Zembo": "1", "X-Forwarded-For": "198.51.100.7"}
        self.assertEqual(self.call("POST", "/login", good, fresh)[0], 429)
        self.assertEqual(self.call("POST", "/login", good, {"X-Zembo": "1"})[0], 200)   # from the server itself
        self.assertEqual(self.call("GET", "/api/overview", headers={"Cookie": cookie, **fresh})[0], 200)

    def test_password_can_be_stored_as_a_hash(self):
        value = dashboard.hash_password(PASSWORD)
        self.assertNotIn(PASSWORD, value)
        dashboard.Handler.password, dashboard.Handler.password_hash = "", value
        try:
            self.assertEqual(self.call("POST", "/login", {"username": USER, "password": PASSWORD}, {"X-Zembo": "1"})[0], 200)
            self.assertEqual(self.call("POST", "/login", {"username": USER, "password": "bad"}, {"X-Zembo": "1"})[0], 401)
        finally:
            dashboard.Handler.password, dashboard.Handler.password_hash = PASSWORD, ""

    def test_pages_forbid_inline_styles_and_contain_none(self):
        _, h, _ = self.call("GET", "/login")
        if not dashboard.MAIL_DRAFT:
            self.assertEqual(re.search(r"style-src ([^;]*)", h["content-security-policy"]).group(1), "'self'")
        for name in ("index.html", "login.html", "app.js", "login.js"):
            text = (dashboard.WEB / name).read_text()
            self.assertIsNone(re.search(r"""<[^>]*\sstyle=["']""", text), name)

    def test_security_headers_forbid_inline_scripts(self):
        _, h, _ = self.call("GET", "/login")
        csp = h["content-security-policy"]
        script_src = re.search(r"script-src ([^;]*)", csp).group(1)
        self.assertEqual(script_src, "'self'")
        self.assertIn("frame-ancestors 'self'", csp)
        self.assertEqual(h["x-content-type-options"], "nosniff")
        self.assertEqual(h["referrer-policy"], "no-referrer")

    def test_pages_contain_no_inline_script(self):
        for page in ("index.html", "login.html"):
            html = (_setup.ROOT / "dashboard" / "web" / page).read_text()
            for m in re.finditer(r"<script\b([^>]*)>", html):
                self.assertIn("src=", m.group(1), f"{page} has an inline <script>: the security policy would block it")
            self.assertNotRegex(html, r"\son(click|load|error|change|submit|input)\s*=")

    def test_connection_cap_answers_503_instead_of_piling_up(self):
        old = dashboard.MAX_CONN
        dashboard.MAX_CONN = 2
        srv = dashboard.Server(("127.0.0.1", 0), dashboard.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        idle = []
        try:
            for _ in range(2):                    # two connections that say nothing keep their slots
                s = socket.create_connection(("127.0.0.1", port))
                idle.append(s)
            time.sleep(0.3)
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/login")
            self.assertEqual(c.getresponse().status, 503)
            for s in idle:                        # when they leave, the slots come back
                s.close()
            time.sleep(0.5)
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/login")
            self.assertEqual(c.getresponse().status, 200)
        finally:
            for s in idle:
                s.close()
            srv.shutdown()
            srv.server_close()
            dashboard.MAX_CONN = old


if __name__ == "__main__":
    unittest.main()
