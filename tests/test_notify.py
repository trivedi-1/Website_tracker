import unittest

import _setup
import notify


class NotifyTests(unittest.TestCase):
    def setUp(self):
        self.db = _setup.fresh_db(f"nt-{self._testMethodName}.db")

    def test_seed_imports_real_addresses_once_and_skips_placeholders(self):
        n = notify.seed(self.db, "ops@company.org, person1@example.com; Boss@Company.org")
        self.assertEqual(n, 2)
        self.assertEqual(notify.seed(self.db, "other@company.org"), 0)           # only the first start imports
        self.assertEqual(sorted(notify.recipients_for(self.db, "vipatra")), ["boss@company.org", "ops@company.org"])

    def test_add_validates_and_rejects_duplicates(self):
        notify.add(self.db, "A@Company.org", "Team")
        with self.assertRaises(ValueError):
            notify.add(self.db, "a@company.org")
        for bad in ("nope", "a@b", "x@y.z", "a b@c.org", "a@c.org\r\nBcc: evil@x.org", 5, None):
            with self.assertRaises(ValueError):
                notify.add(self.db, bad)
        with self.assertRaises(ValueError):
            notify.add(self.db, "ok@company.org", "n" * 81)

    def test_who_gets_which_website(self):
        notify.add(self.db, "a@company.org")
        notify.add(self.db, "b@company.org")
        rid = notify.overview(self.db)["recipients"][0]["id"]
        notify.set_map(self.db, rid, "mirror", False)
        self.assertEqual(notify.recipients_for(self.db, "mirror"), ["b@company.org"])
        self.assertEqual(sorted(notify.recipients_for(self.db, "vipatra")), ["a@company.org", "b@company.org"])
        notify.set_map(self.db, rid, "*", False)                                  # all websites at once
        self.assertEqual(notify.recipients_for(self.db, "vipatra"), ["b@company.org"])
        notify.update(self.db, rid, enabled=False)
        notify.set_map(self.db, rid, "*", True)
        self.assertEqual(notify.recipients_for(self.db, "vipatra"), ["b@company.org"])   # switched off wins
        with self.assertRaises(ValueError):
            notify.set_map(self.db, rid, "not-a-site", True)
        with self.assertRaises(ValueError):
            notify.set_map(self.db, rid, "mirror", "no")                          # only a real true/false
        notify.delete(self.db, rid)
        self.assertEqual([r["email"] for r in notify.overview(self.db)["recipients"]], ["b@company.org"])


if __name__ == "__main__":
    unittest.main()
