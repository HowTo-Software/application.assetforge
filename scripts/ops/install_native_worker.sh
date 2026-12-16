#!/usr/bin/env bash
# Installs an AssetForge CPU worker WITHOUT Docker or sudo, as a systemd user service (same runtime as deployment/Dockerfile.worker:
# Python 3.12 via uv, Blender 4.5.17 LTS verified by SHA-256, gltfpack + instant-meshes when available). For hosts that already run
# other user services (e.g. a ComfyUI/Ollama laptop) where installing Docker is not wanted. Run it from a checkout/extract of the repo:
#   bash scripts/ops/install_native_worker.sh <env-file> [prefix]
# env-file: ASSETFORGE_SERVER_URL, ASSETFORGE_WORKER_NAME, ASSETFORGE_ENROLLMENT_TOKEN (first start only) and the limits
#           (ASSETFORGE_WORKER_MAX_JOBS/_CPU_CORES/_RAM_MB, ...); copied to <prefix>/worker.env with mode 600.
# prefix:   default ~/.local/share/assetforge-worker (venv, blender, bin, state).
# Optional: put prebuilt gltfpack / instant-meshes in <prefix>/bin (e.g. docker cp them out of a worker image) to enable the optimized
#           asset.prepare methods; without them the worker still offers procedural, asset.prepare (legacy/density) and agent.building.
# Extra unit limits: ASSETFORGE_NATIVE_MEMORY_MAX (default 24G), ASSETFORGE_NATIVE_CPU_WEIGHT (default 40), ASSETFORGE_NATIVE_NICE (10).
set -euo pipefail
ENV_IN=${1:?usage: install_native_worker.sh <env-file> [prefix]}
PREFIX=${2:-$HOME/.local/share/assetforge-worker}
SRC=$(cd "$(dirname "$0")/../.." && pwd)
BLENDER_VERSION=4.5.17
BLENDER_SHA256=b7d09d1aa7c346fed1e56390e815dbf1589d47324734fbad9e2007fe75ca0b8d
UNIT=assetforge-worker.service
say() { echo "== $*"; }

[[ -f "$SRC/workers/cpu/assetforge_worker/agent.py" ]] || { echo "run this from an AssetForge source tree" >&2; exit 2; }
for v in ASSETFORGE_SERVER_URL ASSETFORGE_WORKER_NAME; do grep -q "^$v=." "$ENV_IN" || { echo "$ENV_IN must set $v" >&2; exit 2; }; done
mkdir -p "$PREFIX/bin" "$PREFIX/state/jobs"
install -m 600 "$ENV_IN" "$PREFIX/worker.env"

if ! command -v uv >/dev/null && [[ ! -x "$HOME/.local/bin/uv" ]]; then
  say "installing uv (user-local)"
  curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
fi
UV=$(command -v uv || echo "$HOME/.local/bin/uv")

say "python 3.12 venv + requirements"
[[ -x "$PREFIX/venv/bin/python" ]] || "$UV" venv --python 3.12 "$PREFIX/venv"
"$UV" pip install --python "$PREFIX/venv/bin/python" -q -r "$SRC/requirements.txt"

if [[ ! -x "$PREFIX/blender/blender" ]]; then
  say "Blender $BLENDER_VERSION"
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  curl -fsSL -o "$tmp/blender.tar.xz" "https://download.blender.org/release/Blender4.5/blender-${BLENDER_VERSION}-linux-x64.tar.xz"
  echo "${BLENDER_SHA256}  $tmp/blender.tar.xz" | sha256sum -c -
  mkdir -p "$PREFIX/blender" && tar -xJf "$tmp/blender.tar.xz" -C "$PREFIX/blender" --strip-components=1
fi
"$PREFIX/blender/blender" -b --version 2>/dev/null | head -1 || true

