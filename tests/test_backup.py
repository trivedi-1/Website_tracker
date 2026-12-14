import os
import sqlite3
import stat
import unittest
from datetime import datetime, timedelta

import _setup
import backup


def rows(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT COUNT(*) FROM e_notesheet").fetchone()[0]
    finally:
        con.close()


class NewDatabase(unittest.TestCase):
    def test_a_new_database_is_private(self):
        path = _setup.fresh_db("private.db")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.db = _setup.fresh_db(f"bk-{self._testMethodName}.db")
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO e_notesheet(checked_at,url,status,homepage_ok) VALUES ('2026-12-11 09:00:00','u','ONLINE',1)")
        con.commit()
        con.close()
        self.dir = _setup.TMP / f"bk-{self._testMethodName}"

    def test_copy_is_made_verified_and_private(self):
        made = backup.make_backup(self.db, self.dir, keep=7, now=datetime(2026, 12, 11, 4))
        self.assertEqual(made.name, "monitor-2026-12-11.db")
        self.assertEqual(rows(made), 1)
        self.assertEqual(stat.S_IMODE(os.stat(made).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.dir).st_mode), 0o700)
        self.assertEqual([p.name for p in self.dir.iterdir() if p.suffix == ".tmp"], [])

    def test_once_a_day(self):
        now = datetime(2026, 12, 11, 4)
        self.assertIsNotNone(backup.make_backup(self.db, self.dir, 7, now))
        self.assertIsNone(backup.make_backup(self.db, self.dir, 7, now + timedelta(hours=5)))

    def test_keeps_only_the_newest(self):
        for d in range(5):
            backup.make_backup(self.db, self.dir, keep=3, now=datetime(2026, 12, 1 + d, 4))
        self.assertEqual(sorted(p.name for p in self.dir.glob("monitor-*.db")),
                         ["monitor-2026-12-03.db", "monitor-2026-12-04.db", "monitor-2026-12-05.db"])

    def test_off_and_missing_database(self):
        self.assertIsNone(backup.make_backup(self.db, self.dir, keep=0))
        self.assertIsNone(backup.make_backup(_setup.TMP / "nope.db", self.dir, keep=7))
        self.assertFalse(self.dir.exists())

    def test_copy_keeps_data_added_after_a_previous_day(self):
        backup.make_backup(self.db, self.dir, 7, datetime(2026, 12, 10, 4))
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO e_notesheet(checked_at,url,status,homepage_ok) VALUES ('2026-12-11 09:00:00','u','OFFLINE',0)")
        con.commit()
        con.close()
        new = backup.make_backup(self.db, self.dir, 7, datetime(2026, 12, 11, 4))
        self.assertEqual(rows(new), 2)
        self.assertEqual(rows(self.dir / "monitor-2026-12-10.db"), 1)


if __name__ == "__main__":
    unittest.main()
