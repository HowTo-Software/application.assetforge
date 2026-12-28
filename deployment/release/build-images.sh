#!/usr/bin/env bash
# Builds, checks and publishes the images of a release. Prints "central=sha256:<digest> worker=sha256:<digest>" on stdout.
#   deployment/release/build-images.sh <commit>          PUSH=false only builds and checks
set -Eeuo pipefail
cd "$(dirname "$0")/../.."
COMMIT="${1:?usage: build-images.sh <commit>}"
[[ "$COMMIT" =~ ^[0-9a-f]{40}$ ]] || { echo "Expected a full commit SHA." >&2; exit 1; }
REGISTRY=ghcr.io/howto-software
export BUILDX_NO_DEFAULT_ATTESTATIONS=1
RESULT=()
for name in central worker; do
  echo "::group::Build $name" >&2
  docker build --platform linux/amd64 --file "deployment/Dockerfile.$name" \
    --label "org.opencontainers.image.source=https://github.com/HowTo-Software/application.assetforge" \
    --label "org.opencontainers.image.revision=$COMMIT" --tag "$REGISTRY/assetforge-$name:$COMMIT" . >&2
  echo "::endgroup::" >&2
done
docker run --rm --network none "$REGISTRY/assetforge-central:$COMMIT" python -c \
  'import assetforge_api.main, pyodbc; assert "ODBC Driver 18 for SQL Server" in pyodbc.drivers()' >&2
docker run --rm --network none "$REGISTRY/assetforge-worker:$COMMIT" sh -c 'blender --version || "$BLENDER_BIN" --version; python -c "import assetforge_worker"' >&2
[[ "${PUSH:-true}" == true ]] || exit 0
for name in central worker; do
  ref="$REGISTRY/assetforge-$name"
  for attempt in 1 2 3; do
    if docker push --quiet "$ref:$COMMIT" >&2; then
      break
    fi
    if (( attempt == 3 )); then
      echo "::error::Failed to push $name after $attempt attempts." >&2
      exit 1
    fi
    echo "::warning::Failed to push $name (attempt $attempt); retrying." >&2
    sleep "$((attempt * 10))"
  done
  digest=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$ref:$COMMIT" | sed -n "s|^$ref@||p" | head -n 1)
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "::error::$name has no digest." >&2; exit 1; }
  RESULT+=("$name=$digest")
done
echo "${RESULT[*]}"
