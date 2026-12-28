#!/usr/bin/env bash
# Runs on the build machine: asks the AssetForge host to install this release, or to go back one.
#   send-release.sh <host>
# Reads DEPLOY_SSH_KEY, DEPLOY_KNOWN_HOSTS, TOKEN, IMAGES and ROLLBACK from the environment.
set -Eeuo pipefail
cd "$(dirname "$0")"
HOST="${1:?}"
[[ "$HOST" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "::error::Invalid host." >&2; exit 1; }
[[ -n "${DEPLOY_SSH_KEY:-}" && -n "${DEPLOY_KNOWN_HOSTS:-}" ]] || { echo "::error::DEPLOY_SSH_KEY or DEPLOY_KNOWN_HOSTS is missing." >&2; exit 1; }
if [[ "${ROLLBACK:-}" == true ]]; then REQUEST=rollback
else REQUEST="deploy $GITHUB_SHA $(cat assetforge-deploy compose.yml | sha256sum | cut -d' ' -f1) $IMAGES"; fi
WORK=$(mktemp -d)
trap 'rm -rf -- "$WORK"' EXIT
(umask 077; tr -d '\r' <<< "$DEPLOY_SSH_KEY" > "$WORK/key"; printf '%s\n' "$DEPLOY_KNOWN_HOSTS" > "$WORK/known_hosts")
printf '%s\n' "$TOKEN" | ssh -T -i "$WORK/key" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes \
  -o "UserKnownHostsFile=$WORK/known_hosts" -o ServerAliveInterval=30 "assetforge-deploy@$HOST" "$REQUEST"
