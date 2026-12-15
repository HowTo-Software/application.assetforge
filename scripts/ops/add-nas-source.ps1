# Lets AssetForge READ a NAS folder for "Hank Assets -> Import from a NAS folder" (images -> Hank Assets, meshes -> Library).
# The share is mounted read-only into the API only (scripts/ops/nas_source.sh). Run after deploy-api.ps1, from the repo:
#   powershell -ExecutionPolicy Bypass -File scripts\ops\add-nas-source.ps1 [-Share //192.168.1.170/CLONE-Z] [-Name clone-z]
param(
  [string]$Central = "htsadmin@192.168.1.206",
  [string]$Share   = "//192.168.1.170/CLONE-Z",
  [string]$Name    = "clone-z"
)
$ErrorActionPreference = "Stop"
$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
function Native($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" } }

$tmp = Join-Path $env:TEMP "nas_source.sh"
[IO.File]::WriteAllText($tmp, ([IO.File]::ReadAllText((Join-Path $Repo "scripts/ops/nas_source.sh"))).Replace("`r`n", "`n"))
scp -q $tmp "${Central}:/tmp/nas_source.sh"; Native "scp"; Remove-Item $tmp
ssh $Central "bash /tmp/nas_source.sh plan $Share $Name"; Native "plan"

$user = Read-Host "NAS (SMB) username (DOMAIN\user works)"
$sec = Read-Host "NAS (SMB) password" -AsSecureString
$pass = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
"username=$user`npassword=$pass" | ssh $Central "umask 077; tr -d '\r' > /tmp/af_nas"; Native "credentials upload"
$pass = $null
ssh -t $Central "bash /tmp/nas_source.sh apply $Share $Name; s=`$?; rm -f /tmp/nas_source.sh /tmp/af_nas; exit `$s"; Native "apply"
Write-Host "OK  Hank Assets -> Import from a NAS folder -> $Name -> assets -> item-meshes" -ForegroundColor Green
