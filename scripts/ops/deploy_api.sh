#!/usr/bin/env bash
# Updates only the running AssetForge API (and the dashboard it serves) to the code in <source-dir>.
#   bash scripts/ops/deploy_api.sh plan|apply <source-dir> [overrides-dir]          overrides-dir: default ~/assetforge-phase3
# apply: builds assetforge-central:<tag> with deployment/Dockerfile.central-update on top of the running API image, writes
# <overrides-dir>/api-image.override.yml (that image + the LiteLLM gateway settings from .env), recreates only the API with the compose
# files it was started with, waits for it to be healthy and checks that the database has every column the new code expects
# (the schema is created with create_all, which never alters a table). Any failure puts the previous image back.
set -euo pipefail
MODE=${1:-plan}; SRC=$(cd "${2:?usage: deploy_api.sh plan|apply <source-dir> [overrides-dir]}" && pwd); OVR=${3:-$HOME/assetforge-phase3}
API=assetforge-api-1; OV="$OVR/api-image.override.yml"; TAG=${AF_TAG:-update-$(date +%Y%m%d-%H%M%S)}
say() { echo "== $*"; }
docker inspect "$API" >/dev/null 2>&1 || { echo "$API is not there" >&2; exit 1; }
label() { docker inspect -f "{{index .Config.Labels \"com.docker.compose.$1\"}}" "$API"; }
wd=$(label project.working_dir); envf=$(label project.environment_file | cut -d, -f1)
files=(); IFS=, read -r -a cf <<< "$(label project.config_files)"; for f in "${cf[@]}"; do [[ "$f" == "$OV" ]] || files+=(-f "$f"); done
C=(docker compose -p assetforge --project-directory "$wd" ${envf:+--env-file "$envf"})
prev=$(docker inspect -f '{{.Config.Image}}' "$API")
[[ -f "$SRC/deployment/Dockerfile.central-update" && -d "$SRC/apps/api" ]] || { echo "$SRC is not an AssetForge source tree" >&2; exit 1; }

write_ov() {  # image file
  cat > "$2" <<YML
# written by scripts/ops/deploy_api.sh: the API image and the LiteLLM gateway settings (from .env); remove it to go back to the base files
services:
  api:
    image: $1
    environment:
      ASSETFORGE_LLM_GATEWAY_URL: \${ASSETFORGE_LLM_GATEWAY_URL:-}
      ASSETFORGE_LLM_GATEWAY_KEY: \${ASSETFORGE_LLM_GATEWAY_KEY:-}
YML
}
say "API image now: $prev; new: assetforge-central:$TAG (built from $SRC)"
say "compose files: ${files[*]} -f $OV"
tmp=$(mktemp --suffix .yml); write_ov "$prev" "$tmp"
"${C[@]}" "${files[@]}" -f "$tmp" config -q && say "compose with the API override: OK"; rm -f "$tmp"
[[ "$MODE" == apply ]] || { say "plan only; nothing changed"; exit 0; }

# ---------------------------------------------------------------- apply
say "building assetforge-central:$TAG on top of $prev"
docker build -q -f "$SRC/deployment/Dockerfile.central-update" --build-arg "BASE=$prev" -t "assetforge-central:$TAG" "$SRC" >/dev/null
mkdir -p "$OVR"; [[ -f "$OV" ]] && cp -p "$OV" "$OV.prev"
up() { write_ov "$1" "$OV"; "${C[@]}" "${files[@]}" -f "$OV" up -d --no-deps --no-build api; }
back() { echo "!! $1; putting $prev back"; up "$prev"; exit 1; }
up "assetforge-central:$TAG" || back "compose up failed"
st=none
for _ in $(seq 60); do
  st=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$API" 2>/dev/null || echo none)
  [[ "$st" == healthy ]] && break; sleep 3
done
[[ "$st" == healthy ]] || { docker logs --tail 30 "$API" 2>&1 || true; back "the new API is not healthy ($st)"; }
docker exec -i "$API" python - <<'PY' || back "the database misses columns the new code needs (add them, then run this again)"
import os, sys
from sqlalchemy import inspect
from assetforge_api import models  # noqa: F401  (registers the tables)
from assetforge_api.db import Base, Database
insp = inspect(Database(os.environ["ASSETFORGE_DATABASE_URL"]).engine)
missing = [f"{t.name}.{c.name}" for t in Base.metadata.sorted_tables if insp.has_table(t.name)
           for c in t.columns if c.name not in {x["name"] for x in insp.get_columns(t.name)}]
print("schema: " + ("missing " + ", ".join(missing) if missing else "every column is there"))
sys.exit(1 if missing else 0)
PY
say "API is healthy on assetforge-central:$TAG; the previous image $prev is kept (to go back: put it in $OV and recreate the API)"
