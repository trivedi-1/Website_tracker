# Progress — Website monitoring (Aavantika Gas, CUGL, Godfrey Phillips)

> This file is kept up to date automatically by Claude after each change. Newest entries go in the **Changelog** at the bottom.
> Last updated: **2026-12-04 (after docs)**

Monitoring scripts for **9 websites**. Python 3 standard library only (no pip installs). **One separate self-contained script per website**, all sharing one `.env` file.

## All monitors

| # | Script | Website | Checks | Real email tested |
|---|---|---|---|---|
| 1 | `portal_monitor.py` | e-Notesheet — https://e-notesheet.aavantikagas.com/ | 200 + login API | ✅ 2026-12-04 12:21 |
| 2 | `vipatra_monitor.py` | Vipatra — https://vipatra.aavantikagas.com/ | 200 + login API | ✅ 2026-12-03 17:16 |
| 3 | `gpi_website_monitor.py` | GPI corporate — https://www.godfreyphillips.co.in/ | 200 + page text | ✅ 2026-12-04 11:40 |
| 4 | `central_portal_monitor.py` | Central Portal Prod — https://mypng.gov.in/ | 200 + page text | ✅ 2026-12-04 11:43 |
| 5 | `cugl_customer_care_monitor.py` | Customer care web Prod — https://dpngweb.cugl.co.in/ | 200 + page text | ✅ 2026-12-04 11:44 |
| 6 | `cugl_dpng_admin_monitor.py` | CUGL DPNG Admin Prod — https://dpng.cugl.co.in:8443/ | 200 + page text | ✅ 2026-12-04 11:44 |
| 7 | `cugl_old_admin_monitor.py` | CUGL Prod Admin (Old) — https://online.cugl.co.in/cugl#/login | 200 + page text | ✅ 2026-12-04 11:44 |
| 8 | `mt_mklick_monitor.py` | MT-MKlick Prod — https://sfamt.godfreyphillips.co.in/#/ | 200 + page text | ✅ 2026-12-04 11:45 |
| 9 | `mirror_monitor.py` | Mirror Prod — https://secondarysales.godfreyphillips.co.in/#/signin | 200 + page text | ✅ 2026-12-04 11:45 |

Each script logs to `logs/<script_name>.log`.
Exit codes (all scripts): 0 online / 1 offline / 2 email failed.

## How "online" is decided

**e-Notesheet & Vipatra (scripts 1–2)**: both tests must pass:
1. The homepage returns **HTTP 200 OK**.
2. The login API (`/v1/accounts/admin_login/`, JSON `{"email": ...}`) rejects an unregistered email (`abcd@xyzabc.com`) with **HTTP 400, status=false, "This email id is not registered with us!"**. No OTP is sent.

**The 7 sites added on 2026-12-04 (scripts 3–9)**: both tests must pass:
1. The page returns **HTTP 200 OK**.
2. The page HTML contains the site's expected text, so blank, error or default server pages count as offline:

| Script | Expected text |
|---|---|
| gpi_website | `Godfrey Phillips` |
| central_portal | `PNG Portal` |
| cugl_customer_care | `CUGL PNG` |
| cugl_dpng_admin | `CUGL PNG` |
| cugl_old_admin | `CUGL Admin` |
| mt_mklick | `<title>MT</title>` |
| mirror | `SecondarySales` |

Scripts 3–9 have no login-API check yet; each site's login works differently. A login check can be added per site later.

## Database — `monitor.db` (SQLite, added 2026-12-04)
- Every run of every script saves one row (including `--dry-run` / `--no-email` runs).
- One file, **9 tables (one per website), all with the same columns**: `e_notesheet`, `vipatra`, `gpi_website`, `central_portal`, `cugl_customer_care`, `cugl_dpng_admin`, `cugl_old_admin`, `mt_mklick`, `mirror`.
- Columns: `id, checked_at, url, status (ONLINE/OFFLINE), homepage_ok, http_code, http_reason, response_ms, check2_type (login/content), check2_ok, check2_detail, check2_ms, error, email_status (sent/disabled/dry-run/failed: …), email_to`.
- Shared helper `monitor_db.py`: creates the tables and has `save(table, record)`. Each script has `DB_TABLE = "..."`. A DB error is logged but never stops the monitor.
- `python3 monitor_db.py` prints the row count and last result per table. Override the DB path with the `MONITOR_DB` environment variable.
- Query example: `sqlite3 monitor.db "SELECT checked_at,status,response_ms FROM mirror ORDER BY id DESC LIMIT 10;"`

