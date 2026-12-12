#!/usr/bin/env bash
# One-time (idempotent) CD setup, as root, from a checked-out release or /opt/prilavok:  bash deploy/cd/install-cd.sh
# Re-run it after changing deploy/cd/* or scripts/remote_deploy.sh: CD never updates its own root-owned scripts.
#
# Creates the `deployer` user (no password, no shell access: its only SSH key has a forced command), the sudo rule
# for /usr/local/sbin/prilavok-cd and, on first run, the deploy key pair. The private key goes to the GitHub secret
# DEPLOY_SSH_KEY and is then deleted from the server (see docs/DEPLOY.md).
set -euo pipefail
SRC="$(cd "$(dirname "$0")/../.." && pwd)"

id deployer >/dev/null 2>&1 || useradd --create-home --shell /bin/bash deployer
passwd -l deployer >/dev/null

install -d -m 755 /usr/local/lib/prilavok-cd
install -m 755 -o root -g root "$SRC/scripts/remote_deploy.sh" /usr/local/lib/prilavok-cd/remote_deploy.sh
install -m 755 -o root -g root "$SRC/deploy/cd/prilavok-cd" /usr/local/sbin/prilavok-cd
install -m 755 -o root -g root "$SRC/deploy/cd/prilavok-cd-ssh" /usr/local/sbin/prilavok-cd-ssh

rule='deployer ALL=(root) NOPASSWD: /usr/local/sbin/prilavok-cd deploy *, /usr/local/sbin/prilavok-cd status'
printf '%s\nDefaults:deployer !requiretty\n' "$rule" > /etc/sudoers.d/prilavok-cd.tmp
visudo -cf /etc/sudoers.d/prilavok-cd.tmp >/dev/null
install -m 440 /etc/sudoers.d/prilavok-cd.tmp /etc/sudoers.d/prilavok-cd && rm -f /etc/sudoers.d/prilavok-cd.tmp

mkdir -p /opt/prilavok-releases && chmod 711 /opt/prilavok-releases

H=/home/deployer
install -d -m 700 -o deployer -g deployer "$H/.ssh"
if [ ! -s "$H/.ssh/authorized_keys" ]; then
  K=/root/prilavok-deploy-key
  [ -f "$K" ] || ssh-keygen -q -t ed25519 -N "" -C "github-actions-prilavok-cd" -f "$K"
  opts='command="/usr/local/sbin/prilavok-cd-ssh",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty'
  echo "$opts $(cat "$K.pub")" > "$H/.ssh/authorized_keys"
  echo "new deploy key: put $K into the GitHub secret DEPLOY_SSH_KEY, then delete $K"
fi
chown deployer:deployer "$H/.ssh/authorized_keys"; chmod 600 "$H/.ssh/authorized_keys"
echo "CD installed"
