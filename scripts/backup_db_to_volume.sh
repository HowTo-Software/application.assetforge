#!/usr/bin/env bash
# Database-only backup of a standalone AssetForge node into a Docker volume (for example a NAS share, see docs/en/08-operations.md).
#   ./scripts/backup_db_to_volume.sh [volume] [keep]       defaults: $ASSETFORGE_BACKUP_VOLUME or assetforge-nas-backups, 30
# Writes db/assetforge-<date-time>.dump (+ .sha256) in the volume. Only a dump that pg_dump finished and that pg_restore reads back
# completely replaces the temporary name; otherwise nothing is rotated. Keeps the newest <keep> dumps. Meant for cron.
set -euo pipefail
vol="${1:-${ASSETFORGE_BACKUP_VOLUME:-assetforge-nas-backups}}"; keep="${2:-30}"
[[ "$keep" =~ ^[0-9]+$ ]] && (( keep > 0 )) || { echo "keep must be a positive number" >&2; exit 2; }
pg=$(docker ps -q -f label=com.docker.compose.project=assetforge -f label=com.docker.compose.service=postgres | head -1)
[[ -n "$pg" ]] || { echo "the postgres container of project 'assetforge' is not running" >&2; exit 1; }
docker volume inspect "$vol" >/dev/null
img=$(docker inspect -f '{{.Config.Image}}' "$pg")   # same pg_restore version as the server
stamp=$(date +%Y%m%d-%H%M%S); f="assetforge-${stamp}.dump"
fin() { docker run --rm --network none -v "${vol}:/backup" -e F="$f" -e KEEP="$keep" --entrypoint sh "$img" -c "$1"; }
set +e
docker exec "$pg" pg_dump -U assetforge -d assetforge --format=custom \
  | docker run --rm -i --network none -v "${vol}:/backup" -e F="$f" --entrypoint sh "$img" -c 'set -e; mkdir -p /backup/db; cat > "/backup/db/.$F.part"'
st=("${PIPESTATUS[@]}"); set -e
if [[ "${st[0]}" != 0 || "${st[1]}" != 0 ]]; then
  fin 'rm -f "/backup/db/.$F.part"'; echo "pg_dump failed (exit ${st[*]}); older backups kept" >&2; exit 1
fi
fin '
  set -e; cd /backup/db
  pg_restore -f /dev/null ".$F.part" || { rm -f ".$F.part"; echo "the dump does not read back completely; older backups kept" >&2; exit 1; }
  mv ".$F.part" "$F"; sha256sum "$F" > "$F.sha256"
  ls -1t assetforge-*.dump | tail -n +$((KEEP + 1)) | while read -r old; do rm -f "$old" "$old.sha256"; done
  echo "backup: $(ls -l "$F")"'
