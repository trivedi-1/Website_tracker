"""Automatic website tests that run inside the dashboard service (Python 3 standard library only).

Two independent engines share one executor:

  Scheduled test  fixed daily rounds (default 09:00, 15:00, 21:00 IST, editable)
  Random test     N rounds at random times inside every Y-hour window

One round = the 9 monitor scripts, started as subprocesses exactly like a manual test, but
WITH email and WITHOUT ZEMBO_MANUAL_RUN. So every result is stored in the website's own table
(like a cron row: it counts in uptime and shows up live), and each script emails the
recipients chosen for that website on the Email recipients page (notify.py). The scripts are
not modified: they read MAIL_TO from the environment, which is how the recipients are passed.

Reliability rules
  * Every round is claimed with INSERT OR IGNORE on UNIQUE(kind, slot, planned_for), so a slot
    can never run twice, not across threads and not across restarts.
  * A round that is due is run if it is at most AUTO_GRACE_MIN late; otherwise it is recorded
    as "missed" (the dashboard was not running). Fires from before the settings were saved
    are ignored, so changing a time never invents "missed" rounds.
  * One round per engine at a time (a second one is recorded as "skipped") and one script per
    website at a time across both engines (the other is "skipped"). Manual tests are untouched
    and take no locks.
  * Rounds still "running" when the dashboard stops are marked "interrupted" at start-up and
    are never re-run.
  * Every state change is written to the database first, then announced on the Hub, so open
    pages update by themselves.
"""
import json
import os
import random
import signal
import sqlite3
import subprocess
import sys
import threading
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cron" / "shared"))  # monitor_db.py
import monitor_db
import notify
from sites import BY_TABLE, SITES

FMT = "%Y-%m-%d %H:%M:%S"
IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving: a fixed offset is exact
TICK_SECONDS = 10
MIN_GAP_SECONDS = 60          # random tests are at least this far apart
SLOT_DEFAULTS = [("morning", "Morning Test", "09:00"),
                 ("afternoon", "Afternoon Test", "15:00"),
                 ("night", "Night Test", "21:00")]
RANDOM_DEFAULT = {"enabled": False, "count": 3, "interval_hours": 6}
ROUND_DONE = ("completed", "skipped", "missed", "interrupted")


def _log(msg):
    sys.stderr.write(f"[autotests] {msg}\n")


def fmt(dt):
    return dt.strftime(FMT)


def parse(s):
    return datetime.strptime(s, FMT)


def ist_text(dt):
    """A server-local naive time shown in IST, e.g. 'Thu 10 Dec, 21:00 IST'."""
    return dt.astimezone(IST).strftime("%a %d %b, %H:%M") + " IST"


def seconds_until(dt, now):
    return max(0, int((dt - now).total_seconds()))


def ist_date(dt):
    return dt.astimezone(IST).date()


def slot_fire(day, hhmm):
    """Server-local naive time of 'HH:MM IST' on the given IST calendar day."""
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=IST).astimezone().replace(tzinfo=None)


