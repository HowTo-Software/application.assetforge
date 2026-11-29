[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^(current|light|p[0-9]{1,3}k)$')][string]$Profile,
    [Parameter(Mandatory)][string]$InputRoot,   # same input folder as the GameObject benchmark (<InputRoot>\<Profile>\...)
    [Parameter(Mandatory)][string]$Output,      # DOTS results go to <Output>\dots\<Profile>\ (never mixed with the GameObject runs)
    [string[]]$Scenes = @('city-0100','city-0500','city-1000','city-2000','city-4096'),
    [string]$Editor = 'C:\Program Files\Unity\Hub\Editor\6000.6.11f1\Editor\Unity.exe'
)
# Strictly sequential: build the DOTS player (Unity batch, exit code checked), then run each scene alone through run_sequence.ps1 (RAM/stall watchdog).
# The DOTS project reuses the GameObject benchmark's import code (CityBenchBuild.cs, CityBench*.cs, AssetForge importer): copied in at build time, not forked.
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$bench = Join-Path (Split-Path $here) 'unity-benchmark'
$export = Join-Path (Split-Path $here) 'unity-export'
$Output = [IO.Path]::GetFullPath($Output)
$dotsOut = Join-Path $Output 'dots'
$root = Join-Path $dotsOut $Profile
$player = Join-Path $root 'player\AssetForgeBench.exe'
New-Item -ItemType Directory -Force $root | Out-Null
$log = Join-Path $root 'build.log'

if (!(Test-Path $player)) {
    # The Unity project lives at a SHORT path: Library\PackageCache paths of the Entities packages exceed Windows' 260-character limit under the long results folder
    # (that made even rmdir fail). Results (player, runs, logs) stay under $Output.
    $project = "C:\afb\dots-$Profile"
    if (Test-Path $project) {
        # robocopy-mirror an empty folder over it: the only reliable way to delete very long paths on Windows
        $empty = Join-Path $env:TEMP 'afb-empty'
        New-Item -ItemType Directory -Force $empty | Out-Null
        robocopy $empty $project /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
        Remove-Item $project -Force -ErrorAction SilentlyContinue
        if (Test-Path $project) { throw "Could not remove the previous DOTS project at $project" }
    }
    New-Item -ItemType Directory -Force (Split-Path $project) | Out-Null
    New-Item -ItemType Directory -Force $project, (Split-Path $player) | Out-Null
    Copy-Item -Recurse -Force (Join-Path $here 'Assets'), (Join-Path $here 'Packages') $project
    # Same ProjectSettings as the GameObject benchmark (quality, graphics, player) so the two architectures differ only in their runtime
    Copy-Item -Recurse -Force (Join-Path $bench 'ProjectSettings') $project
    # Shared GameObject-benchmark import code: identical files copied in, not a fork
    New-Item -ItemType Directory -Force (Join-Path $project 'Assets\Editor\Shared'), (Join-Path $project 'Assets\Shared') | Out-Null
    Copy-Item -Force (Join-Path $bench 'Assets\Editor\CityBenchBuild.cs') (Join-Path $project 'Assets\Editor\Shared\CityBenchBuild.cs')
    foreach ($f in 'CityBench.cs','CityBenchScene.cs') { Copy-Item -Force (Join-Path $bench "Assets\$f") (Join-Path $project "Assets\Shared\$f") }
    $integration = Join-Path $project 'Assets\AssetForgeIntegration'
    New-Item -ItemType Directory -Force $integration | Out-Null
    Copy-Item -Force -Recurse (Join-Path $export 'Editor'), (Join-Path $export 'Runtime') $integration
    # Unity Entities packages come from the Unity install (6.6.0), declared in Packages/manifest.json
    $envs = @{
        ASSETFORGE_PACKAGES = (Resolve-Path -LiteralPath $InputRoot).Path
        ASSETFORGE_BENCH_MOTION = (Resolve-Path -LiteralPath $InputRoot).Path
        ASSETFORGE_BENCH_PROFILE = $Profile
        ASSETFORGE_BENCH_CASES = (Resolve-Path -LiteralPath (Join-Path $bench 'city-loads.json')).Path
        ASSETFORGE_PLAYER = $player
        ASSETFORGE_BENCH_ALLOW_PARTIAL = '1'
    }
    foreach ($k in $envs.Keys) { Set-Item "env:$k" $envs[$k] }
    "$(Get-Date -Format s) dots build $Profile" | Add-Content (Join-Path $root 'pipeline.log')
    # Unity.exe returns immediately when called with &; wait for the real process and take its real exit code.
    $proc = Start-Process -FilePath $Editor -Wait -PassThru -ArgumentList @('-batchmode', '-nographics', '-buildTarget', 'Win64', '-projectPath', ('"' + $project + '"'), '-executeMethod', 'DotsBenchBuild.Build', '-logFile', ('"' + $log + '"'))
    $code = $proc.ExitCode
    foreach ($k in $envs.Keys) { Remove-Item "env:$k" -ErrorAction SilentlyContinue }
    if ($code -ne 0 -or !(Test-Path $player)) { throw "DOTS build failed (exit $code). Log: $log" }
}

"$(Get-Date -Format s) dots measure $Profile" | Add-Content (Join-Path $root 'pipeline.log')
& (Join-Path $bench 'run_sequence.ps1') -Output $dotsOut -Profile $Profile -Scenes $Scenes -RunPrefix dots
if ($LASTEXITCODE -ne 0) { throw "DOTS sequence failed for $Profile" }
"$(Get-Date -Format s) dots done $Profile" | Add-Content (Join-Path $root 'pipeline.log')
