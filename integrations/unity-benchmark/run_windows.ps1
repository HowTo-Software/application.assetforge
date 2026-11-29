[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('build','run')][string]$Mode,
    [Parameter(Mandatory)][string]$Output,
    [ValidatePattern('^(current|light|p[0-9]{1,3}k)$')][string]$Profile = 'current',
    [string]$Editor,
    [string]$Project,
    [string]$Packages,
    [string]$Motion,
    [string]$RunId = (Get-Date -Format 'yyyyMMdd-HHmmss'),
    [string]$Cases = (Join-Path $PSScriptRoot 'city-loads.json'),
    [string]$Scenes,
    [string]$Modes,
    [switch]$AllowPartial,
    [switch]$Utilization, # also sample CPU % of the player process and GPU 3D-engine % (WMI, every 2 s) into windows-utilization.csv; adds a little sampling overhead, so keep it off for the official FPS runs
    [switch]$PlayerOnly   # rebuild only the player from the scenes/occlusion data already in the project (no re-import, no re-bake)
)
$ErrorActionPreference = 'Stop'
$Output = [IO.Path]::GetFullPath($Output)
$root = Join-Path $Output $Profile
New-Item -ItemType Directory -Force $root | Out-Null
$player = Join-Path $root 'player\AssetForgeBench.exe'

function Start-BenchProcess($file, [string[]]$arguments, [hashtable]$environment, [switch]$Background) {
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $file
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $Background.IsPresent
    $info.Arguments = ($arguments | ForEach-Object { '"' + $_ + '"' }) -join ' '
    foreach ($key in $environment.Keys) {
        if ($environment[$key]) { $info.EnvironmentVariables[$key] = $environment[$key] }
        else { $info.EnvironmentVariables.Remove($key) }
    }
    [Diagnostics.Process]::Start($info)
}

if ($Mode -eq 'build') {
    if (!$Editor) {
        $Editor = Get-ChildItem "$env:ProgramFiles\Unity\Hub\Editor" -Directory |
            Where-Object { (Test-Path (Join-Path $_.FullName 'Editor\Unity.exe')) -and $_.Name -match '^6000\.' } |
            Sort-Object { [version]($_.Name -replace 'f\d+.*$','') } -Descending |
            Select-Object -First 1 -ExpandProperty FullName
        if ($Editor) { $Editor = Join-Path $Editor 'Editor\Unity.exe' }
    }
    if (!$Editor -or !(Test-Path $Editor -PathType Leaf)) { throw 'Unity 6 não encontrado. Informe -Editor.' }
    $Editor = (Resolve-Path -LiteralPath $Editor).Path
    if (!(Test-Path (Join-Path (Split-Path $Editor) 'Data\PlaybackEngines\windowsstandalonesupport'))) {
        throw 'Windows Standalone Build Support não encontrado.'
    }
    $project = if ($Project) { (Resolve-Path -LiteralPath $Project).Path } else { Join-Path $root 'project' }
    $integration = Join-Path $project 'Assets\AssetForgeIntegration'
    New-Item -ItemType Directory -Force $project, (Split-Path $player) | Out-Null
    foreach ($folder in 'Assets', 'Packages', 'ProjectSettings') {
        Copy-Item -Force -Recurse (Join-Path $PSScriptRoot $folder) $project
    }
    New-Item -ItemType Directory -Force $integration | Out-Null
    $export = Join-Path (Split-Path $PSScriptRoot) 'unity-export'
    Copy-Item -Force -Recurse (Join-Path $export 'Editor'), (Join-Path $export 'Runtime') $integration
    $version = (Get-Item $Editor).VersionInfo.ProductVersion -split '_',2 | Select-Object -First 1
    Set-Content -Encoding ascii (Join-Path $project 'ProjectSettings\ProjectVersion.txt') "m_EditorVersion: $version"
    $templates = Join-Path (Split-Path $Editor) 'Data\Resources\PackageManager\ProjectTemplates'
    $urpTemplate = Get-ChildItem -LiteralPath $templates -Filter 'com.unity.template.urp-blank-*.tgz' |
        Select-Object -First 1
    if ($urpTemplate) {
        $templateManifest = tar.exe -xOf $urpTemplate.FullName 'package/ProjectData~/Packages/manifest.json' | Out-String | ConvertFrom-Json
        $urpVersion = $templateManifest.dependencies.'com.unity.render-pipelines.universal'
        if ($urpVersion) {
            $manifestPath = Join-Path $project 'Packages\manifest.json'
            $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
            $manifest.dependencies.'com.unity.render-pipelines.universal' = $urpVersion
            [IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 5))
        }
    }
    $log = Join-Path $root 'build.log'
    $envs = @{
        ASSETFORGE_PACKAGES = (Resolve-Path -LiteralPath $Packages).Path
        ASSETFORGE_BENCH_MOTION = (Resolve-Path -LiteralPath $Motion).Path
        ASSETFORGE_BENCH_PROFILE = $Profile
        ASSETFORGE_BENCH_CASES = (Resolve-Path -LiteralPath $Cases).Path
        ASSETFORGE_PLAYER = $player
        ASSETFORGE_BENCH_ALLOW_PARTIAL = $(if ($AllowPartial) { '1' })
        ASSETFORGE_BENCH_PLAYER_ONLY = $(if ($PlayerOnly) { '1' })
    }
    $p = Start-BenchProcess $Editor @('-batchmode','-nographics','-buildTarget','Win64','-projectPath',$project,
        '-executeMethod','CityBenchBuild.Build','-logFile',$log) $envs -Background
    $p.WaitForExit()
    if ($p.ExitCode -ne 0 -or !(Test-Path $player)) { throw "Build falhou. Log em $log" }
    Write-Output $player
    exit
}

