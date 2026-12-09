#!/usr/bin/env bash
# ZEMBO installer: sets up the dashboard service on a Linux server. Scheduling the 9 monitor
# scripts (cron) is NOT done here: the server admin does that separately.
# Safe to run again (idempotent): it never overwrites an existing .env or touches monitor.db data.
#
#   sudo ./deploy/install.sh                       # install into /opt/zembo, run as the user who typed sudo
#   sudo APP_DIR=/srv/zembo APP_USER=name ./deploy/install.sh   # "name" must already exist
#   sudo ./deploy/install.sh --uninstall           # remove the service (keeps code, .env, data)
#
# What it does:
#   1. copies the code to APP_DIR (no new user account is created)
#   2. creates .env from .env.example on first install (YOU must then edit it)
#   3. creates/upgrades monitor.db (python3 cron/shared/monitor_db.py)
#   4. installs the systemd service  zembo-dashboard   (always on, auto-restart)
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/zembo}"
APP_USER="${APP_USER:-${SUDO_USER:-root}}"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

[ "$(id -u)" -eq 0 ] || { echo "Run as root: sudo $0" >&2; exit 1; }
command -v systemctl >/dev/null || { echo "systemd is required." >&2; exit 1; }
command -v python3 >/dev/null || { echo "python3 is required." >&2; exit 1; }

if [ "${1:-}" = "--uninstall" ]; then
  systemctl disable --now zembo-dashboard 2>/dev/null || true
  rm -f /etc/systemd/system/zembo-dashboard.service
  systemctl daemon-reload
  echo "Removed the dashboard service. Code, .env and monitor.db in $APP_DIR were kept."
  exit 0
fi

# 1. code (runs as an existing account; none is created)
id "$APP_USER" >/dev/null 2>&1 || { echo "User '$APP_USER' does not exist." >&2; exit 1; }
echo ">> Dashboard will run as user: $APP_USER"
mkdir -p "$APP_DIR"
if [ "$SRC" != "$APP_DIR" ]; then
  # .env, monitor.db and logs/ are runtime data: never copied over, never deleted
  tar -C "$SRC" --exclude=.git --exclude=.claude --exclude=.agents --exclude=.impeccable \
      --exclude=__pycache__ --exclude=.env --exclude='*.db' --exclude='*.db-*' --exclude=logs -cf - . | tar -C "$APP_DIR" -xf -
fi
mkdir -p "$APP_DIR/logs"

# 2. config (first install only)
if [ ! -f "$APP_DIR/.env" ]; then
  cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  echo ">> Created $APP_DIR/.env from the example. EDIT IT before starting (SMTP, recipients, dashboard login)."
fi
chmod 600 "$APP_DIR/.env"
chown -R "$APP_USER": "$APP_DIR"

# 3. database (creates the file/tables, or upgrades an existing one without losing rows)
sudo -u "$APP_USER" env MONITOR_DB="${MONITOR_DB:-$APP_DIR/monitor.db}" python3 "$APP_DIR/cron/shared/monitor_db.py" >/dev/null
echo ">> Database ready: $APP_DIR/monitor.db"

# 4. service, with the paths filled in
sed -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@APP_USER@|$APP_USER|g" "$SRC/deploy/zembo-dashboard.service" \
    > /etc/systemd/system/zembo-dashboard.service
systemctl daemon-reload
systemctl enable zembo-dashboard >/dev/null

if grep -q '^DASHBOARD_PASSWORD=.\+' "$APP_DIR/.env" && ! grep -q 'change-me' "$APP_DIR/.env"; then
  systemctl restart zembo-dashboard
  echo ">> Dashboard service started:  systemctl status zembo-dashboard"
else
  echo ">> Dashboard NOT started yet: set DASHBOARD_USER / DASHBOARD_PASSWORD in $APP_DIR/.env, then:"
  echo "     sudo systemctl start zembo-dashboard"
fi
echo ">> Scheduling is separate: run each *_monitor.py from the crontab of $APP_USER (see README.md, \"Scheduling\")."
echo ">> Check:  sudo -u $APP_USER python3 $APP_DIR/cron/monitors/vipatra_monitor.py --dry-run"