# Blender's X11/GL runtime libraries without sudo: any that are missing are fetched with `apt-get download` (no root needed) together
# with their missing dependencies and unpacked into <prefix>/syslibs, which the unit puts on LD_LIBRARY_PATH.
SYSLIBS=$PREFIX/syslibs
fetch_debs() {  # packages...: download them and their not-installed dependencies (no root) and unpack into $SYSLIBS
  local pkgs missing=() p dl deb
  pkgs=$(apt-cache depends --recurse --no-recommends --no-suggests --no-conflicts --no-breaks --no-replaces --no-enhances "$@" \
         | grep -E '^[a-z0-9]' | sort -u) || return 1
  for p in $pkgs; do dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "install ok installed" || missing+=("$p"); done
  [[ ${#missing[@]} -gt 0 ]] || return 0
  dl=$(mktemp -d)
  (cd "$dl" && apt-get download "${missing[@]}" >/dev/null) || { rm -rf "$dl"; return 1; }
  mkdir -p "$SYSLIBS"
  for deb in "$dl"/*.deb; do dpkg-deb -x "$deb" "$SYSLIBS" || { rm -rf "$dl"; return 1; }; done
  rm -rf "$dl"
}
need=()
cache=$(ldconfig -p)
for pair in libgl1:libGL.so.1 libegl1:libEGL.so.1 libxi6:libXi.so.6 libsm6:libSM.so.6 libxrender1:libXrender.so.1 \
            libxxf86vm1:libXxf86vm.so.1 libxrandr2:libXrandr.so.2 libxinerama1:libXinerama.so.1 libxcursor1:libXcursor.so.1 \
            libxfixes3:libXfixes.so.3 libxext6:libXext.so.6 libxkbcommon0:libxkbcommon.so.0 libx11-6:libX11.so.6; do
  grep -qF "${pair#*:}" <<< "$cache" || need+=("${pair%%:*}")
done
if [[ ${#need[@]} -gt 0 ]]; then
  say "fetching missing runtime libraries into $SYSLIBS: ${need[*]}"
  command -v apt-get >/dev/null || { echo "missing ${need[*]} and no apt-get to fetch them" >&2; exit 1; }
  fetch_debs "${need[@]}" || { echo "could not fetch ${need[*]}" >&2; exit 1; }
fi
# Optional: assimp converts FBX for import.mesh jobs (the worker then also offers import.mesh-fbx). Never fatal: without it FBX
# imports simply stay on the API.
if ! command -v assimp >/dev/null && [[ ! -x "$SYSLIBS/usr/bin/assimp" ]]; then
  if command -v apt-get >/dev/null && fetch_debs assimp-utils; then
    say "assimp: $SYSLIBS/usr/bin/assimp"
  else
    say "assimp not available: FBX imports stay on the API (OBJ/glTF/GLB still run here)"
  fi
fi
LIBENV=""
if [[ -d "$SYSLIBS" ]]; then
  multi=$(gcc -print-multiarch 2>/dev/null || echo x86_64-linux-gnu)
  LIBENV="Environment=LD_LIBRARY_PATH=$SYSLIBS/usr/lib/$multi:$SYSLIBS/lib/$multi
Environment=LIBGL_DRIVERS_PATH=$SYSLIBS/usr/lib/$multi/dri
Environment=__EGL_VENDOR_LIBRARY_DIRS=$SYSLIBS/usr/share/glvnd/egl_vendor.d:/usr/share/glvnd/egl_vendor.d"
  LD_LIBRARY_PATH="$SYSLIBS/usr/lib/$multi:$SYSLIBS/lib/$multi" "$PREFIX/blender/blender" -b --version | head -1
fi

for tool in gltfpack instant-meshes; do
  [[ -x "$PREFIX/bin/$tool" ]] && say "$tool: $PREFIX/bin/$tool" || say "$tool: not installed (optional)"
done

PYPATH=$SRC/workers/cpu:$SRC/generators/procedural:$SRC/generators/vision:$SRC/generators/intel_ai:$SRC/generators/mesh
PYPATH=$PYPATH:$SRC/pipeline/validation:$SRC/pipeline/optimization:$SRC/pipeline/export:$SRC/packages/asset-contract
mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/$UNIT" <<EOF
[Unit]
Description=AssetForge CPU worker (native, $SRC)
After=network-online.target

[Service]
WorkingDirectory=$SRC
EnvironmentFile=$PREFIX/worker.env
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONPATH=$PYPATH
Environment=PATH=$PREFIX/bin:$PREFIX/venv/bin:$SYSLIBS/usr/bin:/usr/local/bin:/usr/bin:/bin
Environment=BLENDER_BIN=$PREFIX/blender/blender
Environment=ASSETFORGE_WORKER_STATE_DIR=$PREFIX/state
$LIBENV
ExecStart=$PREFIX/venv/bin/python -m assetforge_worker
Restart=always
RestartSec=10
Nice=${ASSETFORGE_NATIVE_NICE:-10}
CPUWeight=${ASSETFORGE_NATIVE_CPU_WEIGHT:-40}
MemoryMax=${ASSETFORGE_NATIVE_MEMORY_MAX:-24G}

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable "$UNIT" >/dev/null
systemctl --user restart "$UNIT"
say "started $UNIT; logs: journalctl --user -u $UNIT -f"
[[ -f /var/lib/systemd/linger/$(id -un) ]] || loginctl enable-linger "$(id -un)" 2>/dev/null || \
  echo "note: linger is off, the worker stops at logout (sudo loginctl enable-linger $(id -un))"
sleep 8
systemctl --user --no-pager --lines=15 status "$UNIT" || true