## Email design (added 2026-12-04 12:10)
- Shared template `email_template.py` used by all 9 scripts: `render()`, `attach_html()` (embeds the logo inline as `cid:site-logo`, so no "load images" prompt), `write_preview()`.
- The layout has: a status-coloured top strip, the site logo in a card, the site name (no URL; URLs are never shown in emails), a big status banner (✓ All systems operational / ✕ Website is down), 3 stat tiles (Status, Response time with Fast/Moderate/Slow, HTTP code), numbered health-check cards with PASSED/FAILED badges, the check time and a footer with the organisation name.
- Logos in `logos/` (downloaded from each site): `aavantika.png` (e-Notesheet, Vipatra), `gpi.png` (on a dark card because the logo is white), `central_portal.png`, `cugl.png` (Customer care, DPNG Admin), `cugl_old.png`, `mt_mklick.png`, `mirror.png` (on a dark card).
- Per-script constants: `LOGO_FILE`, `LOGO_BG`, `ORG`, `CHECK_DESC`.
- `--dry-run` now writes `logs/email_preview_<table>.html` (open it in a browser to see the email).
- Pre-change script backups: `/tmp/claude-1002/s/095091178612/scratchpad/bak2/` (temporary).

## Usage (same flags for every script)
```bash
python3 <script>.py --dry-run    # check + print email, don't send
python3 <script>.py              # check + send email
python3 <script>.py --no-email   # check only
python3 <script>.py --email      # force send even if EMAIL_ENABLED=false
```

