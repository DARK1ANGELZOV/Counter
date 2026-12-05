#!/usr/bin/env bash
# Deploy from a developer machine:  scripts/deploy.sh [ssh-host]   (default host alias: prilavok)
#
# 1. packs the working tree (see .deployignore) and unpacks it into a new release dir on the server;
# 2. on the server (scripts/remote_deploy.sh): dependencies, lint + types + tests IN THE RELEASE DIR,
#    pre-deploy DB backup, code snapshot for rollback, sync into /opt/prilavok, restart, wait for /readyz;
#    if the new version is not ready in 60 s, the snapshot is restored and the old version restarted.
# Nothing in data/, .env, voice_assets/ or the report dirs is ever touched.
# Only committed code is deployed, and after a successful deploy the commit is pushed to GitHub,
# so production and the repository never diverge (ALLOW_DIRTY=1 overrides the check for emergencies).
set -euo pipefail
HOST="${1:-prilavok}"
REL="$(date -u +%Y%m%dT%H%M%SZ)"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STAGE="/opt/prilavok-releases/$REL"

cd "$ROOT"
if [ -d .git ] && [ -n "$(git status --porcelain)" ] && [ "${ALLOW_DIRTY:-0}" != 1 ]; then
  echo "есть незакоммиченные изменения: сначала git commit (или ALLOW_DIRTY=1 для аварийной выкатки)" >&2
  git status --short >&2
  exit 1
fi
SHA="$(git rev-parse --short HEAD 2>/dev/null || echo nogit)"
echo "==> release $REL ($SHA) → $HOST:$STAGE"
tar czf - --exclude-from=.deployignore . | ssh "$HOST" "mkdir -p '$STAGE' && tar xzf - --no-same-owner -C '$STAGE'"
ssh "$HOST" "bash -s -- '$STAGE' /opt/prilavok '$REL'" < scripts/remote_deploy.sh
if [ -d .git ]; then
  echo "==> push $SHA to GitHub"
  git push origin HEAD
fi
