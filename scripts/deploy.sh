#!/usr/bin/env bash
# Deploy from a developer machine:  scripts/deploy.sh [ssh-host]   (default host alias: prilavok)
#
# 1. packs the working tree (see .deployignore) and unpacks it into a new release dir on the server;
# 2. on the server (scripts/remote_deploy.sh): dependencies, lint + types + tests IN THE RELEASE DIR,
#    pre-deploy DB backup, code snapshot for rollback, sync into /opt/prilavok, restart, wait for /readyz;
#    if the new version is not ready in 60 s, the snapshot is restored and the old version restarted.
# Nothing in data/, .env, voice_assets/ or the report dirs is ever touched.
set -euo pipefail
HOST="${1:-prilavok}"
REL="$(date -u +%Y%m%dT%H%M%SZ)"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STAGE="/opt/prilavok-releases/$REL"

cd "$ROOT"
echo "==> release $REL → $HOST:$STAGE"
tar czf - --exclude-from=.deployignore . | ssh "$HOST" "mkdir -p '$STAGE' && tar xzf - --no-same-owner -C '$STAGE'"
ssh "$HOST" "bash -s -- '$STAGE' /opt/prilavok '$REL'" < scripts/remote_deploy.sh
