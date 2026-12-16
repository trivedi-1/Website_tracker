# ZEMBO by Triazine Software: website monitoring

Monitors 9 websites with a two-step check, emails the result, stores every check in SQLite,
and shows everything on a login-protected dashboard. Python 3 standard library only: there is
nothing to `pip install`.

Four independent parts share one codebase and one database file (`monitor.db`):

| Part | What it is | How it runs |
|---|---|---|
| **Cron monitoring** | The 9 `cron/monitors/*_monitor.py` scripts: Test 1 (homepage HTTP 200) + Test 2 (login API or page content), one retry each, email, save a row. | `cron`, scheduled by the server admin (see Scheduling) |
| **Dashboard service** | `dashboard/dashboard.py` serves the web app (`dashboard/web/`) and a JSON API. Read-only on monitoring data. | `systemd` service, always on (`deploy/zembo-dashboard.service`) |
| **Automatic tests** | **Scheduled test** (every day at 09:00, 15:00 and 21:00 IST, editable) and **Random test** (N tests at random times in every Y hours, editable). Each round tests all 9 websites with the same scripts, then emails each website's recipients. Recipients are managed on the **Email recipients** page. | Runs **inside the dashboard service** (a background thread): no cron needed |
| **Manual testing** | "Run test now" / "Test all websites" in the dashboard. Runs the **same scripts** on demand and shows live progress and the result. | Started by the dashboard, one short-lived process per test (`dashboard/manual_tests.py`) |

They are independent: stopping the dashboard does not stop cron or its emails (but it does pause the automatic tests, which live in the dashboard); a manual test
never sends an email, never adds a row to the cron history (the dashboard still counts it in uptime and averages, not in outages), and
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

**Time zone (recommended, once):** `sudo timedatectl set-timezone Asia/Kolkata`. The database, the logs and cron use the machine's clock, so IST keeps them readable for the team. The dashboard also works on a UTC server: it reads the server's UTC offset and shows every time in each person's own time zone; only the data explorer table shows the stored server time, and says so under its title when that differs from the browser.

**Before you commit new work** (if you copy this tree by git): the dashboard imports `dashboard/autotests.py`, `dashboard/notify.py` and `dashboard/mail_drafts.py`. They are new files, so they must be added (`git add`), otherwise the service stops at start with `ModuleNotFoundError`.

**Deploying later changes** (nothing else is needed):

```bash
cd ~/webautomation && git pull && sudo systemctl restart zembo-dashboard
```

Cron needs no restart: it runs the scripts from the same folder, so it uses the new code on its next run.
`.env`, `monitor.db` and `logs/` are git-ignored, so a pull never touches them. Run `git pull` as the
user the service runs as. If `git pull` ever changes `deploy/zembo-dashboard.service`, copy it again
(same `sed ... | sudo tee` line) and run `sudo systemctl daemon-reload`.

The service cannot change its own code or `.env`. To confirm that on a server (should print `read-only`):

```bash
sudo nsenter -t "$(systemctl show -p MainPID --value zembo-dashboard)" -m test -w "$PWD/dashboard" && echo writable || echo read-only
```

Remove the service: `sudo systemctl disable --now zembo-dashboard && sudo rm /etc/systemd/system/zembo-dashboard.service`
(code, `.env` and data are kept).

