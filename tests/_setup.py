"""Shared set-up for the tests: import paths and a throwaway database folder.

The tests never touch the real monitor.db, .env, logs/ or a running dashboard: MONITOR_DB points into a
temporary folder before anything is imported. Run them from the project root:

    python3 -m unittest discover -s tests -v
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="zembo-tests-"))
atexit.register(shutil.rmtree, TMP, True)
os.environ["MONITOR_DB"] = str(TMP / "default.db")      # before monitor_db / dashboard are imported
for p in (ROOT / "dashboard", ROOT / "cron" / "shared"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def fresh_db(name):
    """A new, empty, fully set-up database file inside the temp folder."""
    import monitor_db
    path = TMP / name
    monitor_db.connect(path).close()
    return path
