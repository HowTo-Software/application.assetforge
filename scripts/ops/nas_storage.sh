#!/usr/bin/env bash
# Moves the live AssetForge assets of a running single-node install onto an SMB/CIFS share and sets up nightly database backups
# into the same share. Runs as a user in the docker group on the AssetForge host.
#   bash scripts/ops/nas_storage.sh plan|apply //<nas>/<share>/<folder> [credentials-file] [overrides-dir]
# credentials-file: "username=..." and "password=..." lines (optional "domain="; DOMAIN\user and user@domain also work) (default /tmp/af_nas; shredded after use). The password stays only
# in the Docker volume options and must not contain ",". overrides-dir (default ~/assetforge-phase3) receives nas.override.yml.
#
# apply:
#   1. creates <folder>/assets and <folder>/backups on the share and the Docker volumes assetforge-nas-assets (uid 10001, the
#      API user) and assetforge-nas-backups;
#   2. stops only the API, copies its current assets volume into the NAS volume and compares file count and bytes;
#   3. recreates only the API with the compose files it was started with plus nas.override.yml, and waits for it to be healthy.
#      Any failure puts the API back on the local volume, which is never changed (remove it yourself once you are happy);
#   4. installs ~/bin/assetforge-db-backup.sh (scripts/backup_db_to_volume.sh), runs it once and adds a 03:15 cron entry.
set -euo pipefail
MODE=${1:-plan}; UNC=${2:?usage: nas_storage.sh plan|apply //nas/share/folder [credentials-file] [overrides-dir]}
CRED=${3:-/tmp/af_nas}; OVR=${4:-$HOME/assetforge-phase3}
HERE=$(cd "$(dirname "$0")/../.." && pwd)
API=assetforge-api-1; NAS_ASSETS=assetforge-nas-assets; NAS_BACKUPS=assetforge-nas-backups; IMG=alpine:3.20
[[ "$UNC" =~ ^//([^/]+)/([^/]+)/(.+[^/])$ ]] || { echo "expected //nas/share/folder, got $UNC" >&2; exit 2; }
HOST=${BASH_REMATCH[1]}; SHARE_ROOT="//${BASH_REMATCH[1]}/${BASH_REMATCH[2]}"; SUB=${BASH_REMATCH[3]}
say() { echo "== $*"; }

label() { docker inspect -f "{{index .Config.Labels \"com.docker.compose.$1\"}}" "$API"; }
docker inspect "$API" >/dev/null 2>&1 || { echo "$API is not there" >&2; exit 1; }
fix() { local p=$1; [[ -e "$p" ]] || p=${p/#\/home\/afforge/\/home\/$(id -un)}; echo "$p"; }   # paths from before retire_user.sh
wd=$(fix "$(label project.working_dir)"); envf=$(fix "$(label project.environment_file | cut -d, -f1)")
files=(); IFS=, read -r -a cf <<< "$(label project.config_files)"; for f in "${cf[@]}"; do files+=(-f "$(fix "$f")"); done
files_nas=("${files[@]}"); [[ " ${files[*]} " == *" $OVR/nas.override.yml "* ]] || files_nas+=(-f "$OVR/nas.override.yml")
C=(docker compose -p assetforge --project-directory "$wd" ${envf:+--env-file "$envf"})
cur=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data/storage"}}{{.Name}}{{end}}{{end}}' "$API")
say "API assets volume now: ${cur:-?}   share: $SHARE_ROOT, folder $SUB"
say "compose files: ${files[*]}"
if [[ "$cur" != "$NAS_ASSETS" ]]; then
  docker run --rm -v "$cur:/a:ro" "$IMG" sh -c 'echo "== to copy: $(find /a -type f | wc -l) files, $(du -sh /a | cut -f1) (the API is down while it copies)"'
fi
"${C[@]}" "${files[@]}" -f "$HERE/deployment/docker-compose.nas.yml" config -q && say "compose with the NAS override: OK"
[[ "$MODE" == apply ]] || { say "plan only; nothing changed"; exit 0; }

# ---------------------------------------------------------------- apply
[[ -f "$CRED" ]] || { echo "no credentials file $CRED" >&2; exit 1; }
user=$(sed -n 's/^username=//p' "$CRED" | tr -d '\r'); pass=$(sed -n 's/^password=//p' "$CRED" | tr -d '\r')
domain=$(sed -n 's/^domain=//p' "$CRED" | tr -d '\r'); shred -u "$CRED"
if [[ "$user" == *\\* ]]; then domain=${user%%\\*}; user=${user#*\\}; fi   # DOMAIN\user: the kernel wants domain= separately
if [[ "$user" == *@* && -z "$domain" ]]; then domain=${user#*@}; user=${user%%@*}; fi   # user@domain
[[ -n "$user" && -n "$pass" && "$user$pass$domain" != *,* ]] || { echo "username/password missing, or contain ','" >&2; exit 1; }
mkvol() {  # name device uid gid fmode dmode
  docker volume inspect "$1" >/dev/null 2>&1 && { echo "  volume $1 exists"; return; }
  if [[ -n "${AF_NAS_TEST_LOCAL:-}" ]]; then docker volume create "$1" >/dev/null; else
  docker volume create --driver local --opt type=cifs --opt "device=$2" \
    --opt "o=addr=$HOST,username=$user,password=$pass${domain:+,domain=$domain},vers=3.0,uid=$3,gid=$4,file_mode=$5,dir_mode=$6,mfsymlinks" "$1" >/dev/null; fi
  echo "  volume $1 -> $2"
}
mkvol af-nas-root-tmp "$SHARE_ROOT" 0 0 0600 0700
docker run --rm -v af-nas-root-tmp:/s "$IMG" mkdir -p "/s/$SUB/assets" "/s/$SUB/backups" || { docker volume rm af-nas-root-tmp >/dev/null; echo "!! cannot use $SHARE_ROOT (credentials?)"; exit 1; }
docker volume rm af-nas-root-tmp >/dev/null
mkvol "$NAS_ASSETS" "$UNC/assets" 10001 10001 0640 0750
mkvol "$NAS_BACKUPS" "$UNC/backups" 0 0 0600 0700

mkdir -p "$OVR"; cp "$HERE/deployment/docker-compose.nas.yml" "$OVR/nas.override.yml"
back_local() { echo "!! $1; putting the API back on $cur"; "${C[@]}" "${files[@]}" up -d --no-deps --no-build api; exit 1; }
if [[ "$cur" != "$NAS_ASSETS" ]]; then
  say "stopping the API and copying $cur -> $NAS_ASSETS"
  "${C[@]}" "${files[@]}" stop api
  docker run --rm -v "$cur:/from:ro" -v "$NAS_ASSETS:/to" "$IMG" sh -c '
    set -e; cp -R /from/. /to/
    n() { find "$1" -type f | wc -l; }; b() { find "$1" -type f -exec stat -c %s {} + | awk "{s+=\$1} END {print s+0}"; }
    echo "  files $(n /from) -> $(n /to), bytes $(b /from) -> $(b /to)"
    [ "$(n /from)" = "$(n /to)" ] && [ "$(b /from)" = "$(b /to)" ]' || back_local "copy check failed"
fi
say "recreating the API on the NAS volume"
"${C[@]}" "${files_nas[@]}" up -d --no-deps --no-build api || back_local "compose up failed"
for _ in $(seq 60); do
  st=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$API" 2>/dev/null || echo none)
  [[ "$st" == healthy || "$st" == running ]] && break; sleep 3
done
[[ "$st" == healthy || "$st" == running ]] || back_local "API not healthy ($st)"
docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data/storage"}}{{.Name}}{{end}}{{end}}' "$API" | grep -qx "$NAS_ASSETS" || back_local "API is not on $NAS_ASSETS"
say "API is $st on $NAS_ASSETS"; [[ "$cur" != "$NAS_ASSETS" ]] && say "the old local volume $cur is untouched: remove it once you are happy"

mkdir -p "$HOME/bin"; install -m 755 "$HERE/scripts/backup_db_to_volume.sh" "$HOME/bin/assetforge-db-backup.sh"
"$HOME/bin/assetforge-db-backup.sh" "$NAS_BACKUPS" 30
line="15 3 * * * $HOME/bin/assetforge-db-backup.sh $NAS_BACKUPS 30 >> $HOME/assetforge-db-backup.log 2>&1"
( crontab -l 2>/dev/null | grep -v 'assetforge-db-backup.sh' || true; echo "$line" ) | crontab -
say "nightly database backup at 03:15 into $UNC/backups/db (30 kept)"
