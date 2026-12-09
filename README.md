# ZEMBO by Triazine Software: website monitoring

Monitors 9 websites with a two-step check, emails the result, stores every check in SQLite,
and shows everything on a login-protected dashboard. Python 3 standard library only: there is
nothing to `pip install`.

Three independent parts share one codebase and one database file (`monitor.db`):

| Part | What it is | How it runs |
|---|---|---|
| **Cron monitoring** | The 9 `cron/monitors/*_monitor.py` scripts: Test 1 (homepage HTTP 200) + Test 2 (login API or page content), one retry each, email, save a row. | `cron`, scheduled by the server admin (see Scheduling) |
| **Dashboard service** | `dashboard/dashboard.py` serves the web app (`dashboard/web/`) and a JSON API. Read-only on monitoring data. | `systemd` service, always on (`deploy/zembo-dashboard.service`) |
| **Manual testing** | "Run test now" / "Test all websites" in the dashboard. Runs the **same scripts** on demand and shows live progress and the result. | Started by the dashboard, one short-lived process per test (`dashboard/manual_tests.py`) |

They are independent: stopping the dashboard does not stop cron or its emails; a manual test
never sends an email, never adds a row to the cron history (so it never changes uptime), and
uses no cron lock (so it can never make a scheduled run skip).

## Files

```
webautomation/
├── README.md                start here
├── .env.example             every setting (copy to .env; the real .env is never committed)
│
├── cron/                    ① EVERYTHING CRON NEEDS  (2 folders)
│   ├── monitors/            the 9 *_monitor.py scripts: the commands cron runs
│   └── shared/              helpers + assets they use: monitor_db.py, email_template.py, logos/
│
├── dashboard/               ② THE WEB DASHBOARD  (1 folder, always-on service)
│   ├── dashboard.py         HTTP server + API + sign-in + live updates
│   ├── manual_tests.py      "Test now" runner
│   ├── sites.py             the list of websites
│   └── web/                 the browser app (index.html, app.js, styles.css, login.*, fonts/)
│
├── deploy/                  the systemd service file for the dashboard
├── docs/                    MONITORING_DOCS.md, progress.md (change log), PRODUCT.md
├── archive/old_scripts/     first-generation scripts, not used any more
└── (created at runtime, git-ignored)   .env · monitor.db · logs/
```

**Which folder is for what**

| | Folders it needs | Notes |
|---|---|---|
| **Cron** | `cron/` (monitors + shared) and `.env` | Runs on its own. `monitor.db` and `logs/` are created automatically. |
| **Dashboard** | `dashboard/` and `.env` | It also *reads* `cron/`: the "Test now" button runs the scripts from `cron/monitors/`, and it shows `cron/shared/logos` and the same `monitor.db`. So keep the whole project together on one server, as one user. |


## Deploy on a server (Linux with systemd)

**First time** (as the user that will own and run it; `sudo` only for the service steps; any folder works, `~/webautomation` is the example):

```bash
git clone -b automationweb-cron-deploy https://github.com/trivedi-1/Website_tracker.git ~/webautomation
cd ~/webautomation
cp .env.example .env && chmod 600 .env && nano .env     # SMTP, MAIL_TO, DASHBOARD_USER / DASHBOARD_PASSWORD
sed -e "s|@APP_USER@|$USER|" -e "s|@APP_DIR@|$PWD|" deploy/zembo-dashboard.service | sudo tee /etc/systemd/system/zembo-dashboard.service >/dev/null
sudo systemctl daemon-reload && sudo systemctl enable --now zembo-dashboard
```

`monitor.db` and `logs/` are created automatically on first start.

**Deploying later changes** (nothing else is needed):

```bash
cd ~/webautomation && git pull && sudo systemctl restart zembo-dashboard
```

Cron needs no restart: it runs the scripts from the same folder, so it uses the new code on its next run.
`.env`, `monitor.db` and `logs/` are git-ignored, so a pull never touches them. Run `git pull` as the
user the service runs as. If `git pull` ever changes `deploy/zembo-dashboard.service`, copy it again
(same `sed ... | sudo tee` line) and run `sudo systemctl daemon-reload`.

Remove the service: `sudo systemctl disable --now zembo-dashboard && sudo rm /etc/systemd/system/zembo-dashboard.service`
(code, `.env` and data are kept).