Put HTTPS in front of the dashboard (it uses a password login). It listens on `127.0.0.1` unless
`DASHBOARD_HOST` says otherwise, so nothing on the network reaches it without a proxy. With nginx, the live-update stream needs buffering switched off, otherwise results
only appear when the stream closes:

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;      # the real visitor: failed-login lockout is per visitor
    proxy_read_timeout 300s;                            # "Add website" answers after its two tests, which can take minutes
    proxy_set_header X-Forwarded-Proto $scheme;         # makes the session cookie Secure over HTTPS
}
location = /api/events {            # live updates (Server-Sent Events)
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
    proxy_read_timeout 1h;
}
```

Requirements: `python3` (developed and tested on 3.12; a scan found no syntax or library call newer than Python 3.8 and the SQL needs SQLite 3.7+, but it has only been run on 3.12), `systemd`, and `cron` for the monitor scripts (optional if you use the automatic tests in the dashboard). Outgoing HTTPS to the
monitored sites and SMTP access for the emails.

## Scheduling (for the server admin)

**Either** use the dashboard's Scheduled and Random tests (no cron lines), **or** schedule the scripts with cron as below. Do not do both: every website would be tested twice.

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
python3 dashboard/dashboard.py             # dashboard on http://127.0.0.1:8080 (needs .env login)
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
* Limits (in `.env`): `MANUAL_PARALLEL` (2), `MANUAL_TIMEOUT` (120 s, raised by itself when `TIMEOUT` needs longer), `MANUAL_KEEP_DAYS` (90).
* One test per website at a time: pressing again while one is running just shows that one.

See `docs/MONITORING_DOCS.md` for the details.

## Activity (history of actions)

**Activity** lists what was done on the dashboard, newest first: tests run (with their result), websites added or
removed (with the address), testing switched on or off, changes to Scheduled / Random test and to email recipients,
CSV downloads, sign-ins, sign-outs and failed sign-ins. Each line has the time, the user, the IP address and what changed.
Filter by kind, date or text, or download it as CSV. Tests started by the scheduler or cron are not user actions; they
stay on their own pages.

* Saved in the `activity_log` table of `monitor.db`; kept for `ACTIVITY_KEEP_DAYS` (365). Passwords are never saved.
* Give each person their own login (Users, below): people who share one look the same here, except for the IP address.
* Manual tests and added websites saved before this page existed are copied in once at the first start, without an IP.

## Users (admin and normal users)

The login in `.env` is the **admin**. The admin sees a **Users** button next to Sign out, to add people, set a new
password or remove them.

| | Admin | User |
|---|---|---|
| See every page, run tests, add or remove websites, switch a website's testing on or off | yes | yes |
| Change Random test, Scheduled test, Email recipients | yes | view only |
| Manage users | yes | no |

* Passwords need 10 characters and are stored only as a scrypt hash, in the `dashboard_users` table of `monitor.db`.
* Removing a user or setting a new password ends that user's open sessions at once. No email is sent to new users.

## Adding a website from the dashboard

Open **Add website**, paste the address and press **Test and add website**. It gets the same two tests as the built-in ones and then appears under Site pages, in the overview, the data explorer, manual, scheduled and random tests and Email recipients (ticked for every recipient).

- **Test 1:** the homepage returns HTTP 200.
- **Test 2:** the page still contains the expected text (its title, unless you type another). For a website with a login, give the login API address and the text it replies with: a made-up email and password are sent to it (as JSON: `email`, `username`, `password`).
- A website that gives no reply is not added unless you press **Add it anyway**.
- **Remove** takes an added website off the dashboard. Its saved results stay in `monitor.db`.
- Private and internal addresses are refused. To monitor an intranet website, set `ALLOW_PRIVATE_SITES=true` in `.env`.
- **Cron:** to test added websites from cron too, add one line: `python3 <install dir>/cron/monitors/custom_monitor.py`

Restart the dashboard once after updating to this version.

## Switching a website's testing off

Each site page has a **Testing on/off** switch. While it is off, that website is skipped by manual, scheduled,
random and cron checks, no email is sent for it, and it shows as "Testing off" without counting as online or down.
Its history is kept. Switch it back on to test it again. Restart the dashboard once after updating to this version.

## Automatic tests (Scheduled, Random) and Email recipients
Three pages in the top bar of the dashboard:

* **Scheduled test** (`#/scheduled`): three daily slots (Morning 09:00, Afternoon 15:00, Night 21:00 IST). Change a time, switch a slot on or off, or switch the whole schedule off, then **Save schedule**. **Reset** fills the defaults back in. The page shows the scheduler status, the next execution, the last execution and the history; open a history row to see each website's result and whether its email was sent.
* **Random test** (`#/random`): switch on, then choose "N tests in every Y hours". Y-hour windows run back to back; N random times are drawn in each window (at least 60 s apart). Saving new settings re-plans from now; finished history is kept. Off means nothing is planned.
* **Email recipients** (`#/admin/email`): add or remove addresses, switch an address on or off, and tick which websites (the clients) each address is emailed about. A website nobody is ticked for is tested but sends no email. The first start imports `MAIL_TO` from `.env` once as the default recipient for all 9 websites. Emails use the `.env` SMTP account. In the website grid the website names stay pinned on the left while you scroll sideways to the other recipients (organisation headings too), and the grid keeps its scroll position and keyboard focus when you tick a box.

