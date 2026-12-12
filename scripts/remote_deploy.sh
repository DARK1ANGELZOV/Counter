#!/usr/bin/env bash
# Runs ON THE SERVER (piped by scripts/deploy.sh):  remote_deploy.sh <release-dir> <app-dir> <release-id>
set -euo pipefail
STAGE="$1"; APP="$2"; REL="$3"
PY="$APP/.venv/bin"
RELEASES="$(dirname "$STAGE")"
SNAP="$RELEASES/rollback-$REL.tgz"
# server-owned paths: never overwritten, deleted or packed (anchored at the app root for rsync)
KEEP=(--exclude=/.env --exclude=/.venv/ --exclude=/data/ --exclude=/voice_assets/ --exclude=/media/ --exclude=/docs/results/
      --exclude=/docs/screens/ --exclude=__pycache__/ --exclude=/.mypy_cache/ --exclude=/.ruff_cache/ --exclude=/.pytest_cache/
      --exclude=/app/ui/static/prilavok-extension.zip --exclude=/app/ui/static/prilavok-extension.json)  # built on the server: make extension
TAR_KEEP=(--exclude=./.env --exclude=./.venv --exclude=./data --exclude=./voice_assets --exclude=./media --exclude=./docs/results
          --exclude=./docs/screens --exclude=__pycache__ --exclude=./.mypy_cache --exclude=./.ruff_cache --exclude=./.pytest_cache)
say() { printf '\n==> %s\n' "$*"; }

# CD (deploy/cd/prilavok-cd) sets CHECKS_AS=prilavok: code from a push is checked by the unprivileged service user,
# and dependencies are installed from wheels only, so no package build script runs as root.
CHECKS_AS="${CHECKS_AS:-}"

say "dependencies (requirements.lock)"
if ! diff -q <(grep -v '^#' "$STAGE/requirements.lock" | sort) <("$PY/pip" freeze --exclude-editable | sort) >/dev/null; then
  if [ -n "$CHECKS_AS" ]; then "$PY/pip" install -q --only-binary=:all: -r "$STAGE/requirements.lock"
  else "$PY/pip" install -q -r "$STAGE/requirements.lock"; fi
fi

say "checks in the release dir (the live app is untouched so far)"
cd "$STAGE"
checks() {
  "$PY/ruff" check app tests bench scripts
  "$PY/mypy" app
  PRILAVOK_ENV_FILE= timeout 900 "$PY/python" -m pytest -q -p no:cacheprovider
}
if [ -n "$CHECKS_AS" ]; then
  chown -R "$CHECKS_AS:$CHECKS_AS" "$STAGE"
  runuser -u "$CHECKS_AS" -- env -i PATH=/usr/bin:/bin HOME=/tmp LANG=C.UTF-8 PY="$PY" STAGE="$STAGE" bash -euo pipefail -c '
    cd "$STAGE"
    "$PY/ruff" check app tests bench scripts
    "$PY/mypy" app
    PRILAVOK_ENV_FILE= timeout 900 "$PY/python" -m pytest -q -p no:cacheprovider'
else
  checks
fi

say "pre-deploy database backup"
DB_REL="$(grep -E '^PRILAVOK_DB_PATH=' "$APP/.env" | cut -d= -f2- || true)"; DB_REL="${DB_REL:-data/prilavok.db}"
case "$DB_REL" in /*) DB_ABS="$DB_REL" ;; *) DB_ABS="$APP/$DB_REL" ;; esac
if [ -n "$CHECKS_AS" ]; then   # the database and the backup dir belong to the service user: no release code runs as root
  runuser -u "$CHECKS_AS" -- env -i PATH=/usr/bin:/bin HOME=/tmp PRILAVOK_ENV_FILE= PRILAVOK_DB_PATH="$DB_ABS" \
    bash -c "cd '$STAGE' && '$PY/python' -m scripts.backup --dir /var/backups/prilavok --tag pre-deploy"
else
  PRILAVOK_ENV_FILE= PRILAVOK_DB_PATH="$DB_ABS" "$PY/python" -m scripts.backup --dir /var/backups/prilavok --tag pre-deploy
fi

if [ -n "$CHECKS_AS" ]; then chown -R root:root "$STAGE"; fi   # the live code is root-owned, readable by the service

say "code snapshot for rollback: $SNAP"
tar czf "$SNAP" -C "$APP" "${TAR_KEEP[@]}" .

rollback() {
  say "ROLLBACK to the previous code"
  local OLD="$RELEASES/rollback-$REL"
  mkdir -p "$OLD" && tar xzf "$SNAP" -C "$OLD"
  rsync -a --delete "${KEEP[@]}" "$OLD/" "$APP/"
  systemctl restart prilavok
  exit 1
}

say "switch code"
rsync -a --delete "${KEEP[@]}" "$STAGE/" "$APP/"
systemctl daemon-reload
systemctl restart prilavok

say "wait for /readyz"
for _ in $(seq 1 30); do
  sleep 2
  if curl -fsS -o /dev/null http://127.0.0.1:18990/readyz; then
    curl -fsS http://127.0.0.1:18990/readyz; echo
    say "deployed $REL"
    ls -1dt "$RELEASES"/2*/ | tail -n +6 | xargs -r rm -rf         # keep the 5 newest release dirs
    ls -1t "$RELEASES"/rollback-*.tgz | tail -n +6 | xargs -r rm -f  # and 5 snapshots
    find "$RELEASES" -maxdepth 1 -type d -name 'rollback-*' -exec rm -rf {} +
    exit 0
  fi
done
journalctl -u prilavok -n 40 --no-pager || true
rollback