## Config — `.env` (template: `.env.example`, chmod 600)
- Shared by all 9 scripts: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` (Gmail App Password), `MAIL_FROM`, `MAIL_TO` (comma-separated), `TIMEOUT`, `EMAIL_ENABLED`, `LOG_LEVEL`.
- Current recipients (`MAIL_TO`): (see `MAIL_TO` in `.env`).
- The unprefixed site keys (`TARGET_URL`, `LOGIN_*`, `LOG_FILE`, `MAIL_FROM_NAME`) belong to e-Notesheet only.
- Every other script ignores those keys and takes its own override via a prefix:
  - `VIPATRA_`, `GPI_`, `CENTRAL_`, `CUGL_CC_`, `CUGL_DPNG_`, `CUGL_OLD_`, `MT_MKLICK_`, `MIRROR_`
  - e.g. `MIRROR_TARGET_URL=...` or `GPI_EXPECT_TEXT=...`
- Environment variables override `.env`.

## Behaviour
- Each test retries once (after 5s) before failing.
- All errors (timeout, DNS, SSL, non-JSON, SMTP) are caught and logged; a result is always reported.
- An email (plain text + HTML) is sent on every run when enabled. Subject: `<Site> is Online/Offline - <date, time>`. Previews of the e-Notesheet email: `logs/email_preview_online.html` and `logs/email_preview_offline.html`.
- Logs rotate at 1 MB, 5 backups, and their paths are relative to the script folder (cron-safe).

## History
1. **2026-12-03** — First version: three scripts (`check_site.py`, `check_login.py`, `check_portal.py`) with `config.env`. These now live in `old_scripts/`.
2. **2026-12-03** — Merged them into a single `portal_monitor.py` that reads `.env`.
3. **2026-12-03** — Added an HTML email + previews (designed with the impeccable skill; see `.impeccable/`, `.claude/skills`).
4. **2026-12-03** — Added `vipatra_monitor.py` (clone of the e-Notesheet one that shares `.env`). Real email sent OK.
5. **2026-12-04** — Added 7 more monitors (GPI + 6 Prod sites), each a separate script generated from one template. All 7 tested with a real email, one by one, and all were ONLINE.

## Dev/UAT sites (mentioned, no scripts yet)
The user first sent a Dev/UAT list and then replaced it with Prod URLs. These can be added later in the same way:
- Central Portal Dev — https://65.0.114.147/
- Customer care web Dev — https://demo.triazinesoft.com/cugl_dpng_web/
- CUGL DPNG Admin Dev — https://demo.triazinesoft.com/cugltest_dpng/
- MT-MKlick UAT — https://uatsfamt.godfreyphillips.co.in/#/
- Mirror UAT — https://uatsecondarysales.godfreyphillips.co.in/#/signin

## Current status (2026-12-04 11:48)
- All 9 websites are ONLINE.
- 8 of the 9 have sent a real email successfully. e-Notesheet (`portal_monitor.py`) has not sent one yet.
- **No scheduling (cron) is installed yet**, so the scripts only run when started by hand.

## TODO
- [ ] Decide the email frequency before scheduling: running all 9 every 30 min means 9 emails per run, about 430 a day. Options: every run / only when offline / daily summary.
- [ ] Add cron entries for all 9 scripts (format: `*/30 * * * * /usr/bin/python3 /home/umang/Desktop/projects/webautomation/<script>.py > /dev/null 2>&1`).
- [x] Do one real email send of `portal_monitor.py` (e-Notesheet).
- [ ] Optional: add login-API checks to scripts 3–9, one site at a time.
- [ ] Optional: add scripts for the Dev/UAT sites.
- [ ] Rewrite `README.md` (it's outdated and still describes `check_site.py`/`config.env`).
- [ ] Optional: delete `old_scripts/`, `logs/check_site.log` and `__pycache__/`.

## Changelog
- 2026-12-04 — progress.md rewritten to reflect the current state. Auto-update of this file enabled.
- 2026-12-04 11:35 — Added 7 site monitors (GPI + 6 Prod). All ran ONLINE with `--no-email`.
- 2026-12-04 11:40 — GPI: real email sent OK (ONLINE).
- 2026-12-04 11:43 — Central Portal: real email sent OK (ONLINE).
- 2026-12-04 11:44 — CUGL Customer Care: real email sent OK (ONLINE).
- 2026-12-04 11:44 — CUGL DPNG Admin: real email sent OK (ONLINE).
- 2026-12-04 11:44 — CUGL Old Admin: real email sent OK (ONLINE).
- 2026-12-04 11:45 — MT-MKlick: real email sent OK (ONLINE).
- 2026-12-04 11:45 — Mirror: real email sent OK (ONLINE). All 7 new monitors tested.
- 2026-12-04 11:48 — progress.md cleaned up and consolidated (one table for all 9 monitors, current status, TODO).
- 2026-12-04 11:52 — Added SQLite database `monitor.db` + `monitor_db.py`. All 9 scripts now save every run to their own table (same format). All 9 tested: 1 row each, ONLINE.
- 2026-12-04 — Added `MONITORING_DOCS.md`: common documentation of how every URL is checked, the two test types, DB columns, config and queries.
- 2026-12-04 12:10 — New email design with per-site logos (`email_template.py`, `logos/`). All 9 dry-runs OK; online/offline previews checked visually. Real send with the new design not yet done.
- 2026-12-04 12:22 — Sent one real email from all 9 monitors with the new logo design. All ONLINE, all sent OK (including e-Notesheet's first real send).
- 2026-12-04 12:32 — Removed every URL from the emails (header link, 'URL' row, login 'Endpoint' row) per user request. URLs are still kept in the DB `url` column and the logs. All 9 dry-runs verified: no URL in the HTML or plain text.
- 2026-12-04 12:33 — GPI: real email re-sent (no-URL design) to check in Gmail.
- 2026-12-04 12:35 — Emails: removed response time (row + tile) and page size from all 9; stat tiles now Status + HTTP code. GPI corporate website email shows its website link under the name (other 8 still show no URL). Response time is still saved in the DB.
- 2026-12-04 12:35 — GPI: real email sent with the latest design (no response time/page size, website link shown).
- 2026-12-04 12:39 — DB deployment rule: `monitor_db.connect()` reuses an existing monitor.db (append only); if it's missing it creates the file+folder+9 tables; it creates missing tables and adds missing columns without touching old data. DB messages go to each script's log. Tested: new file, existing file, missing table, missing column. Documented in MONITORING_DOCS.md.

## NEXT: Dashboard plan (proposed 2026-12-04, waiting for approval)
- Stack: `dashboard.py` (Python stdlib `http.server`, no installs) serving a JSON API that reads `monitor.db` in read-only mode, plus one web app `dashboard/` (index.html + app.js + styles.css, vanilla JS, SVG charts, no CDN). Hash routing: `#/`, `#/site/<table>`, `#/data/<table>`.
- Pages: (1) Overview: hero "X of 9 online", 9 site cards (logo, status, 24h uptime, last check, sparkline, last-48-checks status bar). (2) Site pages ×9 in a slider (arrows, dots, ← → keys, swipe): KPIs (uptime 24h/7d/30d, avg/p95 response, last outage), response-time chart, status timeline heatmap, incidents list, recent checks. (3) Data explorer: a list of the 9 site names with logos; click one to load its SQLite rows in a table (filters: date range, status; pagination; CSV export).
- Improvements: shared `sites.py` registry (name/table/logo/org/url, used by scripts + dashboard), incidents computed from consecutive OFFLINE rows, auto-refresh 60s, light/dark theme, mobile layout, optional login (basic auth via .env), systemd service + cron instructions.
- Open questions: show URLs on the dashboard? show response time (hidden in email)? login needed? port?
- 2026-12-04 14:09 — Git repo initialised and pushed to https://github.com/trivedi-1/Website_tracker (branch main, commit 904db63). .gitignore excludes .env, monitor.db, logs/, __pycache__/ and local tooling folders. Recipient emails redacted from progress.md.
