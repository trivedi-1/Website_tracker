"""Daily backup of monitor.db (Python 3 standard library only).

monitor.db is the only copy of the check history, the test history and the email recipients. Once a day
(after BACKUP_HOUR, default 03:00 server time) this makes one copy in the backups/ folder next to the
database, keeps the newest BACKUP_KEEP copies (default 7) and deletes the older ones.

  * The copy is made with SQLite's own backup call, so it is consistent even while checks are being
    written, and it is verified (PRAGMA quick_check) before it replaces anything.
  * The folder is private to the service account (mode 700, files 600): the copies contain the
    recipients' email addresses.
  * BACKUP_KEEP=0 switches it off. BACKUP_DIR and BACKUP_HOUR can be set in .env.
  * To restore: stop the service, copy the wanted backups/monitor-YYYY-MM-DD.db over monitor.db, delete
    monitor.db-wal and monitor.db-shm if they exist, start the service.
"""
import os
import sqlite3
import sys
import threading
from datetime import datetime
from pathlib import Path

PREFIX = "monitor-"
CHECK_EVERY = 1800          # seconds between looks at the clock


def _log(msg):
    sys.stderr.write(f"[backup] {msg}\n")


def make_backup(db_path, folder, keep=7, now=None):
    """Write today's copy if it is not there yet and prune old ones. Returns the new file, or None when
    nothing was written (switched off, no database yet, or today's copy already exists)."""
    db_path, folder = Path(db_path), Path(folder)
    if keep <= 0 or not db_path.is_file():
        return None
    now = now or datetime.now()
    folder.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass
    dest = folder / f"{PREFIX}{now:%Y-%m-%d}.db"
    made = None
    if not dest.exists():
        tmp = folder / (dest.name + ".tmp")
        if tmp.exists():
            tmp.unlink()
        src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
        try:
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)
                verdict = dst.execute("PRAGMA quick_check").fetchone()[0]
            finally:
                dst.close()
        finally:
            src.close()
        if verdict != "ok":
            tmp.unlink()
            raise sqlite3.DatabaseError(f"the copy failed its integrity check: {verdict}")
        os.chmod(tmp, 0o600)
        os.replace(tmp, dest)
        made = dest
    for old in sorted(folder.glob(f"{PREFIX}*.db"))[:-keep]:
        old.unlink()
    return made


def start(db_path, folder, keep=7, hour=3, clock=datetime.now):
    """Run make_backup() once a day in a background thread. Returns the thread (None when off)."""
    if keep <= 0:
        _log("daily backup is switched off (BACKUP_KEEP=0)")
        return None
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            now = clock()
            if now.hour >= hour:
                try:
                    made = make_backup(db_path, folder, keep, now)
                    if made:
                        _log(f"saved {made.name} ({made.stat().st_size // 1024} KB), keeping the last {keep}")
                except Exception as e:   # a failed backup must never disturb the monitoring
                    _log(f"backup failed: {type(e).__name__}: {e}")
            stop.wait(CHECK_EVERY)

    t = threading.Thread(target=loop, name="backup", daemon=True)
    t.stop = stop.set
    t.start()
    return t
