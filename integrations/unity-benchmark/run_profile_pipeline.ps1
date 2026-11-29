[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^p[0-9]{1,3}k$')][string]$Profile,
    [Parameter(Mandatory)][string]$InputRoot,    # folder holding <Profile>\{building,vehicle,npc} (see scripts/engines/derive_intermediate_profiles.py)
    [Parameter(Mandatory)][string]$Output,
    [string[]]$Scenes = @('city-0100','city-0500','city-1000','city-2000','city-4096')
)
# One intermediate profile, end to end and strictly sequential: build (import + Umbra bake + player), then every scene one at a time with the RAM/stall watchdog.
# Same player, same scenes file, same modes and same measurement as `current`/`light`; only the asset inputs differ.
$ErrorActionPreference = 'Stop'
$runner = Join-Path $PSScriptRoot 'run_windows.ps1'
$Output = [IO.Path]::GetFullPath($Output)
$packages = Join-Path $InputRoot $Profile
$log = Join-Path $Output "$Profile.pipeline.log"
New-Item -ItemType Directory -Force (Join-Path $Output $Profile) | Out-Null
$player = Join-Path $Output "$Profile\player"
if (!(Test-Path (Join-Path $player 'AssetForgeBench.exe'))) {
    "$(Get-Date -Format s) build $Profile" | Add-Content $log
    & $runner -Mode build -Profile $Profile -Output $Output -Packages $packages -Motion $InputRoot -AllowPartial -Cases (Join-Path $PSScriptRoot 'city-loads.json') 2>&1 | Add-Content $log
}
"$(Get-Date -Format s) measure $Profile" | Add-Content $log
& (Join-Path $PSScriptRoot 'run_sequence.ps1') -Output $Output -Profile $Profile -Scenes $Scenes -RunPrefix p5 2>&1 | Add-Content $log
if ($LASTEXITCODE -ne 0) { "$(Get-Date -Format s) FAILED $Profile (a scene failed; see sequence.csv)" | Add-Content $log; throw "Profile $Profile stopped: a scene failed." }
"$(Get-Date -Format s) done $Profile" | Add-Content $log
