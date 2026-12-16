#!/usr/bin/env python3
"""Manual website tests for the dashboard (Python 3 standard library only).

A manual test runs the SAME monitor script that cron runs (e.g. vipatra_monitor.py), as
a separate subprocess, so the two-step check and its retries are exactly the production
logic. Nothing is re-implemented here.

How it stays independent of cron and of the dashboard:
  * The script is started with --no-email, so a manual test never sends an email.
  * ZEMBO_MANUAL_RUN=<id> tells monitor_db.save() to fill that run's row in the
    manual_runs table instead of adding a row to the site's cron history. The dashboard
    counts both in uptime, averages and the chart; outages are built from that history only.
  * Cron's own locking is not used, so a manual test can never make a scheduled run skip.
  * At most MAX_PARALLEL tests run at once, one per site; a hung script is killed after
    TIMEOUT seconds.
  * Runs left "running" by a dashboard restart are marked "interrupted" at start-up.

Run states: queued -> running -> passed | failed | error  (or interrupted).
Every state change is written to the database first, then announced to open browsers
through the Hub (Server-Sent Events), so the page and the database never disagree.
"""
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cron" / "shared"))  # monitor_db.py
import monitor_db
from sites import BY_TABLE, SITES

FMT = "%Y-%m-%d %H:%M:%S"
ACTIVE = ("queued", "running")
RUN_COLUMNS = ["id", "site", "status", "step", "requested_at", "started_at", "finished_at",
               "triggered_by", "exit_code", "result_status", "url", "homepage_ok",
               "http_code", "http_reason", "response_ms", "check2_type", "check2_ok",
               "check2_detail", "check2_ms", "error"]


def now():
    return datetime.now().strftime(FMT)


class Hub:
    """Tiny publish/subscribe bus: the server's SSE connections wait on it for events."""

    def __init__(self):
        self.cond = threading.Condition()
        self.events = deque(maxlen=500)
        self.seq = 0

    def publish(self, event):
        with self.cond:
            self.seq += 1
            self.events.append((self.seq, event))
            self.cond.notify_all()

    def wait(self, after, timeout=15.0):
        """Events newer than `after` (waits up to `timeout` s). Returns (events, last_seq)."""
        with self.cond:
            self.cond.wait_for(lambda: self.seq > after, timeout)
            return [(s, e) for s, e in self.events if s > after], self.seq


