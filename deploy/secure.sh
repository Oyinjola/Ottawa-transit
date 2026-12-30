#!/usr/bin/env bash
# Allows SSH keys only, blocks all incoming traffic except SSH, and turns on
# automatic security updates. Refuses to run until you have logged in with a key.
set -euo pipefail

LOGIN=${SUDO_USER:-}
SSHD_RULES=/etc/ssh/sshd_config.d/00-ottawa-transit.conf

if [ "$(id -u)" -ne 0 ] || [ -z "$LOGIN" ] || [ "$LOGIN" = root ]; then
    echo "Log in as your normal user and run this with sudo."; exit 1
fi
KEYS="$(getent passwd "$LOGIN" | cut -d: -f6)/.ssh/authorized_keys"
if ! grep -qE '^(ssh-|ecdsa-|sk-)' "$KEYS" 2>/dev/null; then
    echo "No SSH key found for $LOGIN. Nothing was changed."; exit 1
fi
if ! journalctl -t sshd --no-pager | grep "Accepted publickey for $LOGIN " >/dev/null; then
    echo "You have not logged in with your key yet. Nothing was changed."; exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q ufw unattended-upgrades

# The first file read wins, so 00- overrides the server's default settings.
cat > "$SSHD_RULES" <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
PermitRootLogin no
EOF
mkdir -p /run/sshd
if ! sshd -t || ! sshd -T | grep -x 'passwordauthentication no' >/dev/null; then
    rm -f "$SSHD_RULES"
    echo "The SSH settings did not take effect, so they were undone."; exit 1
fi

ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw --force enable
systemctl reload-or-restart ssh

cat > /etc/apt/apt.conf.d/52ottawa-transit <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "09:30";
EOF

echo
echo "Done. KEEP THIS WINDOW OPEN and check that a second window can still log in."
