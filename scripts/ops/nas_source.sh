#!/usr/bin/env bash
# Gives the running AssetForge API READ-ONLY access to a folder of an SMB/CIFS share, for "Import from a NAS folder" in Hank Assets.
#   bash scripts/ops/nas_source.sh plan|apply //<nas>/<share>[/<folder>] <name> [credentials-file] [overrides-dir]
# credentials-file: "username=..." / "password=..." lines (optional "domain="; DOMAIN\user and user@domain work), default
# /tmp/af_nas, shredded after use. The password stays only in the Docker volume options and must not contain ",".
# apply: creates the read-only volume assetforge-src-<name>, writes <overrides-dir>/source-<name>.override.yml (mounts it at
# /data/sources/<name> in the API and sets ASSETFORGE_IMPORT_SOURCES=<name>=/data/sources/<name>), recreates only the API with the
# compose files it was started with plus that override, and waits for it to be healthy; any failure puts the API back as it was.
set -euo pipefail
MODE=${1:-plan}; UNC=${2:?usage: nas_source.sh plan|apply //nas/share[/folder] <name> [credentials-file] [overrides-dir]}
NAME=${3:?name, e.g. clone-z}; CRED=${4:-/tmp/af_nas}; OVR=${5:-$HOME/assetforge-phase3}
[[ "$NAME" =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]] || { echo "name: lowercase letters, digits and -" >&2; exit 2; }
[[ "$UNC" =~ ^//([^/]+)/[^/]+(/.*)?$ ]] || { echo "expected //nas/share[/folder], got $UNC" >&2; exit 2; }
HOST=${BASH_REMATCH[1]}; UNC=${UNC%/}
API=assetforge-api-1; VOL="assetforge-src-$NAME"; OV="$OVR/source-$NAME.override.yml"; IMG=alpine:3.20
say() { echo "== $*"; }
docker inspect "$API" >/dev/null 2>&1 || { echo "$API is not there" >&2; exit 1; }
label() { docker inspect -f "{{index .Config.Labels \"com.docker.compose.$1\"}}" "$API"; }
wd=$(label project.working_dir); envf=$(label project.environment_file | cut -d, -f1)
files=(); IFS=, read -r -a cf <<< "$(label project.config_files)"; for f in "${cf[@]}"; do [[ "$f" == "$OV" ]] || files+=(-f "$f"); done
C=(docker compose -p assetforge --project-directory "$wd" ${envf:+--env-file "$envf"})
write_ov() {
  cat > "$1" <<YML
# written by scripts/ops/nas_source.sh: read-only source folder for "Import from a NAS folder" ($UNC)
services:
  api:
    volumes: ["src-$NAME:/data/sources/$NAME:ro"]
    environment:
      ASSETFORGE_IMPORT_SOURCES: "$NAME=/data/sources/$NAME"
volumes:
  src-$NAME:
    external: true
    name: $VOL
YML
}
say "source $NAME = $UNC (read-only) -> /data/sources/$NAME in the API"
say "compose files: ${files[*]} -f $OV"
tmp=$(mktemp --suffix .yml); write_ov "$tmp"
"${C[@]}" "${files[@]}" -f "$tmp" config -q && say "compose with the source override: OK"; rm -f "$tmp"
[[ "$MODE" == apply ]] || { say "plan only; nothing changed"; exit 0; }

# ---------------------------------------------------------------- apply
if ! docker volume inspect "$VOL" >/dev/null 2>&1; then
  [[ -f "$CRED" ]] || { echo "no credentials file $CRED" >&2; exit 1; }
  user=$(sed -n 's/^username=//p' "$CRED" | tr -d '\r'); pass=$(sed -n 's/^password=//p' "$CRED" | tr -d '\r')
  domain=$(sed -n 's/^domain=//p' "$CRED" | tr -d '\r'); shred -u "$CRED"
  if [[ "$user" == *\\* ]]; then domain=${user%%\\*}; user=${user#*\\}; fi
  if [[ "$user" == *@* && -z "$domain" ]]; then domain=${user#*@}; user=${user%%@*}; fi
  [[ -n "$user" && -n "$pass" && "$user$pass$domain" != *,* ]] || { echo "username/password missing, or contain ','" >&2; exit 1; }
  if [[ -n "${AF_NAS_TEST_LOCAL:-}" ]]; then docker volume create "$VOL" >/dev/null; else  # tests: a plain local volume
  docker volume create --driver local --opt type=cifs --opt "device=$UNC" \
    --opt "o=addr=$HOST,username=$user,password=$pass${domain:+,domain=$domain},vers=3.0,ro,uid=10001,gid=10001,file_mode=0444,dir_mode=0555" "$VOL" >/dev/null; fi
  if ! docker run --rm -v "$VOL:/s:ro" "$IMG" sh -c 'ls /s | head -5'; then
    docker volume rm "$VOL" >/dev/null; echo "!! cannot read $UNC with these credentials; nothing changed" >&2; exit 1
  fi
else
  [[ -f "$CRED" ]] && shred -u "$CRED"
  say "volume $VOL already exists"
fi
say "first entries: $(docker run --rm -v "$VOL:/s:ro" "$IMG" sh -c 'ls /s | head -5 | tr "\n" " "')"
mkdir -p "$OVR"; [[ -f "$OV" ]] && cp -p "$OV" "$OV.prev"; write_ov "$OV"
back() { echo "!! $1; putting the API back without the source"; rm -f "$OV"; "${C[@]}" "${files[@]}" up -d --no-deps --no-build api; exit 1; }
"${C[@]}" "${files[@]}" -f "$OV" up -d --no-deps --no-build api || back "compose up failed"
st=none
for _ in $(seq 60); do
  st=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$API" 2>/dev/null || echo none)
  [[ "$st" == healthy ]] && break; sleep 3
done
[[ "$st" == healthy ]] || back "the API is not healthy ($st)"
docker exec "$API" sh -c "ls /data/sources/$NAME >/dev/null" || back "the API cannot read /data/sources/$NAME"
say "API is healthy and reads $UNC as source '$NAME' (Hank Assets -> Import from a NAS folder)"
