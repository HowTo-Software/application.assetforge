# Brings every AssetForge worker back: starts the Spark worker container if it stopped, then sets every worker to "enabled"
# (maintenance/disabled are admin choices in Infrastructure -> Workers; this undoes them).
# Run from the repo:  powershell -ExecutionPolicy Bypass -File scripts\ops\fix-workers.ps1
param(
  [string]$Api   = "http://192.168.1.206:8000",
  [string]$Spark = "henrylawrencecahill@192.168.1.252",
  [string]$User  = "admin"
)
$ErrorActionPreference = "Stop"

# 1. Spark: show the AssetForge containers and start the worker if it exited (old "-before-" copies stay stopped)
$sparkSh = @'
docker ps -a --filter name=assetforge --format '{{.Names}} | {{.Status}} | {{.Image}}'
for c in $(docker ps -a --filter name=assetforge --filter status=exited --filter status=created --format '{{.Names}}' | grep -v before); do
  echo "== starting $c"; docker start "$c" >/dev/null && sleep 10 && docker ps --filter "name=^$c$" --format '{{.Names}} | {{.Status}}'
  docker logs --tail 15 "$c" 2>&1
done
'@
Write-Host "### Spark ($Spark)" -ForegroundColor Cyan
$sparkSh | ssh $Spark "tr -d '\r' | bash -s"
if ($LASTEXITCODE -ne 0) { Write-Host "!! could not check the Spark over ssh" -ForegroundColor Yellow }

# 2. Panel: every worker back to "enabled"
Write-Host "`n### Workers in $Api" -ForegroundColor Cyan
$sec = Read-Host "AssetForge password for $User" -AsSecureString
$pw = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
$token = (Invoke-RestMethod "$Api/api/v1/auth/login" -Method Post -ContentType "application/json" -Body (@{ username = $User; password = $pw } | ConvertTo-Json)).access_token
$pw = $null
$h = @{ Authorization = "Bearer $token" }
foreach ($w in (Invoke-RestMethod "$Api/api/v1/workers" -Headers $h)) {
  if ($w.state -ne "enabled") {
    Invoke-RestMethod "$Api/api/v1/workers/$($w.id)" -Method Patch -Headers $h -ContentType "application/json" -Body '{"state":"enabled"}' | Out-Null
    Write-Host "enabled $($w.name) (was $($w.state))"
  }
}
Start-Sleep 20
foreach ($w in (Invoke-RestMethod "$Api/api/v1/workers" -Headers $h)) {
  $color = if ($w.online -and $w.state -eq "enabled") { "Green" } else { "Yellow" }
  Write-Host ("{0,-28} {1,-8} {2,-8} heartbeat {3}" -f $w.name, $w.status, $w.state, $w.last_heartbeat) -ForegroundColor $color
}