class Runner:
    def __init__(self, db_path, base_dir, hub, max_parallel=2, timeout=120, retention_days=90):
        self.db_path, self.base = Path(db_path), Path(base_dir)
        self.hub, self.timeout, self.retention_days = hub, timeout, retention_days
        self.slots = threading.Semaphore(max_parallel)
        self.lock = threading.Lock()
        monitor_db.connect(self.db_path).close()  # make sure manual_runs (and WAL) exist
        with self._db() as con:
            con.execute("UPDATE manual_runs SET status='interrupted', step='done', finished_at=?, "
                        "error='The dashboard restarted while this test was running.' "
                        "WHERE status IN ('queued','running')", (now(),))
            self._purge(con)

    # ---- database helpers (a short-lived connection per call: safe across threads)
    @contextmanager
    def _db(self):
        """Open, commit (or roll back) and always close: `with self._db() as con:`."""
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=30000")
        try:
            with con:
                yield con
        finally:
            con.close()

    def _purge(self, con):
        cutoff = (datetime.now() - timedelta(days=self.retention_days)).strftime(FMT)
        con.execute("DELETE FROM manual_runs WHERE requested_at < ?", (cutoff,))

    def _row(self, con, run_id):
        r = con.execute("SELECT * FROM manual_runs WHERE id=?", (run_id,)).fetchone()
        return self._shape(r) if r else None

    @staticmethod
    def _shape(r):
        d = {c: r[c] for c in RUN_COLUMNS}
        s = BY_TABLE.get(d["site"])
        d["site_name"] = s["name"] if s else d["site"]
        return d

    def _update(self, run_id, **fields):
        """Write the change, then announce it (database first, event second)."""
        with self._db() as con:
            con.execute("UPDATE manual_runs SET " + ", ".join(f"{k}=?" for k in fields) +
                        " WHERE id=?", [*fields.values(), run_id])
            run = self._row(con, run_id)
        self.hub.publish({"type": "run", "run": run})
        return run

    # ---- public API
    def get(self, run_id):
        with self._db() as con:
            run = self._row(con, run_id)
        return run

    def list(self, site=None, limit=15):
        try:
            limit = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            limit = 15
        with self._db() as con:
            if site:
                rows = con.execute("SELECT * FROM manual_runs WHERE site=? ORDER BY id DESC LIMIT ?",
                                   (site, limit)).fetchall()
            else:
                rows = con.execute("SELECT * FROM manual_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            out = [self._shape(r) for r in rows]
        return out

    def active(self):
        with self._db() as con:
            rows = con.execute("SELECT * FROM manual_runs WHERE status IN ('queued','running') "
                               "ORDER BY id").fetchall()
            out = [self._shape(r) for r in rows]
        return out

    def start(self, site, user=""):
        """Start a test for one site. Returns (run, started). If that site already has a
        test queued/running, that run is returned with started=False (no duplicate)."""
        info = BY_TABLE.get(site)
        if not info:
            raise ValueError("Unknown website")
        if site in monitor_db.paused_sites(self.db_path):
            raise ValueError("Testing is switched off for this website. Switch it on first.")
        script = self.base / "cron" / "monitors" / info["script"]
        if not script.is_file():
            raise ValueError(f"Monitor script missing: {info['script']}")
        with self.lock:
            with self._db() as con:
                busy = con.execute("SELECT * FROM manual_runs WHERE site=? AND status IN ('queued','running') "
                                   "ORDER BY id DESC LIMIT 1", (site,)).fetchone()
                if busy:
                    run = self._shape(busy)
                    return run, False
                cur = con.execute("INSERT INTO manual_runs (site, status, step, requested_at, triggered_by) "
                                  "VALUES (?, 'queued', 'queued', ?, ?)", (site, now(), user[:60]))
                run = self._row(con, cur.lastrowid)
                self._purge(con)
        self.hub.publish({"type": "run", "run": run})
        threading.Thread(target=self._execute, args=(run["id"], site, script, info.get("args", [])),
                         name=f"manual-{run['id']}", daemon=True).start()
        return run, True

    def start_all(self, user=""):
        off = monitor_db.paused_sites(self.db_path)
        on = [s["table"] for s in SITES if s["table"] not in off]
        if not on:
            raise ValueError("Testing is switched off for every website.")
        return [self.start(t, user) for t in on]

    # ---- one run, in its own thread
    def _execute(self, run_id, site, script, args=()):
        with self.slots:  # at most MAX_PARALLEL tests at the same time; the rest stay "queued"
            if monitor_db.testing_off(site, self.db_path):   # switched off while it waited
                self._update(run_id, status="interrupted", step="done", finished_at=now(),
                             error="Testing was switched off before this test started.")
                return
            self._update(run_id, status="running", step="starting", started_at=now())
            tail, killed, proc, timer = deque(maxlen=8), threading.Event(), None, None
            try:
                env = monitor_db.child_env(PYTHONUNBUFFERED="1", MONITOR_DB=str(self.db_path),
                                           **{monitor_db.MANUAL_ENV: str(run_id)})
                proc = subprocess.Popen([sys.executable, str(script), *args, "--no-email"], cwd=self.base,
                                        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, errors="replace", bufsize=1, start_new_session=True)

                def kill():
                    killed.set()
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                timer = threading.Timer(self.timeout, kill)
                timer.start()
                step = "starting"
                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    tail.append(line)
                    new = "test2" if "Test 2/2" in line else "test1" if "Test 1/2" in line else None
                    if new and new != step:
                        step = new
                        self._update(run_id, step=step)
                code = proc.wait()
            except Exception as e:  # could not even start the script, or lost track of it
                if proc is not None and proc.poll() is None:   # do not leave it running unwatched
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                self._finish(run_id, None, f"Could not start the test: {e}", list(tail))
                return
            finally:
                if timer is not None:    # never fire later on a process that has already ended
                    timer.cancel()
            self._finish(run_id, code, "Timed out after %d s and was stopped." % self.timeout
                         if killed.is_set() else None, list(tail))

    def _finish(self, run_id, code, problem, tail):
        run = self.get(run_id)
        if problem:
            status, error = "error", problem
        elif run and run["result_status"]:  # the script saved its verdict
            status, error = ("passed" if run["result_status"] == "ONLINE" else "failed"), run["error"]
        else:  # the script ended without saving a result
            status = "error"
            error = "The test ended without a result" + (f" (exit code {code})" if code is not None else "") \
                + (": " + " | ".join(tail[-3:]) if tail else ".")
        self._update(run_id, status=status, step="done", finished_at=now(), exit_code=code,
                     **({"error": error[:500]} if error else {}))


def watch_new_checks(hub, db_path, interval=5.0):
    """Announce {"type": "checks"} whenever cron stores a new result, so open pages refresh
    themselves. Read-only; a failed read is simply tried again on the next round."""
    last = None

    def loop():
        nonlocal last
        while True:
            try:
                con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
                try:
                    sql = " UNION ALL ".join(f"SELECT IFNULL(MAX(id),0) FROM {t}"
                                             for t in monitor_db.all_tables(db_path))
                    sig = tuple(r[0] for r in con.execute(sql))
                finally:
                    con.close()
                if last is not None and sig != last:
                    hub.publish({"type": "checks"})
                last = sig
            except sqlite3.Error:
                pass
            time.sleep(interval)
    threading.Thread(target=loop, name="watch-checks", daemon=True).start()
