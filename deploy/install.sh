#!/usr/bin/env bash
# One-time (idempotent) server setup, as root, from the app dir:  bash deploy/install.sh
# Creates the service user, sets permissions, installs systemd units, the backup timer and the nginx site.
# Touches only Prilavok's own files: other sites and services on the host are left alone.
set -euo pipefail
APP=/opt/prilavok
cd "$APP"

id prilavok >/dev/null 2>&1 || useradd --system --home-dir "$APP" --no-create-home --shell /usr/sbin/nologin prilavok

# code: owned by root, readable by the service; data and reports: owned by the service
mkdir -p data docs/results docs/screens voice_assets /var/backups/prilavok /opt/prilavok-releases
chown -R prilavok:prilavok data docs/results docs/screens voice_assets /var/backups/prilavok
chmod 700 /var/backups/prilavok
chmod 711 /opt/prilavok-releases               # CD checks run as the service user inside a release dir
chown root:root .env && chmod 600 .env           # read by systemd (EnvironmentFile), not by the app user

install -m 644 deploy/prilavok.service /etc/systemd/system/prilavok.service
install -m 644 deploy/prilavok-backup.service /etc/systemd/system/prilavok-backup.service
install -m 644 deploy/prilavok-backup.timer /etc/systemd/system/prilavok-backup.timer
systemctl daemon-reload
systemctl enable --now prilavok-backup.timer
systemctl enable prilavok
systemctl restart prilavok

if ! cmp -s deploy/nginx-prilavok.conf /etc/nginx/sites-available/prilavok.conf; then
  cp /etc/nginx/sites-available/prilavok.conf "/etc/nginx/sites-available/prilavok.conf.bak-$(date +%s)" 2>/dev/null || true
  install -m 644 deploy/nginx-prilavok.conf /etc/nginx/sites-available/prilavok.conf
  ln -sf /etc/nginx/sites-available/prilavok.conf /etc/nginx/sites-enabled/prilavok.conf
  nginx -t && systemctl reload nginx
fi

for _ in $(seq 1 30); do sleep 2; curl -fsS http://127.0.0.1:18990/readyz && echo && exit 0; done
journalctl -u prilavok -n 50 --no-pager
exit 1