How a round works: it tests the 9 websites (3 at a time) with the **same** `cron/monitors/*_monitor.py` scripts, passing `--email` and that website's recipients, so each website gets its own email and the result is saved in its normal table (it counts in uptime, like a cron row). A manual test never sends an email. Each round and each website's result are kept in `auto_rounds` and `auto_runs`; the settings, plan and recipients in `auto_settings`, `random_plan`, `notify_recipients` and `notify_map`.

Safety: a slot or random time is claimed in the database before it runs (`UNIQUE(kind, slot, planned_for)`), so it can never run twice, even after a restart. A round never overlaps another of the same kind (the second is recorded as *Skipped*), and a website that is already being tested is skipped. If the service was stopped and a test is more than `AUTO_GRACE_MIN` minutes late it is recorded as *Missed* and not run; a round cut off by a restart is marked *Interrupted* and is not repeated. **Do not also schedule the 9 scripts with cron**, or every website is tested twice.

## Mail draft (switched off)
The hand-written mail page is switched off (`MAIL_DRAFT_ENABLED=false`, the default); its code and stored data are kept and `MAIL_DRAFT_ENABLED=true` brings it back. On a site's page, **Draft mail** opens `#/mail/<site>`: a form (recipients, subject, a message to the reader, headline, summary) beside a live preview of the status email built from the site's latest check. Recipients can be saved per website (**Save for this site**); **Send mail** (click twice within 8 seconds to confirm) sends over the same SMTP settings as the monitor scripts and is recorded under "Sent from the dashboard". Hand-sent mails are stored in the `mail_recipients` and `mail_log` tables and never count in uptime. The scheduled emails from the 9 scripts are unchanged.

## Backups
`monitor.db` is the only copy of the check history, the test history and the email recipients. Once a day (first look after 03:00 server time) the dashboard saves a verified copy to `backups/monitor-YYYY-MM-DD.db` (next to `monitor.db`, folder mode 700, files 600) and keeps the newest 7. Settings in `.env`: `BACKUP_KEEP` (default 7, `0` = off), `BACKUP_HOUR` (default 3), `BACKUP_DIR`. The copy is made with SQLite's own backup call, so it is consistent while checks are being written. The folder is git-ignored. For safety against disk loss, also copy `backups/` to another machine now and then.

**Restore:** stop the service, copy the wanted `backups/monitor-YYYY-MM-DD.db` over `monitor.db`, delete `monitor.db-wal` and `monitor.db-shm` if they exist, start the service.

## Automated tests
`tests/` holds 76 tests (Python standard library only). They use a throwaway database in a temporary folder and a fake website on this machine, so they never touch the real `monitor.db`, `.env`, logs or a running dashboard, and send no email. From the project root:

```
python3 -m unittest discover -s tests          # about 90 s (most of it is the "site that never finishes" cases)
python3 -m unittest discover -s tests -v       # list every test
```

They cover: the scheduler (a slot runs exactly once, "missed", restart recovery, the random plan), recipient rules, the daily backup, sign-in/session/sign-out, the lock-out after wrong passwords, security headers (no inline scripts), the connection cap, search escaping, and **all 9 monitor scripts** (healthy site = online, error page = offline, a site that trickles data forever is stopped). Run them after any change, and before deploying.

## Security notes

