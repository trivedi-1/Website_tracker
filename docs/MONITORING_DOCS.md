# Website Monitoring — Documentation

How the 9 monitor scripts check each website, what gets saved in the database, what each column means, how manual tests from the dashboard work (section 7), and how to deploy (section 8).

---

## 1. Overview

| # | Website | URL | Script | DB table | Check type |
|---|---|---|---|---|---|
| 1 | e-Notesheet | https://e-notesheet.aavantikagas.com/ | `cron/monitors/portal_monitor.py` | `e_notesheet` | Login API |
| 2 | Vipatra | https://vipatra.aavantikagas.com/ | `cron/monitors/vipatra_monitor.py` | `vipatra` | Login API |
| 3 | GPI Corporate Website | https://www.godfreyphillips.co.in/ | `cron/monitors/gpi_website_monitor.py` | `gpi_website` | Page content |
| 4 | Central Portal (Prod) | https://mypng.gov.in/ | `cron/monitors/central_portal_monitor.py` | `central_portal` | Page content |
| 5 | CUGL Customer Care Web (Prod) | https://dpngweb.cugl.co.in/ | `cron/monitors/cugl_customer_care_monitor.py` | `cugl_customer_care` | Login API |
| 6 | CUGL DPNG Admin (Prod) | https://dpng.cugl.co.in:8443/ | `cron/monitors/cugl_dpng_admin_monitor.py` | `cugl_dpng_admin` | Login API |
| 7 | CUGL Admin Old (Prod) | https://online.cugl.co.in/cugl#/login | `cron/monitors/cugl_old_admin_monitor.py` | `cugl_old_admin` | Login API |
| 8 | MT-MKlick (Prod) | https://sfamt.godfreyphillips.co.in/#/ | `cron/monitors/mt_mklick_monitor.py` | `mt_mklick` | Login API |
| 9 | Mirror (Prod) | https://secondarysales.godfreyphillips.co.in/#/signin | `cron/monitors/mirror_monitor.py` | `mirror` | Login API |

Every script runs **two tests**. The website is **ONLINE only if both pass**; otherwise it is **OFFLINE**.

---

## 2. How every run works (all 9 scripts)

```
 ┌──────────────┐   ┌─────────────────────┐   ┌──────────────────────┐   ┌────────────┐   ┌─────────────┐
 │ Load .env    │ → │ Test 1: page loads  │ → │ Test 2: login API or │ → │ Send email │ → │ Save row in │
 │ settings     │   │ (HTTP 200 OK)       │   │ login API / content  │   │ (if on)    │   │ monitor.db  │
 └──────────────┘   └─────────────────────┘   └──────────────────────┘   └────────────┘   └─────────────┘
```

1. **Load settings** from `.env` (email server, recipients, timeout, etc.).
2. **Test 1: Website availability.** Request the URL with a normal GET.
   - PASS only if the server answers **HTTP 200 OK**.
   - Anything else is a FAIL: 404, 500, 502, timeout, DNS failure, SSL error, connection refused.
3. **Test 2:** a deeper check of the site's functionality (see section 3).
4. **Retry:** if a test fails, the script waits **5 seconds** and tries once more before marking it failed, so a short network glitch doesn't trigger a false alarm.
5. **Result:** ONLINE (exit code 0) or OFFLINE (exit code 1).
6. **Email:** a status email (HTML + plain text, with the site logo) is sent to `MAIL_TO` on every run, unless email is turned off. **The email never shows any URL**; URLs are only stored in the database and logs. Exit code 2 means the email failed.
7. **Database:** one row is saved in that website's table in `monitor.db`, on every run.

Timeout per request: `TIMEOUT` in `.env` (default **15 s**). It limits every single wait (connecting, each chunk of the reply). On top of that each check has an **overall limit of 2 x `TIMEOUT`** (30 s by default), so a website that keeps a connection open and trickles data cannot hold the script forever; such a check fails with a "Timeout" result like any other.
Errors never crash a script. They are caught and written to the log, the email and the database.

