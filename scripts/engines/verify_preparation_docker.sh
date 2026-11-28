#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "$0")/../.." && pwd)"
image="${ASSETFORGE_PREP_IMAGE:-assetforge-worker:preparation-check}"
if [[ "${ASSETFORGE_PREP_SKIP_BUILD:-0}" != 1 ]]; then
  docker build -f "$root/deployment/Dockerfile.worker" -t "$image" "$root"
fi

docker run --rm --cpus "${ASSETFORGE_PREP_TEST_CPUS:-4}" --memory "${ASSETFORGE_PREP_TEST_MEMORY:-8g}" \
  -e OPENBLAS_NUM_THREADS=1 -e OMP_NUM_THREADS=1 \
  -v "$root/apps/api:/app/apps/api:ro" \
  -v "$root/tests:/app/tests:ro" \
  -v "$root/pyproject.toml:/app/pyproject.toml:ro" \
  "$image" python -m pytest -q -o cache_dir=/tmp/pytest-cache tests/integration/test_archived_reconstruction.py -k optimization
