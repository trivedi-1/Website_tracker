# Website Monitoring — Documentation

How the 9 monitor scripts check each website, what gets saved in the database, and what each column means.

---

## 1. Overview

| # | Website | URL | Script | DB table | Check type |
|---|---|---|---|---|---|
| 1 | e-Notesheet | https://e-notesheet.aavantikagas.com/ | `portal_monitor.py` | `e_notesheet` | Login API |
| 2 | Vipatra | https://vipatra.aavantikagas.com/ | `vipatra_monitor.py` | `vipatra` | Login API |
| 3 | GPI Corporate Website | https://www.godfreyphillips.co.in/ | `gpi_website_monitor.py` | `gpi_website` | Page content |
| 4 | Central Portal (Prod) | https://mypng.gov.in/ | `central_portal_monitor.py` | `central_portal` | Page content |
| 5 | CUGL Customer Care Web (Prod) | https://dpngweb.cugl.co.in/ | `cugl_customer_care_monitor.py` | `cugl_customer_care` | Page content |
| 6 | CUGL DPNG Admin (Prod) | https://dpng.cugl.co.in:8443/ | `cugl_dpng_admin_monitor.py` | `cugl_dpng_admin` | Page content |
| 7 | CUGL Admin Old (Prod) | https://online.cugl.co.in/cugl#/login | `cugl_old_admin_monitor.py` | `cugl_old_admin` | Page content |
| 8 | MT-MKlick (Prod) | https://sfamt.godfreyphillips.co.in/#/ | `mt_mklick_monitor.py` | `mt_mklick` | Page content |
| 9 | Mirror (Prod) | https://secondarysales.godfreyphillips.co.in/#/signin | `mirror_monitor.py` | `mirror` | Page content |

Every script runs **two tests**. The website is **ONLINE only if both pass**; otherwise it is **OFFLINE**.

---

## 2. How every run works (all 9 scripts)

```
 ┌──────────────┐   ┌─────────────────────┐   ┌──────────────────────┐   ┌────────────┐   ┌─────────────┐
 │ Load .env    │ → │ Test 1: page loads  │ → │ Test 2: login API or │ → │ Send email │ → │ Save row in │
 │ settings     │   │ (HTTP 200 OK)       │   │ page content         │   │ (if on)    │   │ monitor.db  │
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

Timeout per request: `TIMEOUT` in `.env` (default **15 s**).
Errors never crash a script. They are caught and written to the log, the email and the database.

---

## 3. Test 2: the two kinds of check

### 3a. Login API check (e-Notesheet, Vipatra)

This proves the **backend and database are working**, not just that the web server is up.

| Step | Detail |
|---|---|
| Request | `POST /v1/accounts/admin_login/` with JSON body `{"email": "abcd@xyzabc.com"}` |
| Test email | A deliberately **unregistered** email, so **no OTP is ever sent** |
| Expected reply | HTTP **400**, JSON `{"status": false, "message": "This email id is not registered with us!"}` |
| PASS when | The reply is valid JSON **and** `status` is `false` **and** the message contains the expected text |
| FAIL when | Timeout, connection/SSL error, non-JSON response (e.g. an error HTML page), different message, or `status: true` |

Why this works: to answer "not registered", the server has to run its login code and look the email up in its user database. A correct reply shows the app server and database are both alive.

| Website | Login endpoint |
|---|---|
| e-Notesheet | https://e-notesheet.aavantikagas.com/v1/accounts/admin_login/ |
| Vipatra | https://vipatra.aavantikagas.com/v1/accounts/admin_login/ |

### 3b. Page content check (the other 7 websites)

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
- Code: `monitor_db.py` (creates the tables automatically, `save(table, record)`).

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
python3 monitor_db.py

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
| `TARGET_URL`, `LOGIN_URL`, `LOGIN_TEST_EMAIL`, `LOGIN_EXPECT_TEXT`, `LOG_FILE`, `MAIL_FROM_NAME` | e-Notesheet only | Site-specific settings |
| `<PREFIX>_TARGET_URL`, `<PREFIX>_EXPECT_TEXT`, ... | each other site | Per-site override |

Prefixes: `VIPATRA_`, `GPI_`, `CENTRAL_`, `CUGL_CC_`, `CUGL_DPNG_`, `CUGL_OLD_`, `MT_MKLICK_`, `MIRROR_`.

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