---

## 3. Test 2: the two kinds of check

7 websites use the **login API check** (3a); GPI Corporate Website and Central Portal use the **page content check** (3b).

### 3a. Login API check (e-Notesheet, Vipatra, MT-MKlick, Mirror, CUGL Customer Care, CUGL DPNG Admin, CUGL Admin Old)

This proves the **backend and database are working**, not just that the web server is up.

| Step | Detail |
|---|---|
| Request | `POST /v1/accounts/admin_login/` with JSON body `{"email": "abcd@xyzabc.com"}` |
| Test email | A deliberately **unregistered** email, so **no OTP is ever sent** |
| Expected reply | HTTP **400**, JSON `{"status": false, "message": "This email id is not registered with us!"}` |
| PASS when | The reply is valid JSON **and** `status` is `false` **and** the message contains the expected text |
| FAIL when | Timeout, connection/SSL error, non-JSON response (e.g. an error HTML page), different message, or `status: true` |

Why this works: to answer "not registered", the server has to run its login code and look the email up in its user database. A correct reply shows the app server and database are both alive.

| Website | Login endpoint | Request body | Expected rejection |
|---|---|---|---|
| e-Notesheet | https://e-notesheet.aavantikagas.com/v1/accounts/admin_login/ | `email` | `This email id is not registered with us!` |
| Vipatra | https://vipatra.aavantikagas.com/v1/accounts/admin_login/ | `email` | `This email id is not registered with us!` |
| MT-MKlick | https://sfamt.godfreyphillips.co.in:3000/api/v1/web/account/login/ | `email`, dummy `password` | `Invalid User` |
| Mirror | https://secondarysales.godfreyphillips.co.in:8000/api/v1/login/ | `username`, `user_type`, dummy `password` | `Incorrect login credentials` |
| CUGL Customer Care, CUGL DPNG Admin | https://dpng.cugl.co.in/v1/admin/admin_login/ | `email`, dummy `password` | `does not exist` |
| CUGL Admin (Old) | https://online.cugl.co.in:8443/v1/accounts/web_login/ | `username`, dummy `password` | `Invalid User ID` |

The last 5 APIs need a password field, so the monitor sends a fixed **dummy** password with the unregistered email. The account does not exist, so nothing is logged in, locked or sent (no OTP/SMS). The endpoints were found in each site's own JavaScript. CUGL Customer Care's own page uses an OTP login, so it checks the shared CUGL admin login backend instead (same backend as CUGL DPNG Admin); the OTP call is never made.

### 3b. Page content check (GPI Corporate Website, Central Portal)

This proves the server is returning the **real website**, not an error or placeholder page that still returns 200.

| Step | Detail |
|---|---|
| Request | Same GET as Test 1 (the page HTML is read, up to 2 MB) |
| PASS when | The page returned 200 **and** its HTML contains the expected text (case-insensitive) |
| FAIL when | The text is missing: a blank page, a default server page (e.g. "Welcome to nginx"), a maintenance page, a wrong site, or Test 1 failed |