Put HTTPS in front of the dashboard (it uses a password login) and set `DASHBOARD_HOST=127.0.0.1`
in `.env`. With nginx, the live-update stream needs buffering switched off, otherwise results
only appear when the stream closes:

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
}
location = /api/events {            # live updates (Server-Sent Events)
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_buffering off;
    proxy_read_timeout 1h;
}
```

Requirements: `python3` (developed and tested on 3.12), `systemd`, and `cron` for the monitor scripts. Outgoing HTTPS to the
monitored sites and SMTP access for the emails.

## Scheduling (for the server admin)

The 9 monitor scripts are ready to be scheduled as they are. Each one is a plain command, with no
arguments needed; the schedule and any locking are the admin's choice:

```
python3 <install dir>/cron/monitors/portal_monitor.py              # e-Notesheet
python3 <install dir>/cron/monitors/vipatra_monitor.py
python3 <install dir>/cron/monitors/gpi_website_monitor.py
python3 <install dir>/cron/monitors/central_portal_monitor.py
python3 <install dir>/cron/monitors/cugl_customer_care_monitor.py
python3 <install dir>/cron/monitors/cugl_dpng_admin_monitor.py
python3 <install dir>/cron/monitors/cugl_old_admin_monitor.py
python3 <install dir>/cron/monitors/mt_mklick_monitor.py
python3 <install dir>/cron/monitors/mirror_monitor.py
```

Run them as the same user as the dashboard (so both can write `monitor.db`), with the install
directory as the working folder or not (they find their own `.env`). They write their own rotating
log in `logs/`, so cron output can be discarded. Do not set `MONITOR_DB` for cron unless the
dashboard service gets the same value.

## Run by hand

```bash
python3 cron/monitors/vipatra_monitor.py --dry-run     # check + print the email, don't send, still saves a row
python3 cron/monitors/vipatra_monitor.py --no-email    # check only
python3 cron/monitors/vipatra_monitor.py               # check + send email (if EMAIL_ENABLED=true)
python3 dashboard/dashboard.py             # dashboard on http://0.0.0.0:8080 (needs .env login)
python3 cron/shared/monitor_db.py            # create/upgrade the database and print row counts
```

Exit codes of a monitor script: 0 = online, 1 = offline, 2 = email failed.

## Manual testing, in short

* Test one website: press **Test now** on its row in the overview, or **Run test now** on its site page. Test everything: **Test all websites** on the overview.
* The page shows **Test in progress** with a spinner, a timer and the steps, then turns into
  the result by itself: no reload. The result is saved in the `manual_runs` table first, then
  pushed to every open browser (Server-Sent Events).
* States: `queued`, `running`, `passed`, `failed`, `error` (script crashed or timed out),
  `interrupted` (dashboard restarted mid-test).
* Limits (in `.env`): `MANUAL_PARALLEL` (2), `MANUAL_TIMEOUT` (120 s), `MANUAL_KEEP_DAYS` (90).
* One test per website at a time: pressing again while one is running just shows that one.

See `docs/MONITORING_DOCS.md` for the details.

## Security notes

* `.env` holds the SMTP password and the dashboard login: it is git-ignored, keep it that way.
* The dashboard has a glass sign-in page (`/login`, same ZEMBO theme, light/dark). Login sets a signed `HttpOnly` session cookie (12 h, or 30 days with "keep me signed in"); sessions reset when the dashboard restarts. HTTP Basic (`curl -u user:pass`) still works for scripts. Serve it over HTTPS (nginx example included; the cookie gets `Secure` when nginx sends `X-Forwarded-Proto: https`).
* The only write action is "run a test": it accepts only websites from `sites.py` (never a
  typed URL) and requires a custom `X-Zembo` header, which blocks cross-site requests.

## Handover status

**Folder layout (read this if cron was already set up from an earlier version):** the scripts now live in `cron/monitors/` (shared helpers and logos in `cron/shared/`) and the dashboard in `dashboard/`. Cron lines must point to `<install dir>/cron/monitors/<name>_monitor.py`; `.env`, `monitor.db` and `logs/` did not move. The service file now starts `dashboard/dashboard.py` (copy the service file again, see "Deploy on a server").

**What changed in the monitor scripts:** `portal_monitor.py`, `vipatra_monitor.py`, `gpi_website_monitor.py` and
`central_portal_monitor.py` are unchanged. MT-MKlick, Mirror, CUGL Customer Care, CUGL DPNG Admin and CUGL Admin (Old)
had their second test changed from page content to a login API check (same pattern as e-Notesheet/Vipatra). Central
Portal still uses the content check because its login API could not be reached when this was added. Shared code:
`monitor_db.py` gained the `manual_runs` table, WAL mode and the manual-run routing (additive, inactive when cron runs a script).

Tested (on a copy of the database, real websites, a real browser):
* a manual test for one site and for all 9, with live "Test in progress" and the result appearing without a reload;
* double click on a running site (reuses the running test), cross-site request guard, unknown site rejected;
* manual tests running at the same time as cron-style script runs: no lock errors, no lost rows;
* manual tests leave the 9 site tables untouched and send no email;
* the cron-style run still writes to the normal site table;
* the service file passes `systemd-analyze verify`.

**Not tested yet: please check on the server**
1. The systemd service has not been started on a server. If it will not start: `journalctl -u zembo-dashboard`
   (the hardening lines `ProtectSystem`/`ProtectHome` are the first suspects).
2. A real alert email: after filling in `.env`, run `python3 cron/monitors/vipatra_monitor.py --dry-run`, then one real run.
3. Cron and the dashboard must run as the same user, otherwise one of them cannot write `monitor.db`.
4. HTTPS in front of the dashboard, and the live-update stream not buffered (see the nginx snippet).

**Known limits**
* Nothing alerts anyone if the whole server or cron stops; an external heartbeat could be added later.
* Manual results are stored separately. The newest check, scheduled or manual, sets a website's current status and appears in its history squares; uptime, averages, the chart and outages count scheduled checks only.
* The first run of `monitor_db.py` on an existing database switches it to WAL mode (extra `-wal`/`-shm` files appear next to it).
