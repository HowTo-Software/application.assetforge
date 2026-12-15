# Puts the committed master of this repo live on the AssetForge central node: only the API/dashboard container changes
# (scripts/ops/deploy_api.sh: thin image, health + database-column check, automatic rollback).
# Run from the repo:  powershell -ExecutionPolicy Bypass -File scripts\ops\deploy-api.ps1 [-Central user@host]
param(
  [string]$Central = "htsadmin@192.168.1.206",
  [string]$Remote  = "github"   # where master comes from; "origin" may be the NAS mirror
)
$ErrorActionPreference = "Stop"
$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
function Native($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" } }

git -C $Repo checkout master; Native "git checkout"
git -C $Repo pull --ff-only $Remote master; Native "git pull"
if ($Remote -ne "origin" -and (git -C $Repo remote) -contains "origin") { git -C $Repo push origin master; Native "git push origin" }
$rev = "$(git -C $Repo rev-parse --short HEAD)".Trim()

# the build source is exactly what is committed on master (git archive to a file: binary-safe)
$tar = Join-Path $env:TEMP "assetforge-src.tar"
git -C $Repo archive --format=tar -o $tar master; Native "git archive"
scp -q $tar "${Central}:assetforge-src.tar"; Native "scp source"; Remove-Item $tar
ssh $Central "rm -rf ~/assetforge-src && mkdir ~/assetforge-src && tar -xf ~/assetforge-src.tar -C ~/assetforge-src && rm ~/assetforge-src.tar"; Native "unpack"

ssh $Central "bash ~/assetforge-src/scripts/ops/deploy_api.sh plan ~/assetforge-src"; Native "plan"
$ans = Read-Host "`nUpdate the AssetForge API to master ${rev}? It restarts the API (about a minute). Type YES"
if ($ans -cne "YES") { Write-Host "stopped; nothing changed" -ForegroundColor Yellow; exit 1 }
ssh -t $Central "AF_TAG=master-$rev bash ~/assetforge-src/scripts/ops/deploy_api.sh apply ~/assetforge-src"; Native "deploy"
Write-Host "OK  AssetForge API on master $rev" -ForegroundColor Green
