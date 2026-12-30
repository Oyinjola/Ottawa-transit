#!/usr/bin/env bash
# Installs or updates the website sender. Does not touch or restart the collector.
set -euo pipefail

APP=/opt/ottawa-transit
SETTINGS=/etc/ottawa-transit-app.env

if [ "$(id -u)" -ne 0 ]; then echo "Run this with sudo."; exit 1; fi
if ! id transit >/dev/null 2>&1; then echo "Install the collector first."; exit 1; fi

id transit-app >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin transit-app
if [ ! -f "$SETTINGS" ]; then
    (umask 077; printf '# The website address, for example https://ottawa-live-buses.NAME.workers.dev\nAPP_URL=\n# Must match the UPLOAD_TOKEN secret in Cloudflare\nUPLOAD_TOKEN=%s\n' \
        "$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')" > "$SETTINGS")
fi
chown root:root "$SETTINGS"
chmod 600 "$SETTINGS"

if ! grep -qE '^APP_URL=https://.+' "$SETTINGS"; then
    echo "Almost there. Add the website address after APP_URL= in this file, then run this again:"
    echo "  sudo nano $SETTINGS"
    exit 1
fi

install -m 644 "$APP/deploy/app/ottawa-transit-app.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable ottawa-transit-app.service
systemctl restart ottawa-transit-app.service
echo "Running. Wait a minute, then check it with:"
echo "  sudo journalctl -u ottawa-transit-app -n 10"
