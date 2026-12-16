#!/usr/bin/env bash
# Updates running AssetForge worker containers on THIS Docker host to the worker code of a source tree, one at a time.
#   bash scripts/ops/deploy_worker.sh <source-tree> <container> [container...]
# For each container:
#   1. tags its current image <repo>:pre-<timestamp> (rollback point);
#   2. builds deployment/Dockerfile.worker-update on top of that image (code + missing pip packages; Blender/CUDA untouched; the
#      build fails if the new agent does not import) and moves the container's image tag to the result, so a later re-create
#      keeps the new code;
#   3. Compose containers are re-created with the files they were started with (docker compose up --no-deps --force-recreate);
#      plain `docker run` containers get the new code copied in (docker cp) and are restarted, keeping all their run options;
#   4. waits until the container runs and its agent logs "worker up"; otherwise the image tag goes back and it is restarted on
#      the old code.
# A container running a job loses it (the job is re-queued by the server): run it while the worker is idle or disabled.
set -euo pipefail
SRC=$(cd "${1:?usage: deploy_worker.sh <source-tree> <container>...}" && pwd); shift
[[ $# -gt 0 ]] || { echo "name at least one container" >&2; exit 2; }
[[ -f "$SRC/deployment/Dockerfile.worker-update" ]] || { echo "$SRC is not an AssetForge source tree" >&2; exit 2; }
TS=$(date +%Y%m%d-%H%M%S)
DIRS=(workers/cpu generators/procedural generators/vision generators/intel_ai generators/mesh pipeline packages scripts integrations/unity-export)
say() { echo "== $*"; }

label() { docker inspect -f "{{index .Config.Labels \"com.docker.compose.$2\"}}" "$1"; }
fix() { local p=$1; [[ -e "$p" ]] || p=${p/#\/home\/afforge/\/home\/$(id -un)}; echo "$p"; }   # paths from before retire_user.sh

recreate() {  # container: re-create (compose) or copy the code of its image in and restart (plain docker)
  local c=$1 project svc wd envf files=() cf f
  project=$(label "$c" project); svc=$(label "$c" service)
  if [[ -n "$project" && -n "$svc" ]]; then
    wd=$(fix "$(label "$c" project.working_dir)"); envf=$(label "$c" project.environment_file | cut -d, -f1)
    [[ -z "$envf" ]] || envf=$(fix "$envf")
    IFS=, read -r -a cf <<< "$(label "$c" project.config_files)"; for f in "${cf[@]}"; do files+=(-f "$(fix "$f")"); done
    docker compose -p "$project" --project-directory "$wd" ${envf:+--env-file "$envf"} "${files[@]}" up -d --no-deps --force-recreate "$svc"
  else
    local tmp img p stage="/tmp/af-code-$TS"; img=$(docker inspect -f '{{.Config.Image}}' "$c"); tmp=$(docker create "$img")
    for d in "${DIRS[@]}"; do
      p=$(dirname "$d")  # skip dirs whose parent the image lacks (engine images have no /app/integrations); works while stopped
      [[ "$p" == . ]] || docker cp "$c:/app/$p" - >/dev/null 2>&1 || continue
      rm -rf "$stage"; mkdir -p "$stage"
      if docker cp "$tmp:/app/$d/." "$stage" >/dev/null 2>&1; then
        docker cp "$stage/." "$c:/app/$d/"
      fi
    done
    rm -rf "$stage"; docker rm "$tmp" >/dev/null
    docker restart "$c" >/dev/null
  fi
}

healthy() {  # container: running and its agent came up after the (re)start
  local c=$1 i since
  for i in $(seq 1 30); do
    sleep 3
    [[ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" == true ]] || continue
    since=$(docker inspect -f '{{.State.StartedAt}}' "$c")
    docker logs --since "$since" "$c" 2>&1 | grep -q "worker up" && return 0
  done
  return 1
}

for c in "$@"; do
  img=$(docker inspect -f '{{.Config.Image}}' "$c")
  repo=${img%:*}; [[ "$repo" == "$img" ]] && img="$img:latest"
  backup="$repo:pre-$TS"
  say "$c ($img): rollback tag $backup"
  docker tag "$img" "$backup"
  docker build -q -f "$SRC/deployment/Dockerfile.worker-update" --build-arg "BASE=$backup" -t "$img" "$SRC" >/dev/null
  if recreate "$c" && healthy "$c"; then
    docker logs --since "$(docker inspect -f '{{.State.StartedAt}}' "$c")" "$c" 2>&1 | grep "worker up" | tail -1
    say "$c updated"
  else
    say "$c did not come up: rolling back to $backup"
    docker logs --tail 20 "$c" 2>&1 || true
    docker tag "$backup" "$img"
    recreate "$c" && healthy "$c" && say "$c back on the previous code" || say "!! $c is not healthy after the rollback either"
    exit 1
  fi
done