def draw_times(start, end, count, rng, gap=MIN_GAP_SECONDS):
    """`count` sorted random instants in [start, end), every two at least `gap` seconds apart.
    (Draw in a window shortened by the gaps, then spread them back: uniform and gap-safe.)"""
    span = int((end - start).total_seconds())
    count = max(0, min(count, span // gap))
    room = span - (count - 1) * gap if count else 0
    if count == 0 or room <= 0:
        return []
    base = sorted(rng.randrange(room) for _ in range(count))
    return [start + timedelta(seconds=b + i * gap) for i, b in enumerate(base)]


# ---------------------------------------------------------------- settings validation
def valid_hhmm(v):
    try:
        h, m = str(v).split(":")
        if len(h) != 2 or len(m) != 2 or not (0 <= int(h) <= 23 and 0 <= int(m) <= 59):
            raise ValueError
    except ValueError:
        raise ValueError(f"'{v}' is not a time: use HH:MM (24 hour), e.g. 15:00") from None
    return f"{int(h):02d}:{int(m):02d}"


def clean_scheduled(body, current):
    if not isinstance(body, dict):
        raise ValueError("Invalid settings")
    cur = {s["id"]: s for s in current["slots"]}
    slots = []
    if "slots" in body and not isinstance(body["slots"], list):
        raise ValueError("Invalid settings: slots must be a list")
    given = {s.get("id"): s for s in body.get("slots") or [] if isinstance(s, dict)}
    for sid, label, _ in SLOT_DEFAULTS:
        g = given.get(sid, {})
        slots.append({"id": sid, "label": label,
                      "time": valid_hhmm(g["time"]) if "time" in g else cur[sid]["time"],
                      "enabled": notify.as_bool(g["enabled"]) if "enabled" in g else cur[sid]["enabled"]})
    times = [s["time"] for s in slots if s["enabled"]]
    if len(times) != len(set(times)):
        raise ValueError("Two enabled tests have the same time. Give each its own time.")
    return {"enabled": notify.as_bool(body.get("enabled", current["enabled"])), "slots": slots}


def clean_random(body, current):
    if not isinstance(body, dict):
        raise ValueError("Invalid settings")
    out = {"enabled": notify.as_bool(body.get("enabled", current["enabled"]))}
    for key, lo, hi, label in (("count", 1, 50, "Number of tests"), ("interval_hours", 1, 168, "Interval")):
        v = body.get(key, current[key])
        try:
            if isinstance(v, bool) or int(v) != float(v):
                raise ValueError
            v = int(v)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{label} must be a whole number between {lo} and {hi}") from None
        if not lo <= v <= hi:
            raise ValueError(f"{label} must be between {lo} and {hi}")
        out[key] = v
    return out


# ---------------------------------------------------------------- the scheduler
class Scheduler:
    def __init__(self, db_path, base_dir, hub, env=None, clock=None, rng=None):
        env = env or {}
        self.db_path, self.base, self.hub, self.env = Path(db_path), Path(base_dir), hub, env
        self.grace = timedelta(minutes=max(1, int(env.get("AUTO_GRACE_MIN") or 30)))
        self.timeout = int(env.get("AUTO_TIMEOUT") or 150)
        self.slots = threading.Semaphore(max(1, int(env.get("AUTO_PARALLEL") or 3)))
        self.keep_days = int(env.get("AUTO_KEEP_DAYS") or 180)
        self.clock = clock or datetime.now
        self.rng = rng or random.Random()
        self.lock = threading.Lock()
        # Saving settings and a tick must not interleave: a tick that read the new times but the old
        # "since" would invent a round, and two plans for one window would double the tests.
        self.cfg_lock = threading.RLock()
        self.inflight = set()      # websites with a script running right now
        self.active = {}           # kind -> round id currently running
        self.last_tick = None
        self._other = None            # (when, result) of the last other_checks() look
        self.started = False
        self.thread = None
        self._stop = threading.Event()
        monitor_db.connect(self.db_path).close()
        self._recover()
        notify.seed(self.db_path, env.get("MAIL_TO", ""))
        self._init_settings()

    # ---- database helpers
    @contextmanager
    def _db(self):
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=30000")
        try:
            with con:
                yield con
        finally:
            con.close()

    def _get(self, key, default=None):
        with self._db() as con:
            r = con.execute("SELECT value FROM auto_settings WHERE key=?", (key,)).fetchone()
        return json.loads(r["value"]) if r else default

    def _set(self, key, value):
        with self._db() as con:
            con.execute("INSERT OR REPLACE INTO auto_settings(key,value) VALUES (?,?)", (key, json.dumps(value)))

    def _init_settings(self):
        if self._get("scheduled") is None:
            self._set("scheduled", {"enabled": True, "slots": [
                {"id": i, "label": l, "time": t, "enabled": True} for i, l, t in SLOT_DEFAULTS]})
            self._set("scheduled_since", fmt(self.clock()))
        if self._get("random") is None:
            self._set("random", dict(RANDOM_DEFAULT))

    def _recover(self):
        """A restart: anything still queued/running was cut off. Mark it, never re-run it."""
        now = fmt(self.clock())
        with self._db() as con:
            con.execute("UPDATE auto_runs SET status='interrupted', step='done', finished_at=?, "
                        "error='The dashboard restarted while this test was running.' "
                        "WHERE status IN ('queued','running')", (now,))
            con.execute(
                "UPDATE auto_rounds SET status='interrupted', finished_at=?, "
                "note='The dashboard restarted during this round.', "
                "passed=(SELECT COUNT(*) FROM auto_runs r WHERE r.round_id=auto_rounds.id AND r.status='passed'), "
                "failed=(SELECT COUNT(*) FROM auto_runs r WHERE r.round_id=auto_rounds.id "
                "AND r.status IN ('failed','error')) WHERE status='running'", (now,))
        self._purge()

    def _purge(self):
        """Delete history older than AUTO_KEEP_DAYS: at start-up and then once a day."""
        self._purged = self.clock().date()
        cutoff = fmt(self.clock() - timedelta(days=self.keep_days))
        with self._db() as con:
            con.execute("DELETE FROM auto_runs WHERE round_id IN "
                        "(SELECT id FROM auto_rounds WHERE planned_for < ?)", (cutoff,))
            con.execute("DELETE FROM auto_rounds WHERE planned_for < ?", (cutoff,))
            con.execute("DELETE FROM random_plan WHERE planned_for < ? AND state != 'pending'", (cutoff,))

    def _publish(self, kind, rid=None):
        self.hub.publish({"type": "auto", "kind": kind, "round": rid})

    # ---- thread
    def start(self):
        if self.thread:
            return
        self.started = True
        self.thread = threading.Thread(target=self._loop, name="autotests", daemon=True)
        self.thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while True:
            self.tick()
            if self._stop.wait(TICK_SECONDS):
                return

    def tick(self, now=None):
        now = now or self.clock()
        self.last_tick = now
        if self.clock().date() != self._purged:
            try:
                self._purge()
            except sqlite3.Error as e:
                _log(f"old history could not be deleted: {e}")
        for name, fn in (("scheduled", self._scheduled_tick), ("random", self._random_tick)):
            try:
                fn(now)
            except Exception as e:  # one engine failing must never stop the other
                _log(f"{name} tick failed: {type(e).__name__}: {e}")

    def other_checks(self, now=None, hours=24):
        """How many checks saved in the last `hours` did NOT come from this scheduler (cron, or a script run by
        hand), as {"count", "sites"}. If cron also runs the 9 scripts, every website is tested twice and the emails
        double, so the Scheduled/Random pages warn about it. Manual tests live in another table and never count."""
        now = now or self.clock()
        if self._other and (now - self._other[0]).total_seconds() < 60:   # at most one look a minute
            return self._other[1]
        since, count, sites = fmt(now - timedelta(hours=hours)), 0, 0
        try:
            with self._db() as con:
                for t in monitor_db.all_tables(self.db_path):   # names made by this program, never request text
                    n = con.execute(f"SELECT COUNT(*) FROM {t} WHERE checked_at >= ? AND id NOT IN "
                                    "(SELECT site_row_id FROM auto_runs WHERE site=? AND site_row_id IS NOT NULL) "
                                    "AND IFNULL(email_status, '') != ?",   # not the test made while adding it
                                    (since, t, monitor_db.ADDED_STATUS)).fetchone()[0]
                    count += n
                    sites += 1 if n else 0
        except sqlite3.Error as e:
            _log(f"cannot count other checks: {e}")
        self._other = (now, {"count": count, "sites": sites})
        return self._other[1]

    def alive(self, now=None):
        """The scheduler thread is there and has looked at the clock within the last minute."""
        now = now or self.clock()
        return bool(self.thread and self.thread.is_alive() and self.last_tick is not None
                    and (now - self.last_tick).total_seconds() < TICK_SECONDS * 6)

    def any_enabled(self):
        """Will any automatic test run by itself?"""
        sch, rnd = self._get("scheduled"), self._get("random")
        return self.started and bool((sch["enabled"] and any(s["enabled"] for s in sch["slots"])) or rnd["enabled"])

    def status(self, now=None):
        now = now or self.clock()
        return {"enabled": self.started, "running": self.alive(now), "other_checks": self.other_checks(now),
                "last_tick": fmt(self.last_tick) if self.last_tick else None,
                "last_tick_s": int((now - self.last_tick).total_seconds()) if self.last_tick else None,
                "grace_min": int(self.grace.total_seconds() // 60),
                "note": None if self.started else "The scheduler is switched off (AUTO_ENABLED=false in .env)."}

    # ---- rounds
    def _claim(self, kind, slot, planned, status, note=None, total=len(SITES)):
        """Insert the round, or None when this (kind, slot, planned_for) already exists."""
        now = fmt(self.clock())
        done = status != "running"
        with self._db() as con:
            # look first: an ignored INSERT would still use up an AUTOINCREMENT id on every tick
            if con.execute("SELECT 1 FROM auto_rounds WHERE kind=? AND slot=? AND planned_for=?",
                           (kind, slot, planned)).fetchone():
                return None
            cur = con.execute(
                "INSERT OR IGNORE INTO auto_rounds(kind,slot,planned_for,status,started_at,finished_at,total,passed,failed,note) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (kind, slot, planned, status, None if status in ("skipped", "missed") else now,
                 now if done else None, 0 if done else total, 0 if done else None,
                 0 if done else None, note))
            return cur.lastrowid if cur.rowcount == 1 else None

    def _start_round(self, kind, slot, planned):
        """Claim and run one round. Returns the round id, or None if it already exists."""
        with self.lock:
            busy = kind in self.active
        if busy:
            rid = self._claim(kind, slot, planned, "skipped",
                              "The previous round was still running, so this one was skipped.")
            if rid:
                self._publish(kind, rid)
            return rid
        off = monitor_db.paused_sites(self.db_path)
        sites = [s for s in SITES if s["table"] not in off]
        if not sites:
            rid = self._claim(kind, slot, planned, "skipped", "Testing is switched off for every website.")
            if rid:
                self._publish(kind, rid)
            return rid
        rid = self._claim(kind, slot, planned, "running", total=len(sites))
        if rid is None:
            return None
        with self.lock:
            self.active[kind] = rid
        try:
            with self._db() as con:
                run_ids = [(con.execute("INSERT INTO auto_runs(round_id,site,status,step) VALUES (?,?,'queued','queued')",
                                        (rid, s["table"])).lastrowid, s["table"]) for s in sites]
            threading.Thread(target=self._round, args=(kind, rid, run_ids), name=f"round-{rid}", daemon=True).start()
        except Exception as e:   # never leave this engine blocked behind a round that never started
            with self.lock:
                self.active.pop(kind, None)
            _log(f"round {rid} could not start: {type(e).__name__}: {e}")
            try:
                with self._db() as con:
                    con.execute("UPDATE auto_rounds SET status='interrupted', finished_at=?, note=? WHERE id=? AND status='running'",
                                (fmt(self.clock()), f"The round could not start: {type(e).__name__}: {e}"[:300], rid))
            except Exception:
                pass
            self._publish(kind, rid)
            return rid
        self._publish(kind, rid)
        return rid

    def _round(self, kind, rid, run_ids):
        try:
            threads = [threading.Thread(target=self._run_site, args=(kind, rid, run_id, site), daemon=True)
                       for run_id, site in run_ids]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            try:
                with self._db() as con:
                    counts = {r["status"]: r["n"] for r in con.execute(
                        "SELECT status, COUNT(*) n FROM auto_runs WHERE round_id=? GROUP BY status", (rid,))}
                    con.execute("UPDATE auto_rounds SET status='completed', finished_at=?, total=?, passed=?, failed=? "
                                "WHERE id=? AND status='running'",
                                (fmt(self.clock()), sum(counts.values()), counts.get("passed", 0),
                                 counts.get("failed", 0) + counts.get("error", 0), rid))
            except Exception as e:
                _log(f"round {rid} could not be finalised: {type(e).__name__}: {e}")
            finally:
                with self.lock:
                    self.active.pop(kind, None)
                self._publish(kind, rid)

    def _update_run(self, kind, rid, run_id, **fields):
        with self._db() as con:
            con.execute("UPDATE auto_runs SET " + ", ".join(f"{k}=?" for k in fields) + " WHERE id=?",
                        [*fields.values(), run_id])
        self._publish(kind, rid)

    def _run_site(self, kind, rid, run_id, site):
        with self.slots:  # at most AUTO_PARALLEL scripts at the same time
            if monitor_db.testing_off(site, self.db_path):   # switched off while the round was running
                self._update_run(kind, rid, run_id, status="skipped", step="done", finished_at=fmt(self.clock()),
                                 error="Testing is switched off for this website.")
                return
            with self.lock:
                if site in self.inflight:
                    taken = True
                else:
                    taken = False
                    self.inflight.add(site)
            if taken:
                self._update_run(kind, rid, run_id, status="skipped", step="done", finished_at=fmt(self.clock()),
                                 error="Another automatic test of this website was already running.")
                return
            try:
                self._update_run(kind, rid, run_id, status="running", step="starting", started_at=fmt(self.clock()))
                code, problem, tail = self._exec_site(kind, rid, run_id, site)
                self._finish_run(kind, rid, run_id, code, problem, tail)
            except Exception as e:
                self._update_run(kind, rid, run_id, status="error", step="done", finished_at=fmt(self.clock()),
                                 error=f"{type(e).__name__}: {e}"[:500])
            finally:
                with self.lock:
                    self.inflight.discard(site)

    def _exec_site(self, kind, rid, run_id, site):
        """Run one monitor script. Returns (exit code, problem text or None, last output lines)."""
        info = BY_TABLE.get(site)
        if not info:
            return None, "This website was removed from the dashboard.", []
        script = self.base / "cron" / "monitors" / info["script"]
        if not script.is_file():
            return None, f"Monitor script missing: {info['script']}", []
        to = notify.recipients_for(self.db_path, site)
        env = monitor_db.child_env(PYTHONUNBUFFERED="1", MONITOR_DB=str(self.db_path),
                                   **{monitor_db.AUTO_ENV: str(run_id)})
        env.pop(monitor_db.MANUAL_ENV, None)        # never behave like a manual test
        if to:
            env["MAIL_TO"] = ",".join(to)
        cmd = [sys.executable, str(script), *info.get("args", []), "--email" if to else "--no-email"]
        tail, killed = deque(maxlen=8), threading.Event()
        try:
            proc = subprocess.Popen(cmd, cwd=self.base, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, errors="replace", bufsize=1, start_new_session=True)
        except Exception as e:
            return None, f"Could not start the test: {e}", []

        def kill():
            killed.set()
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        timer = threading.Timer(self.timeout, kill)
        timer.start()
        step = "starting"
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                tail.append(line)
                new = "test2" if "Test 2/2" in line else "test1" if "Test 1/2" in line else None
                if new and new != step:
                    step = new
                    self._update_run(kind, rid, run_id, step=step)
            code = proc.wait()
        finally:
            timer.cancel()
        return code, (f"Timed out after {self.timeout} s and was stopped." if killed.is_set() else None), list(tail)

    def _finish_run(self, kind, rid, run_id, code, problem, tail):
        with self._db() as con:
            r = con.execute("SELECT result_status, error FROM auto_runs WHERE id=?", (run_id,)).fetchone()
        if problem:
            status, error = "error", problem
        elif r and r["result_status"]:
            status, error = ("passed" if r["result_status"] == "ONLINE" else "failed"), r["error"]
        else:
            status = "error"
            error = "The test ended without a result" + (f" (exit code {code})" if code is not None else "") \
                + (": " + " | ".join(tail[-3:]) if tail else ".")
        self._update_run(kind, rid, run_id, status=status, step="done", finished_at=fmt(self.clock()),
                         exit_code=code, **({"error": error[:500]} if error else {}))

    # ---- scheduled engine
    def _scheduled_tick(self, now):
        with self.cfg_lock:
            self._scheduled_tick_locked(now)

    def _scheduled_tick_locked(self, now):
        cfg = self._get("scheduled")
        if not cfg or not cfg["enabled"]:
            return
        since = parse(self._get("scheduled_since") or fmt(now))
        today = ist_date(now)
        for day in (today - timedelta(days=1), today):
            for s in cfg["slots"]:
                if not s["enabled"]:
                    continue
                fire = slot_fire(day, s["time"])
                if fire > now or fire < since:
                    continue
                planned = fmt(fire)
                if now - fire <= self.grace:
                    self._start_round("scheduled", s["id"], planned)
                else:
                    self._claim("scheduled", s["id"], planned, "missed",
                                "The dashboard was not running at this time.")

    def next_scheduled(self, now, cfg):
        best = None
        today = ist_date(now)
        for day in (today, today + timedelta(days=1)):
            for s in cfg["slots"]:
                if s["enabled"]:
                    fire = slot_fire(day, s["time"])
                    if fire > now and (best is None or fire < best[0]):
                        best = (fire, s)
        return best

    def save_scheduled(self, body):
        with self.cfg_lock:
            cfg = clean_scheduled(body, self._get("scheduled"))
            now = self.clock()
            self._set("scheduled", cfg)
            self._set("scheduled_since", fmt(now))   # changed times only count from now on
        self._publish("scheduled")
        return cfg

    # ---- random engine
    def _plan_window(self, cfg, start, now):
        """Draw this window's random times and store them."""
        end = start + timedelta(hours=cfg["interval_hours"])
        lo = max(start, now + timedelta(seconds=15))
        times = draw_times(lo, end, cfg["count"], self.rng)
        with self._db() as con:
            con.executemany("INSERT INTO random_plan(window_start,window_end,planned_for,state) VALUES (?,?,?,'pending')",
                            [(fmt(start), fmt(end), fmt(t)) for t in times])
            if not times:  # nothing fits (window almost over): keep a marker so the next window is planned on time
                con.execute("INSERT INTO random_plan(window_start,window_end,planned_for,state) VALUES (?,?,?,'empty')",
                            (fmt(start), fmt(end), fmt(end)))
        return times

    def _random_tick(self, now):
        with self.cfg_lock:
            self._random_tick_locked(now)

    def _random_tick_locked(self, now):
        cfg = self._get("random")
        if not cfg or not cfg["enabled"]:
            return
        with self._db() as con:
            due = [dict(r) for r in con.execute(
                "SELECT * FROM random_plan WHERE state='pending' AND planned_for <= ? ORDER BY planned_for, id",
                (fmt(now),))]
        for p in due:
            planned = parse(p["planned_for"])
            slot = f"r{p['id']}"
            if now - planned <= self.grace:
                rid = self._start_round("random", slot, p["planned_for"])
            else:
                rid = self._claim("random", slot, p["planned_for"], "missed",
                                  "The dashboard was not running at this time.")
            with self._db() as con:
                con.execute("UPDATE random_plan SET state='done', round_id=? WHERE id=?", (rid, p["id"]))
            if rid:
                self._publish("random", rid)
        # start the next window once the latest one is over
        with self._db() as con:
            # the latest window (not the largest end ever stored: after the interval is shortened the
            # old window's end is later than the new one, which would stall the next window)
            row = con.execute("SELECT window_end e FROM random_plan ORDER BY id DESC LIMIT 1").fetchone()
            pending = con.execute("SELECT COUNT(*) n FROM random_plan WHERE state='pending'").fetchone()["n"]
        last = row["e"] if row else None
        if pending:
            return
        if last is None:
            start = now
        else:
            end = parse(last)
            if now < end:
                return
            interval = timedelta(hours=cfg["interval_hours"])
            start = end if now < end + interval else now   # contiguous windows; a long gap starts fresh
        self._plan_window(cfg, start, now)
        self._publish("random")

    def save_random(self, body):
        with self.cfg_lock:
            cfg = clean_random(body, self._get("random"))
            now = self.clock()
            self._set("random", cfg)
            with self._db() as con:   # not-yet-run times belong to the old settings
                con.execute("DELETE FROM random_plan WHERE state IN ('pending','empty')")
            if cfg["enabled"]:
                self._plan_window(cfg, now, now)
        self._publish("random")
        return cfg

    # ---- what the pages show
    def _round_row(self, r):
        d = dict(r)
        d["planned_ist"] = ist_text(parse(d["planned_for"]))
        d["started_ist"] = ist_text(parse(d["started_at"])) if d.get("started_at") else None
        d["finished_ist"] = ist_text(parse(d["finished_at"])) if d.get("finished_at") else None
        if d["kind"] == "scheduled":
            d["label"] = next((l for i, l, _ in SLOT_DEFAULTS if i == d["slot"]), d["slot"])
        else:
            d["label"] = "Random test"
        return d

    def history(self, kind, limit=20):
        with self._db() as con:
            rows = con.execute(
                "SELECT r.*, (SELECT COUNT(*) FROM auto_runs a WHERE a.round_id=r.id AND a.email_status='sent') emails_sent, "
                "(SELECT COUNT(*) FROM auto_runs a WHERE a.round_id=r.id AND a.email_status LIKE 'failed%') emails_failed "
                "FROM auto_rounds r WHERE r.kind=? ORDER BY r.planned_for DESC, r.id DESC LIMIT ?",
                (kind, max(1, min(int(limit), 100)))).fetchall()
        return [self._round_row(r) for r in rows]

    def round_detail(self, rid):
        with self._db() as con:
            r = con.execute("SELECT * FROM auto_rounds WHERE id=?", (rid,)).fetchone()
            if not r:
                return None
            runs = [dict(x) for x in con.execute("SELECT * FROM auto_runs WHERE round_id=? ORDER BY id", (rid,))]
        removed = {}
        if any(x["site"] not in BY_TABLE for x in runs):   # an added website that was taken off later
            with self._db() as con:
                removed = {f"{monitor_db.CUSTOM_PREFIX}{r['id']}": r["name"]
                           for r in con.execute("SELECT id, name FROM custom_sites")}
        for x in runs:
            x["site_name"] = BY_TABLE[x["site"]]["name"] if x["site"] in BY_TABLE else removed.get(x["site"], x["site"])
        d = self._round_row(r)
        d["runs"] = runs
        return d

    def state(self, kind):
        now = self.clock()
        hist = self.history(kind)
        last = next((h for h in hist if h["status"] in ("completed", "interrupted")), None)
        out = {"kind": kind, "tz": "IST", "now": fmt(now), "now_ist": ist_text(now),
               "scheduler": self.status(now), "history": hist, "last": last,
               "running": self.active.get(kind)}
        if kind == "scheduled":
            cfg = self._get("scheduled")
            nxt = self.next_scheduled(now, cfg) if cfg["enabled"] else None
            out.update(enabled=cfg["enabled"], slots=cfg["slots"],
                       next=({"label": nxt[1]["label"], "at": fmt(nxt[0]), "ist": ist_text(nxt[0]),
                              "in_s": seconds_until(nxt[0], now)} if nxt else None))
        else:
            cfg = self._get("random")
            with self._db() as con:
                up = [r["planned_for"] for r in con.execute(
                    "SELECT planned_for FROM random_plan WHERE state='pending' ORDER BY planned_for")]
                win = con.execute("SELECT window_start, window_end FROM random_plan ORDER BY id DESC LIMIT 1").fetchone()
            out.update(enabled=cfg["enabled"], count=cfg["count"], interval_hours=cfg["interval_hours"],
                       upcoming=[{"at": u, "ist": ist_text(parse(u)), "in_s": seconds_until(parse(u), now)} for u in up],
                       next=({"label": "Random test", "at": up[0], "ist": ist_text(parse(up[0])),
                              "in_s": seconds_until(parse(up[0]), now)} if up else None),
                       window=({"start": win["window_start"], "end": win["window_end"],
                                "start_ist": ist_text(parse(win["window_start"])),
                                "end_ist": ist_text(parse(win["window_end"]))} if win and cfg["enabled"] else None))
        return out
