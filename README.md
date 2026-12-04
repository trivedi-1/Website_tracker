# Site status checker

Checks a URL (default https://e-notesheet.aavantikagas.com/) and emails the result (UP/DOWN) every run. Python 3 standard library only.

## Setup
```bash
cp config.env.example config.env   # then fill in SMTP_USER, SMTP_PASSWORD, MAIL_TO
chmod 600 config.env
```

## Run
```bash
python3 check_site.py --dry-run    # check + print email, don't send
python3 check_site.py              # check + send email
python3 check_site.py --no-email   # check only (overrides EMAIL_ENABLED)
python3 check_site.py --email      # force send even if EMAIL_ENABLED=false
```
Set `EMAIL_ENABLED=false` in config.env to turn emails off.

Exit code: 0 = UP (HTTP 200), 1 = DOWN, 2 = email failed.

Logs go to the console and `logs/check_site.log` (rotated at 1 MB, 5 backups). Set `LOG_FILE` / `LOG_LEVEL` (DEBUG for full detail) in config.env.

## Schedule (every 30 min)
`crontab -e`, add:
```
*/30 * * * * /usr/bin/python3 /home/umang/Desktop/projects/webautomation/check_site.py > /dev/null 2>&1
```
