#!/usr/bin/env bash
# Installs or updates the collector on Ubuntu. Safe to run again at any time.
set -euo pipefail

APP=/opt/ottawa-transit
DATA=/var/lib/ottawa-transit

if [ "$(id -u)" -ne 0 ]; then echo "Run this with sudo."; exit 1; fi
if [ "$(realpath "$(dirname "$0")/..")" != "$APP" ]; then
    echo "The project must be in $APP"; exit 1
fi

echo "Installing system packages..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q python3 rclone tzdata

# The collector runs as its own user, which cannot log in or change the code.
id transit >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin transit
install -d -o transit -g transit -m 750 "$DATA"
[ -f "$APP/.env" ] || cp "$APP/.env.example" "$APP/.env"
chown root:transit "$APP/.env"
chmod 640 "$APP/.env"

# A short command for you: transit status
cat > /usr/local/bin/transit <<EOF
#!/bin/sh
cd $APP && exec sudo -u transit env DATA_DIR=$DATA PYTHONDONTWRITEBYTECODE=1 python3 -m collector "\$@"
EOF
chmod 755 /usr/local/bin/transit

if ! transit check; then
    echo
    echo "Fill in the MISSING settings:  sudo nano $APP/.env"
    echo "Then run this script again."
    exit 1
fi

install -m 644 "$APP"/deploy/systemd/* /etc/systemd/system/
install -d /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=500M\n' > /etc/systemd/journald.conf.d/ottawa-transit.conf
systemctl daemon-reload
systemctl restart systemd-journald
systemctl enable ottawa-transit.service
systemctl restart ottawa-transit.service
systemctl enable --now ottawa-transit-backup.timer ottawa-transit-heartbeat.timer
echo
echo "Installed and running. Wait two minutes, then run:  transit status"