Expected text per website (taken from each site's `<title>`):

| Website | Expected text |
|---|---|
| GPI Corporate Website | `Godfrey Phillips` |
| Central Portal | `PNG Portal` |

> Note: Central Portal's login API is not covered yet (the site could not be reached while the other logins were being added), so it keeps the content check. GPI is a public corporate site and is intentionally left on this check.

---|---|
| GPI Corporate Website | `Godfrey Phillips` |
| Central Portal | `PNG Portal` |
| CUGL Customer Care Web | `CUGL PNG` |
| CUGL DPNG Admin | `CUGL PNG` |
| CUGL Admin (Old) | `CUGL Admin` |
| MT-MKlick | `<title>MT</title>` |
| Mirror | `SecondarySales` |

> Note: MT-MKlick, Mirror, Central Portal and the CUGL admin sites are single-page apps (the `#/...` part of the URL is handled in the browser). The check confirms the app shell is being served. It does not test their login API; a login check can be added per site later.

---

## 4. Database — `monitor.db`

- SQLite file in the project folder (change the path with the `MONITOR_DB` environment variable).
- **9 tables, one per website, all with the identical column format.** There's one row per script run.
- Code: `cron/shared/monitor_db.py` (creates the tables automatically, `save(table, record)`).

### Deployment rule (new server or existing server)
| Situation | What the script does |
|---|---|
| `monitor.db` already exists | Reuses it and **appends** the new row. Old data is never deleted or overwritten. |
| `monitor.db` doesn't exist | Creates the file (and its folder), creates all 9 tables, then saves the row. Logs `Database not found, created new file: ...` |
| A table is missing | Creates only that table and logs `Table 'x' was missing, created it` |
| A table is missing a column (older DB) | Adds the column (`ALTER TABLE`) and keeps old rows. Logs `added missing column` |

To put the database somewhere else on the server, set `MONITOR_DB=/path/to/monitor.db` (in the environment or the cron line). To copy history from another machine, just copy `monitor.db` to that path before the first run.

### Columns (same in every table)

| Column | Type | Meaning | Example |
|---|---|---|---|
| `id` | INTEGER | Auto-increment row number | `42` |
| `checked_at` | TEXT | Local date/time of the check | `2026-12-04 11:52:17` |
| `url` | TEXT | URL that was checked | `https://mypng.gov.in/` |
| `status` | TEXT | Final result | `ONLINE` / `OFFLINE` |
| `homepage_ok` | INTEGER | Test 1 result (1 = pass, 0 = fail) | `1` |
| `http_code` | INTEGER | HTTP status code from Test 1 (NULL if no response) | `200`, `502`, `NULL` |
| `http_reason` | TEXT | Reason text or error type | `OK`, `Timeout`, `Connection error`, `SSL error` |
| `response_ms` | INTEGER | How long the page took to answer (milliseconds) | `245` |
| `check2_type` | TEXT | Which kind of Test 2 ran | `login` / `content` |
| `check2_ok` | INTEGER | Test 2 result (1 = pass, 0 = fail) | `1` |
| `check2_detail` | TEXT | What Test 2 saw | `http=400 msg=This email id is not registered with us!` or `expect='PNG Portal' found=yes` |
| `check2_ms` | INTEGER | Test 2 response time (ms). For content checks it equals `response_ms` | `119` |
| `error` | TEXT | Error message if anything failed (NULL when fine) | `No response within 15s` |
| `email_status` | TEXT | What happened with the email | `sent`, `disabled`, `dry-run`, `failed: <reason>` |
| `email_to` | TEXT | Who the email was sent to | `a@x.com, b@x.com` |

### Useful queries

```bash
# Row count + last result for every table
python3 cron/shared/monitor_db.py

# Last 10 checks for one site
sqlite3 monitor.db "SELECT checked_at, status, http_code, response_ms FROM mirror ORDER BY id DESC LIMIT 10;"

# All outages for a site
sqlite3 monitor.db "SELECT checked_at, http_reason, check2_detail, error FROM e_notesheet WHERE status='OFFLINE';"

# Uptime % and average response time
sqlite3 monitor.db "SELECT ROUND(100.0*SUM(status='ONLINE')/COUNT(*),2) AS uptime_pct, AVG(response_ms) AS avg_ms FROM gpi_website;"
```

---

## 5. Configuration (`.env`)

| Key | Used by | Meaning |
|---|---|---|
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | all | Email server login (Gmail App Password) |
| `MAIL_FROM`, `MAIL_TO` | all | Sender; recipients (comma-separated) |
| `EMAIL_ENABLED` | all | `true`/`false`: master on/off switch for email |
| `TIMEOUT` | all | Seconds to wait per request (default 15) |
| `LOG_LEVEL` | all | `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `<PREFIX>_TARGET_URL`, `<PREFIX>_LOGIN_URL`, `<PREFIX>_LOGIN_TEST_EMAIL`, `<PREFIX>_LOGIN_EXPECT_TEXT`, ... | each login-check site | Per-site override |
| `<PREFIX>_TARGET_URL`, `<PREFIX>_EXPECT_TEXT` | GPI, Central Portal | Per-site override (content check) |

Unprefixed `TARGET_URL`, `LOGIN_*`, `LOG_FILE` and `MAIL_FROM_NAME` are ignored by every monitor. Prefixes: `ENOTESHEET_`, `VIPATRA_`, `GPI_`, `CENTRAL_`, `CUGL_CC_`, `CUGL_DPNG_`, `CUGL_OLD_`, `MT_MKLICK_`, `MIRROR_`.

---

## 6. Running a script

```bash
python3 <script>.py --dry-run    # run checks, print the email, don't send it
python3 <script>.py              # run checks + send email
python3 <script>.py --no-email   # run checks only
python3 <script>.py --email      # force email even if EMAIL_ENABLED=false
```

| Exit code | Meaning |
|---|---|
| 0 | ONLINE |
| 1 | OFFLINE |
| 2 | Email could not be sent |

Logs: `logs/<script_name>.log` (rotates at 1 MB, keeps 5 old files).

---

## 7. Manual tests (from the dashboard)

The dashboard can run any website's check on demand ("Test now" on each overview row, "Run test now" on a site page, "Test all websites" on the overview) and show live progress and the result.

### How it works

```
 Browser ──POST /api/manual/run──▶ dashboard/dashboard.py ──▶ manual_runs row (status: queued)
    ▲                                   │
    │                                   ▼  starts the SAME script cron uses, as a subprocess:
    │                       python3 <site>_monitor.py --no-email     (env ZEMBO_MANUAL_RUN=<run id>)
    │                                   │
    │   Server-Sent Events              ▼  Test 1 → Test 2 → monitor_db.save()
    └──── /api/events ◀── hub ◀── row updated: running → passed / failed / error
```

* **Same logic, not a copy.** The monitor script itself runs, so the two-step check and its retries are identical to cron.
* **No email.** `--no-email` is always passed. A manual test never emails anyone.
* **Never in the cron history.** Because `ZEMBO_MANUAL_RUN` is set, `monitor_db.save()` fills the run's row in `manual_runs` instead of adding a row to the site's table. Uptime, outages and averages are therefore unaffected. The newest check, scheduled or manual, does set the website's current status, and manual results appear in the history squares and "Recent checks".
* **Never blocks cron.** Manual runs take no lock of any kind, so a scheduled run never skips because of one, whatever scheduling the admin sets up. (Rarely, a site gets two requests at the same moment; that is harmless.)
* **Save first, then announce.** Every state change is committed to the database before the event is pushed, so the page and the database cannot disagree. After a reconnect the page re-reads the state from the database.

### Run states (`manual_runs.status`)

| Status | Meaning |
|---|---|
| `queued` | Accepted, waiting for a free slot (`MANUAL_PARALLEL`, default 2) |
| `running` | The script is running. `step` is `starting` → `test1` → `test2` (taken from the script's own log lines) |
| `passed` | Script finished and the site is ONLINE (both tests passed) |
| `failed` | Script finished and the site is OFFLINE (a test failed) |
| `error` | The script crashed, could not start, or was stopped after `MANUAL_TIMEOUT` (default 120 s, never less than the script needs for the current `TIMEOUT`); `error` holds the reason |
| `interrupted` | The dashboard restarted while the test was running (marked at start-up) |

One test per website at a time: pressing the button again while one is queued or running returns that run (no duplicate).

### `manual_runs` table

| Column | Meaning |
|---|---|
| `id`, `site` | Run id; the site's table name (e.g. `vipatra`) |
| `status`, `step` | State (above) and current step |
| `requested_at`, `started_at`, `finished_at` | Local times `YYYY-MM-DD HH:MM:SS` |
| `triggered_by`, `exit_code` | Dashboard login name; the script's exit code |
| `result_status` | `ONLINE` / `OFFLINE` as decided by the script |
| `url`, `homepage_ok`, `http_code`, `http_reason`, `response_ms` | Test 1 result (same meaning as section 4) |
| `check2_type`, `check2_ok`, `check2_detail`, `check2_ms` | Test 2 result |
| `error` | Error text, or why the run could not finish |

Rows older than `MANUAL_KEEP_DAYS` (default 90) are deleted automatically. The site tables are never touched.

### API (all need the dashboard login)

| Request | Returns |
|---|---|
| `POST /api/manual/run` `{"site": "<table>"}` or `{"all": true}` (header `X-Zembo: 1` required) | `{"runs": [...], "started": n}` (HTTP 202) |
| `GET /api/manual/runs?site=<table>&limit=15` | `{"runs": [...], "active": [...]}` |
| `GET /api/manual/run/<id>` | one run |
| `GET /api/events` | live stream: `run` (a run changed) and `checks` (cron stored a new result) |

---

## 7b. Automatic tests (Scheduled, Random) and email recipients

Two engines run in a background thread of the dashboard service (`dashboard/autotests.py`), so no cron lines are needed (**do not also schedule the 9 scripts with cron**, or each website is tested twice). Turn them off with `AUTO_ENABLED=false`.

```
 tick every 10 s ──▶ Scheduled engine (09:00 / 15:00 / 21:00 IST)   Random engine (N times per Y hours)
                          │  claim (kind, slot, planned_for) in auto_rounds  ── UNIQUE: exactly once
                          ▼
                     round = 9 websites, 3 at a time, per website:
                     python3 <site>_monitor.py --email   env MAIL_TO=<that website's recipients>
                                                         env ZEMBO_AUTO_RUN=<auto_runs id>
                          ▼  monitor_db.save(): normal site table row  +  fills the auto_runs row
                     hub event {"type":"auto"} ──▶ open pages redraw without a refresh
```

* **Same scripts, email on.** Unlike a manual test, the round is not a manual run (`ZEMBO_MANUAL_RUN` is removed from the environment), so the result goes to the website's table and counts in uptime, exactly like a cron row. With no recipient for a website the script runs with `--no-email` (shown as "No email").
* **Times.** IST is a fixed +05:30 offset. Stored times are the server's local time, like the rest of the database; the pages show IST.
* **Scheduled.** Defaults 09:00, 15:00, 21:00; each slot has a time and an on/off switch, plus a master switch. Two enabled slots cannot share a time.
* **Random.** `count` 1–50, `interval_hours` 1–168. Windows are consecutive blocks; N times are drawn per window and stored in `random_plan`. Saving re-plans from now (finished rounds stay in the history); switching off clears the plan.
* **No duplicates.** The slot/time is claimed first (`INSERT` on a `UNIQUE` key). One round per kind at a time (a second is recorded as `skipped`), and a website already under test is skipped. Manual tests take no lock and never block a round.
* **Late and restarts.** More than `AUTO_GRACE_MIN` (default 30) minutes late → `missed`, not run. Rounds and runs left `queued`/`running` by a restart become `interrupted` and are never repeated. Fires from before the settings were last saved are ignored, so saving never invents missed rounds.
* **Keeping data.** Rounds, runs and plan rows older than `AUTO_KEEP_DAYS` (180) are deleted at start-up.

### Tables

| Table | Holds |
|---|---|
| `auto_settings(key, value)` | JSON settings for `scheduled` and `random`, the one-time seed flag |
| `auto_rounds` | one row per round: `kind` (scheduled/random), `slot`, `planned_for`, `status` (running, completed, skipped, missed, interrupted), start/finish, totals |
| `auto_runs` | one row per website per round: status, HTTP code, response ms, `email_status`, `email_to`, `site_row_id` (the row it added to the site table) |
| `random_plan` | the planned random times: `pending`, `done`, `missed` |
| `notify_recipients(id, email, name, enabled)` and `notify_map(recipient_id, site, enabled)` | who is emailed about which website |

### API (all need the dashboard login; POST needs header `X-Zembo: 1`)

Bodies are JSON objects. Switches (`enabled`) must be real `true`/`false`; anything invalid gets a 400 with a plain message. Every response carries `X-Server-UTC-Offset` (minutes), the UTC offset of the server's clock, which the page uses to read the stored times. Times in the answers are given in IST (`ist`, `planned_ist`, `started_ist`) and countdowns as seconds (`in_s`), so a page never depends on its own time zone.

| Request | Purpose |
|---|---|
| `GET /api/auto/scheduled`, `GET /api/auto/random` | settings, next time, last round, history, scheduler status |
| `GET /api/auto/round/<id>` | the per-website results of one round |
| `POST /api/auto/scheduled/settings` `{enabled, slots:[{id,time,enabled}]}` | save the schedule |
| `POST /api/auto/random/settings` `{enabled, count, interval_hours}` | save the random settings |
| `GET /api/notify` | recipients, their website mapping, per-website summary, `smtp_ready` |
| `POST /api/notify/recipient` `{email, name}` | add (mapped to all websites) |
| `POST /api/notify/recipient/<id>` `{enabled}` or `{name}` · `POST …/<id>/delete` | switch on/off, rename, remove |
| `POST /api/notify/map` `{recipient, site or "*", enabled}` | tick or untick one website, or all |
| `GET /api/events` | adds an `auto` event when a round changes |

The hand-written **Draft mail** page is switched off (`MAIL_DRAFT_ENABLED=false`); its API answers 404 and the code and tables are kept.

---

## 8. Deployment

One codebase, three independent pieces. Scheduling the 9 scripts is done by the server admin (list of commands in `README.md`, "Scheduling"; an nginx snippet for HTTPS is in the README too). Files in `deploy/`:

| File | Installed as | Purpose |
|---|---|---|
| `zembo-dashboard.service` | `/etc/systemd/system/zembo-dashboard.service` | Dashboard: always on, `Restart=always`, runs as the user you put in `User=`, only the project folder is writable. Copy it by hand (README, "Deploy on a server") |

### Day-to-day commands

```bash
systemctl status zembo-dashboard            # is the dashboard up?
journalctl -u zembo-dashboard -f            # dashboard log
tail -f ~/webautomation/logs/vipatra_monitor.log # one site's log (written by cron and manual runs)
python3 ~/webautomation/cron/shared/monitor_db.py   # row counts + last result per table
cd ~/webautomation && git pull && sudo systemctl restart zembo-dashboard   # deploy new code
```

### Independence, summarised

| If this stops… | …this is affected |
|---|---|
| Dashboard service | The automatic tests pause too (they run inside it): a test that falls due while it is stopped is recorded as missed if it is later than `AUTO_GRACE_MIN`. Cron checks, emails and the database continue. |
| Cron / the schedule | No new cron checks or alert emails (the dashboard shows the old data). The dashboard's own Scheduled and Random tests are unaffected. |
| A manual test | Nothing. It writes only `manual_runs`, sends no email, takes no cron lock. |

Note: there is no alert if the whole server or cron stops, because nothing watches the watcher. An external heartbeat (for example a cron line that pings a monitoring service) can be added later.

### Notes for the server admin

* Keep `MONITOR_DB` unset so cron and the dashboard use the same `monitor.db` next to the scripts (cron scripts read it from the real environment, not from `.env`).
* The database runs in WAL mode (extra `monitor.db-wal` / `-shm` files next to it). Back up with `sqlite3 monitor.db ".backup file"`, or copy all three files together.
* The service has `ProtectHome=false` so the project can live in a home folder; keep it that way if it does.
* An older, separate service (`enotesheet-monitor.service`, from another folder) may exist on the machine; it is not part of this system.
