#!/usr/bin/env bash
# Restaura um backup feito por scripts/backup.sh. DESTRUTIVO para os assets.
#   ./scripts/restore.sh backups/20260101-030000
# O banco NÃO é restaurado aqui: quem administra o SQL Server restaura o .bak (RESTORE DATABASE [AssetForge] ... WITH REPLACE) com a
# API parada, ANTES de rodar este script.
set -euo pipefail
cd "$(dirname "$0")/.."
src="${1:?uso: restore.sh <diretorio-do-backup>}"
( cd "$src" && sha256sum -c SHA256SUMS )
set -a; . ./.env; set +a
C=(docker compose --env-file .env -f deployment/docker-compose.yml)
read -r -p "Isto SUBSTITUI os assets do AssetForge por ${src} (o banco já deve ter sido restaurado no SQL Server). Digite 'restaurar': " ans
[[ "$ans" == "restaurar" ]] || { echo cancelado; exit 1; }
"${C[@]}" stop api worker-cpu worker-gpu 2>/dev/null || "${C[@]}" stop api worker-cpu
# the volume the API really mounts at /data/storage (the local "assets" volume, or a NAS volume via docker-compose.nas.yml)
assets_vol=$(docker ps -aq -f label=com.docker.compose.project=assetforge -f label=com.docker.compose.service=api | head -1 |
  xargs -r docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data/storage"}}{{.Name}}{{end}}{{end}}')
assets_vol="${assets_vol:-assetforge_assets}"
for v in assets worker-cpu-state worker-gpu-state ai-models; do
  [[ -f "${src}/${v}.tar.gz" ]] || continue
  vol="assetforge_${v}"; [[ "$v" == assets ]] && vol="$assets_vol"
  docker volume create "$vol" >/dev/null
  docker run --rm -v "${vol}:/data" -v "$PWD/${src}:/backup:ro" alpine:3.20 sh -c "rm -rf /data/* /data/.[!.]* 2>/dev/null; tar -C /data -xzf /backup/${v}.tar.gz"
done
"${C[@]}" up -d
echo restaurado