if ($RunId -notmatch '^[a-zA-Z0-9_-]+$') { throw 'Identificador de execução inválido.' }
if (!(Test-Path $player -PathType Leaf)) { throw "Player ausente em $player" }
$result = Join-Path $root "runs\$RunId"
if (Test-Path $result) { throw "A execução já existe em $result" }
New-Item -ItemType Directory -Force $result | Out-Null
$machine = [ordered]@{
    os = Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber
    cpu = Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors
    ram_modules = @(Get-CimInstance Win32_PhysicalMemory | Select-Object Capacity, ConfiguredClockSpeed)
    gpu = @(Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion)
}
$machine | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $result 'hardware.json') -Encoding UTF8
$hasGpuCounters = Get-CimClass -ClassName Win32_PerfRawData_GPUPerformanceCounters_GPUProcessMemory -ErrorAction SilentlyContinue
$envs = @{ ASSETFORGE_BENCH_OUTPUT = $result; ASSETFORGE_BENCH_MODES = $Modes; ASSETFORGE_BENCH_SCENES = $Scenes }
$p = Start-BenchProcess $player @('-force-d3d11','-screen-fullscreen','0','-screen-width','1920','-screen-height','1080',
    '-logFile',(Join-Path $result 'player.log')) $envs
$ram = [IO.StreamWriter]::new((Join-Path $result 'windows-process-memory.csv'))
$gpu = if ($hasGpuCounters) { [IO.StreamWriter]::new((Join-Path $result 'windows-gpu-memory.csv')) }
$util = if ($Utilization) { [IO.StreamWriter]::new((Join-Path $result 'windows-utilization.csv')) }
$logical = (Get-CimInstance Win32_Processor | Measure-Object NumberOfLogicalProcessors -Sum).Sum
try {
    $ram.WriteLine('timestamp_utc,rss_bytes')
    if ($gpu) { 
        $gpu.WriteLine('timestamp_utc,dedicated_bytes,shared_bytes')
    }
    if ($util) { $util.WriteLine('timestamp_utc,process_cpu_percent_of_one_core,logical_cores,gpu_3d_engine_percent,gpu_all_engines_percent') }
    while (!$p.WaitForExit(2000)) {
        $p.Refresh()
        $timestamp = [DateTimeOffset]::UtcNow
        $ram.WriteLine(('{0:O},{1}' -f $timestamp, $p.WorkingSet64))
        $ram.Flush()
        if ($util) {
            try {
                $cpuRow = Get-CimInstance Win32_PerfFormattedData_PerfProc_Process -Filter "IDProcess=$($p.Id)" -ErrorAction Stop
                $gpuRows = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -Filter "Name LIKE 'pid_$($p.Id)_%'" -ErrorAction Stop)
                $gpu3d = ($gpuRows | Where-Object { $_.Name -match 'engtype_3D$' } | Measure-Object UtilizationPercentage -Sum).Sum
                $gpuAll = ($gpuRows | Measure-Object UtilizationPercentage -Sum).Sum
                $util.WriteLine(('{0:O},{1},{2},{3},{4}' -f $timestamp, $cpuRow.PercentProcessorTime, $logical, $gpu3d, $gpuAll)); $util.Flush()
            } catch { }
        }
        if ($gpu) {
            $rows = @(Get-CimInstance -ClassName $hasGpuCounters.CimClassName -Filter "Name LIKE 'pid_$($p.Id)_%'")
            if ($rows.Count) {
                $dedicated = ($rows | Measure-Object DedicatedUsage -Sum).Sum
                $shared = ($rows | Measure-Object SharedUsage -Sum).Sum
                $gpu.WriteLine(('{0:O},{1},{2}' -f $timestamp, $dedicated, $shared))
                $gpu.Flush()
            }
        }
    }
}
finally {
    $ram.Dispose()
    if ($gpu) { $gpu.Dispose() }
    if ($util) { $util.Dispose() }
}
if ($p.ExitCode -ne 0 -or !(Test-Path (Join-Path $result 'complete.txt'))) {
    throw "Player não concluiu. Log em $result"
}
Write-Output $result