* `.env` holds the SMTP password and the dashboard login: it is git-ignored, keep it that way.
* The dashboard has a glass sign-in page (`/login`, same ZEMBO theme, light/dark). Login sets a signed `HttpOnly` session cookie (12 h, or 30 days with "keep me signed in"); sessions reset when the dashboard restarts, and **Sign out ends the session on the server too**, so a copied cookie stops working at once. HTTP Basic (`curl -u user:pass`) still works for scripts. Serve it over HTTPS (nginx example included; the cookie gets `Secure` when nginx sends `X-Forwarded-Proto: https`).
* Signed-in users can run tests, add or remove websites and switch testing on or off. Automatic-test settings, email recipients and users can be changed by the admin only; the server refuses it for anybody else (`ADMIN_ONLY` in `dashboard.py`). Tests accept only websites from `sites.py` (never a typed URL), and every change requires a custom `X-Zembo` header, which blocks cross-site requests.
* Wrong passwords: 5 failures from one visitor within 5 minutes block that visitor for 5 minutes. The block never affects someone who is already signed in. From all visitors together, 50 wrong passwords within an hour pause new sign-ins for 5 minutes (signed-in people, and a sign-in from the server itself, are not affected). Behind nginx the visitor is identified by the `X-Forwarded-For` header (the example above sets it); the dashboard only trusts that header when the request comes from the same machine.
* Every page is sent with `X-Frame-Options`, `Content-Security-Policy` (only this server's own scripts, styles and images; inline scripts are blocked entirely, so the theme code lives in `theme.js`), `Referrer-Policy: no-referrer` and `nosniff`; over HTTPS also `Strict-Transport-Security`. The Python version is not announced. A connection that sends nothing for 30 s is dropped, and at most 60 live-update streams are open at once.
* At most `DASHBOARD_MAX_CONN` (default 200) connections are served at once; more get a quick `503 Service Unavailable` instead of exhausting the server's threads. Tests started by the dashboard do not inherit the dashboard login settings (they never need them).
* CSV downloads prefix any cell starting with `=`, `+`, `-` or `@` with `'`, so text sent by a monitored website cannot run as a spreadsheet formula.
* At startup the dashboard warns (it still starts) if `DASHBOARD_PASSWORD` is shorter than 10 characters or a well-known value. `monitor.db` lists the email recipients: the database, logs and backups are created readable by their owner only, so cron and the dashboard must run as the same user. To keep no readable password in `.env`, use `DASHBOARD_PASSWORD_HASH` (make it with `python3 dashboard/dashboard.py --hash-password`).

## Handover status

**Folder layout (read this if cron was already set up from an earlier version):** the scripts now live in `cron/monitors/` (shared helpers and logos in `cron/shared/`) and the dashboard in `dashboard/`. Cron lines must point to `<install dir>/cron/monitors/<name>_monitor.py`; `.env`, `monitor.db` and `logs/` did not move. The service file now starts `dashboard/dashboard.py` (copy the service file again, see "Deploy on a server").

**Latest change to all 9 monitor scripts:** every network check now also has an overall time limit of 2 x `TIMEOUT` (`cron/shared/deadline.py`). Before, `TIMEOUT` only limited each single wait, so a website that sent its reply one byte at a time could keep a script running forever (checked: the old script was still running after 45 s, the new one stops after 13 s and reports OFFLINE). Nothing else in their logic changed.

**Earlier change to the monitor scripts:** `portal_monitor.py`, `vipatra_monitor.py`, `gpi_website_monitor.py` and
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
* Time zones: the database stores the server's local clock. Every page reads it using the server's UTC offset (sent in the `X-Server-UTC-Offset` header), so "ago" and the times are right even with a UTC server and people in IST (checked). The Scheduled test, Random test and Email recipients pages always show India time. The data explorer shows the stored values as they are and says "times are server time (UTC+00:00)" when the server's clock differs from the browser's. Only a change of daylight-saving time between a row and now could shift an old row by an hour; India and UTC have none.
* Nothing on this server can tell you that the server itself is down. Point any outside uptime service at `https://<your dashboard>/healthz` (no login): it answers `200 {"ok": true}`, or `503` when the database cannot be read or the automatic-test scheduler has stopped.
* Manual results are stored separately. The newest check, scheduled or manual, sets a website's current status and appears in its history squares; uptime, averages and the chart count both, outages are built from scheduled checks only.
* The first run of `monitor_db.py` on an existing database switches it to WAL mode (extra `-wal`/`-shm` files appear next to it).
