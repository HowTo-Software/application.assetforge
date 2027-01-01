<#
Lets the AssetForge release READ a NAS folder, for "Hank Assets -> Import from a NAS folder". Run it from a reviewed checkout, on an
administrator's PC:

    pwsh scripts/ops/add-nas-source.ps1 -App <host> -Share //<nas>/<share>[/<folder>] [-Name <name>]     # SMB
    pwsh scripts/ops/add-nas-source.ps1 -App <host> -Share <nas>:/<export>[/<folder>] [-Name <name>]     # NFS

It asks for the sudo password on the host and, for SMB, for a NAS user and password; those stay on the host. The work is done by
deployment/release/add-nas-source.sh, which also installs the deploy files of this checkout. Safe to run again.
#>
param(
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9._-]+$')][string]$App,
    [Parameter(Mandatory)][ValidatePattern('^(//[A-Za-z0-9._-]+/|[A-Za-z0-9._-]+:/)[A-Za-z0-9 ._/$-]+$')][string]$Share,
    [ValidatePattern('^[a-z0-9][a-z0-9-]{0,30}$')][string]$Name = 'nas',
    [ValidatePattern('^[A-Za-z0-9._-]+$')][string]$User = 'htsadmin'
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Set-Location (Join-Path $PSScriptRoot '../..')
if (git status --porcelain -- deployment/release) { throw 'Commit the changes in deployment/release first: the host gets the committed files.' }

$tar = Join-Path ([IO.Path]::GetTempPath()) "assetforge-nas-$([guid]::NewGuid().ToString('N')).tar"
$staging = $null  # one per run, so two runs at once never delete each other's files
try {
    git archive --format=tar --output $tar HEAD deployment/release
    $made = ssh "$User@$App" 'cd && mktemp -d assetforge-nas.XXXXXXXXXX'
    if ($made -notmatch '^assetforge-nas\.[A-Za-z0-9]{10}$') { throw "Unexpected answer from ${App}: $made" }
    $staging = $made
    scp -q $tar "$User@${App}:$staging/files.tar"
    ssh "$User@$App" "cd ~/$staging && tar -xf files.tar"
    ssh -t "$User@$App" "sudo bash ~/$staging/deployment/release/add-nas-source.sh $Name '$Share'"
}
finally {
    $PSNativeCommandUseErrorActionPreference = $false
    Remove-Item -Force $tar -ErrorAction SilentlyContinue
    if ($staging) { ssh -o BatchMode=yes "$User@$App" "rm -rf ~/$staging" }
}
