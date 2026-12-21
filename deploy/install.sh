#!/usr/bin/env bash
# Install or update Preread on an Ubuntu 24.04 server. Safe to run again.
#
#   first time:  sudo git clone https://github.com/Tiansanchuan/Preread.git /opt/preread
#                sudo bash /opt/preread/deploy/install.sh <host name> <time zone>
#   update:      sudo bash /opt/preread/deploy/update.sh   (backs up, pulls, restarts, rolls back on failure)
#   restore:     sudo systemctl stop preread
#                sudo tar -xzf <backup>.tar.gz -C /var/lib/preread
#                sudo find /var/lib/preread -name 'vocab.db-*' -delete
#                sudo chown -R preread:preread /var/lib/preread && sudo systemctl start preread
#
#   add a user:  sudo preread add-user <name> && sudo systemctl restart preread
#   block one:   sudo rm /var/lib/preread/users/<name>/data/auth.json && sudo systemctl restart preread
#
# Code: /opt/preread. Data: /var/lib/preread/{data,reading}, other users in users/<name>/{data,reading}. Backups: /var/backups/preread, daily, 14 kept.
set -euo pipefail

CODE=/opt/preread
HOME_DIR=/var/lib/preread
CONF=/etc/preread.conf
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

if [ $# -eq 2 ]; then
  [[ $1 =~ ^[A-Za-z0-9.-]+$ ]] || { echo "bad host name: $1"; exit 1; }
  [ -f "/usr/share/zoneinfo/$2" ] || { echo "unknown time zone: $2"; exit 1; }
  printf 'SITE=%s\nTZ=%s\n' "$1" "$2" > "$CONF"
elif [ ! -f "$CONF" ]; then
  echo "usage: install.sh <host name> <time zone, e.g. America/New_York>"; exit 1
fi
. "$CONF"

# A 1 GB machine needs swap: parsing an article peaks near 500 MB.
if [ -z "$(swapon --noheadings --show)" ]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -yq git python3-venv curl gnupg debian-keyring debian-archive-keyring apt-transport-https
if [ ! -f /etc/apt/sources.list.d/caddy-stable.list ]; then
  curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt -o /etc/apt/sources.list.d/caddy-stable.list
  chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -q
fi
apt-get install -yq caddy

id preread >/dev/null 2>&1 || useradd --system --home-dir "$HOME_DIR" --shell /usr/sbin/nologin preread
install -d -o preread -g preread -m 700 "$HOME_DIR" "$HOME_DIR/data" "$HOME_DIR/reading"
install -d -o preread -g preread -m 700 /var/backups/preread

[ -x "$CODE/.venv/bin/python" ] || python3 -m venv "$CODE/.venv"
"$CODE/.venv/bin/pip" install -q --no-cache-dir -r "$CODE/requirements.txt"
"$CODE/.venv/bin/python" -c 'import en_core_web_sm' 2>/dev/null || "$CODE/.venv/bin/python" -m spacy download en_core_web_sm

# Admin command: preread set-password [user] | add-user <user> | backup <dest>
cat > /usr/local/bin/preread <<EOF
#!/bin/sh
cd $CODE && exec sudo -u preread env VOCAB_HOME=$HOME_DIR TZ=$TZ $CODE/.venv/bin/python -m app.cli "\$@"
EOF
chmod 755 /usr/local/bin/preread

cat > /etc/systemd/system/preread.service <<EOF
[Unit]
Description=Preread
After=network.target
StartLimitIntervalSec=0

[Service]
User=preread
WorkingDirectory=$CODE
Environment=VOCAB_HOME=$HOME_DIR TZ=$TZ PYTHONUNBUFFERED=1
ExecStart=$CODE/.venv/bin/python -m app.cli serve --require-login --mcp $SITE
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$HOME_DIR

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/preread-backup.service <<EOF
[Unit]
Description=Back up Preread

[Service]
Type=oneshot
User=preread
WorkingDirectory=$CODE
Environment=VOCAB_HOME=$HOME_DIR TZ=$TZ
UMask=0077
ExecStart=/bin/bash $CODE/deploy/backup.sh
EOF

cat > /etc/systemd/system/preread-backup.timer <<EOF
[Unit]
Description=Back up Preread daily

[Timer]
OnCalendar=daily
Persistent=true

[Install]
WantedBy=timers.target
EOF

cat > /etc/caddy/Caddyfile <<EOF
$SITE {
	request_body {
		max_size 100MB
	}
	reverse_proxy 127.0.0.1:8765
}
EOF
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile

systemctl daemon-reload
systemctl enable -q preread caddy
systemctl enable -q --now preread-backup.timer
systemctl restart caddy

missing=0
[ -f "$HOME_DIR/data/ecdict.db" ] || { echo "TODO: copy ecdict.db to $HOME_DIR/data/"; missing=1; }
[ -f "$HOME_DIR/data/auth.json" ] || { echo "TODO: set the password with: sudo preread set-password"; missing=1; }
if [ $missing = 1 ]; then
  echo "then run this script again"; exit 0
fi
systemctl restart preread
for _ in $(seq 30); do
  if curl -fs -o /dev/null http://127.0.0.1:8765/login; then
    echo "ok: https://$SITE"; exit 0
  fi
  sleep 1
done
echo "ERROR: the app did not start; see: journalctl -u preread -n 50"; exit 1
