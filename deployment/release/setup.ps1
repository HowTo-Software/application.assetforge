<#
Sets up releases from GitHub, once, from an administrator's PC. Run it from a reviewed checkout, before merging:

    pwsh deployment/release/setup.ps1 -App <host> -Database <host> -Builder <host> -Proxy <host> -SqlCert <file on the App host>

It asks for the sudo password on the App and Builder hosts. It deploys nothing. Safe to run again: it then replaces the deploy key and
the deploy files, and keeps the settings, the database and the runner.
#>
param(
    [Parameter(Mandatory)][string]$App,
    [Parameter(Mandatory)][string]$Database,
    [Parameter(Mandatory)][string]$Builder,
    [Parameter(Mandatory)][string]$Proxy,
    [Parameter(Mandatory)][string]$SqlCert,
    [string]$User = 'htsadmin',
    [string]$Repository = 'HowTo-Software/application.assetforge'
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Set-Location (Join-Path $PSScriptRoot '../..')
function Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }

if (git status --porcelain -- deployment/release scripts/db) { throw 'Commit the changes in deployment/release and scripts/db first: the hosts get the committed files.' }
$account = gh api user | ConvertFrom-Json
$line = ssh-keygen -F $App | Where-Object { $_ -match ' ssh-ed25519 ' } | Select-Object -First 1
if (-not $line) { throw "Sign in to $App once with ssh, check its key, and run this again." }
$knownHost = "$App " + ($line -split ' ', 2)[1]

$work = Join-Path ([IO.Path]::GetTempPath()) "assetforge-setup-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory $work | Out-Null
try {
    ssh-keygen -q -t ed25519 -N '' -C assetforge-deploy -f "$work/deploy-key"
    if (-not (Test-Path "$work/deploy-key.pub")) { throw 'The deploy key was not created.' }
    git archive --format=tar --output "$work/files.tar" HEAD deployment/release scripts/db
    function Send($h) {
        ssh "$User@$h" 'rm -rf ~/assetforge-setup && mkdir -m 700 ~/assetforge-setup'
        scp -q "$work/files.tar" "$work/deploy-key.pub" "$User@${h}:assetforge-setup/"
        ssh "$User@$h" 'cd ~/assetforge-setup && tar -xf files.tar'
    }

    Step "$App (API, dashboard, CPU worker)"
    Send $App
    ssh -t "$User@$App" "sudo bash ~/assetforge-setup/deployment/release/setup-host.sh --key ~/assetforge-setup/deploy-key.pub --from $Builder --bind $App --proxy $Proxy --database $Database --sql-cert $SqlCert"

    Step "$Database (database)"
    Send $Database
    scp -q -3 "$User@${App}:assetforge-setup/create-database.sql" "$User@${Database}:assetforge-setup/"
    ssh "$User@$Database" 'bash ~/assetforge-setup/deployment/release/create-database.sh ~/assetforge-setup/create-database.sql'

    Step 'GitHub (approval, deploy key, variables)'
    $branch = '{"deployment_branch_policy":{"protected_branches":false,"custom_branch_policies":true}'
    "$branch,`"reviewers`":[{`"type`":`"User`",`"id`":$($account.id)}]}" | gh api -X PUT "repos/$Repository/environments/production" --input - --silent
    "$branch}" | gh api -X PUT "repos/$Repository/environments/assetforge-hosts" --input - --silent
    foreach ($name in 'production', 'assetforge-hosts') {
        $rules = "repos/$Repository/environments/$name/deployment-branch-policies"
        if ('master' -notin (gh api $rules --jq '.branch_policies[].name')) { gh api -X POST $rules -f name=master --silent }
    }
    Get-Content -Raw "$work/deploy-key" | gh secret set DEPLOY_SSH_KEY --repo $Repository --env assetforge-hosts
    gh variable set DEPLOY_KNOWN_HOSTS --repo $Repository --body $knownHost
    gh variable set ASSETFORGE_HOST --repo $Repository --body $App

    Step "$Builder (runner)"
    Send $Builder
    gh api -X POST "repos/$Repository/actions/runners/registration-token" --jq .token | Set-Clipboard
    Write-Host 'If it asks for a registration token, paste: it is already on your clipboard.'
    ssh -t "$User@$Builder" 'sudo bash ~/assetforge-setup/deployment/release/add-runner.sh'
    Set-Clipboard -Value ' '

    Write-Host "`nReady. Merging to master starts the first deploy, which waits for your approval." -ForegroundColor Green
}
finally {
    Remove-Item -Recurse -Force $work
    $PSNativeCommandUseErrorActionPreference = $false
    foreach ($h in $App, $Database, $Builder) { ssh -o BatchMode=yes "$User@$h" 'rm -rf ~/assetforge-setup' }
}
