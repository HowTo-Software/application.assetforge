[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$InputRoot,     # <InputRoot>\{light,p5k,p10k,p20k} asset packages (same input as the GameObject benchmark)
    [Parameter(Mandatory)][string]$Output,       # <Output>\<profile> GameObject runs, <Output>\dots\<profile> DOTS runs
    [string[]]$GameObjectProfiles = @('p5k','p10k','p20k'),
    [string[]]$DotsProfiles = @('light','p5k','p10k','p20k'),
    # Scenes accepted as NOT measurable on this PC because the RAM watchdog aborted them (documented limit, never a silent skip): 'go:<profile>:<scene>' or 'dots:<profile>:<scene>'.
    # The accepted scene must have a recorded aborted_memory row in sequence.csv; anything else (any other scene, any other failure) still stops the sequence.
    [string[]]$AcceptedMemoryLimit = @('go:p20k:city-4096'),
    [double]$MinFreeGb = 3.0,
    [string]$Editor = 'C:\Program Files\Unity\Hub\Editor\6000.6.11f1\Editor\Unity.exe'
)
# Persistent, resumable orchestrator for the intermediate-profile and DOTS/ECS benchmark sequence.
#   * Strictly sequential: one stage at a time; a stage never starts while a Unity or player process is alive (concurrent loads invalidate measurements).
#   * Checkpoints: <Output>\orchestrator\state.json. A stage marked done AND still valid on re-check is skipped, so valid measurements are not repeated.
#   * Validation after every stage: exit codes, sequence.csv status, complete.txt, exact frame-row counts, no exceptions in player logs, and an animation check
#     (the NPC clips must move the skin in GameObject; the baked VAT must move in DOTS).
#   * Any failure stops the sequence; results of earlier, validated stages are kept.
#   * Resume: run the same command again after an interruption.
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$dotsDir = Join-Path (Split-Path $here) 'unity-dots-benchmark'
$Output = [IO.Path]::GetFullPath($Output)
$orch = Join-Path $Output 'orchestrator'
New-Item -ItemType Directory -Force $orch | Out-Null
$logFile = Join-Path $orch 'orchestrator.log'
$stateFile = Join-Path $orch 'state.json'
$state = @{}
if (Test-Path $stateFile) {
    (Get-Content $stateFile -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $state[$_.Name] = $_.Value }
}
$sceneNames = @('city-0100','city-0500','city-1000','city-2000','city-4096')
$frames = 600
$goModes = 5      # native, no-lods, instancing, occlusion, narrow-frustum
$dotsModes = 3    # native, no-lods, narrow-frustum (instancing/occlusion are not applicable to Entities Graphics)

function Scenes-For([string]$kind, [string]$profile) { $sceneNames | Where-Object { $AcceptedMemoryLimit -notcontains "${kind}:${profile}:$_" } }
function Log([string]$message) { $line = "$(Get-Date -Format s) $message"; Add-Content $logFile $line; Write-Host $line }
function Save-State { $state | ConvertTo-Json -Depth 4 | Set-Content $stateFile -Encoding utf8 }
function Free-Gb { [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB, 2) }
function Assert($condition, [string]$message) { if (-not $condition) { throw "VALIDATION FAILED: $message" } }

function Wait-Idle {
    $deadline = (Get-Date).AddMinutes(30)
    while ((Get-Process -Name AssetForgeBench, Unity -ErrorAction SilentlyContinue) -or (Get-CimInstance Win32_Process -Filter "Name like 'powershell%'" | Where-Object { $_.CommandLine -match 'run_profile_pipeline|run_sequence|run_dots|run_windows' -and $_.ProcessId -ne $PID })) {
        if ((Get-Date) -gt $deadline) { throw 'Another Unity or player process is still alive after 30 min; refusing to start a stage.' }
        Start-Sleep -Seconds 15
    }
    $deadline = (Get-Date).AddMinutes(10)
    while ((Free-Gb) -lt $MinFreeGb) {
        if ((Get-Date) -gt $deadline) { throw "Free RAM stayed below $MinFreeGb GB for 10 min." }
        Start-Sleep -Seconds 15
    }
    Log "idle check ok: free RAM $(Free-Gb) GB"
}

function Validate-Sequence([string]$seqDir, [string]$prefix, [int]$modes, [string[]]$scenes, [string[]]$accepted = @()) {
    $seq = Join-Path $seqDir 'sequence.csv'
    Assert (Test-Path $seq) "missing $seq"
    $rows = Import-Csv $seq
    foreach ($scene in $accepted) {
        $row = $rows | Where-Object { $_.scene -eq $scene } | Select-Object -Last 1
        Assert ($row -and $row.status -eq 'aborted_memory') "accepted limit for $scene needs a recorded aborted_memory row, found '$($row.status)'"
    }
    foreach ($scene in $scenes) {
        $row = $rows | Where-Object { $_.scene -eq $scene } | Select-Object -Last 1
        Assert ($row -and $row.status -eq 'ok') "$scene status is '$($row.status)' $($row.note)"
        $dir = Join-Path $seqDir "runs\$prefix-$scene"
        Assert (Test-Path (Join-Path $dir 'complete.txt')) "$scene has no complete.txt"
        $frameRows = @(Import-Csv (Join-Path $dir 'frames.csv') | Where-Object { $_.scenario -eq $scene }).Count
        Assert ($frameRows -eq $frames * $modes) "$scene has $frameRows frame rows, expected $($frames * $modes)"
        $errors = Select-String -Path (Join-Path $dir 'player.log') -Pattern 'NullReferenceException|Exception:' -ErrorAction SilentlyContinue
        if ($errors) { throw "VALIDATION FAILED: $scene player.log has exceptions: $(@($errors)[0].Line)" }
    }
}

function Run-UnityBatch([string]$project, [string]$scenes, [string]$out, [string]$method) {
    $env:ASSETFORGE_AUDIT_SCENES = $scenes
    $env:ASSETFORGE_AUDIT_OUT = $out
    try {
        # Unity.exe is a GUI-subsystem program: calling it with & returns at once, so wait for the real process and read its real exit code.
        $proc = Start-Process -FilePath $Editor -Wait -PassThru -ArgumentList @('-batchmode', '-nographics', '-projectPath', ('"' + $project + '"'), '-executeMethod', $method, '-logFile', ('"' + $out + '.log"'))
        $code = $proc.ExitCode
    } finally {
        Remove-Item env:ASSETFORGE_AUDIT_SCENES, env:ASSETFORGE_AUDIT_OUT -ErrorAction SilentlyContinue
    }
    Assert ($code -eq 0) "$method exited with $code (log: $out.log)"
}

function Stage([string]$name, [scriptblock]$work, [scriptblock]$validate) {
    if ($state[$name] -eq 'done') {
        try { & $validate; Log "skip $name (checkpoint still valid)"; return }
        catch { Log "checkpoint for $name no longer valid: $($_.Exception.Message); rerunning" }
    }
    Log "START $name"
    $state[$name] = 'running'; Save-State
    try {
        Wait-Idle
        & $work
        & $validate
        $state[$name] = 'done'; Save-State
        Log "DONE $name (validated)"
    }
    catch {
        $state[$name] = 'failed'; Save-State
        Log "FAILED $name : $($_.Exception.Message)"
        throw
    }
}

try {
    foreach ($p in $GameObjectProfiles) {
        $profileDir = Join-Path $Output $p
        Stage "gameobject:$p" {
            & (Join-Path $here 'run_profile_pipeline.ps1') -Profile $p -InputRoot $InputRoot -Output $Output -Scenes (Scenes-For 'go' $p)
        } {
            Validate-Sequence $profileDir 'p5' $goModes (Scenes-For 'go' $p) ($sceneNames | Where-Object { $AcceptedMemoryLimit -contains "go:${p}:$_" })
            $anim = Join-Path $profileDir 'animation-check.json'
            Run-UnityBatch (Join-Path $profileDir 'project') ((Scenes-For 'go' $p) -join ',') $anim 'CityBenchAnimationCheck.Run'
            $report = Get-Content $anim -Raw | ConvertFrom-Json
            Assert ($report.allMove -eq $true) "NPC clips do not move the skin in $p ($anim)"
        }
    }
    foreach ($p in $DotsProfiles) {
        $dotsProfileDir = Join-Path $Output "dots\$p"
        Stage "dots:$p" {
            & (Join-Path $dotsDir 'run_dots.ps1') -Profile $p -InputRoot $InputRoot -Output $Output -Scenes (Scenes-For 'dots' $p)
        } {
            Validate-Sequence $dotsProfileDir 'dots' $dotsModes (Scenes-For 'dots' $p) ($sceneNames | Where-Object { $AcceptedMemoryLimit -contains "dots:${p}:$_" })
            $info = Join-Path $dotsProfileDir 'player\dots-build-info.txt'
            Assert (Test-Path $info) "missing $info"
            $motion = (Select-String -Path $info -Pattern '^npc_vat_max_motion_m=(.+)$').Matches[0].Groups[1].Value
            Assert ([double]::Parse($motion, [Globalization.CultureInfo]::InvariantCulture) -gt 0) "NPC VAT has no motion ($motion m)"
        }
    }
    $results = Join-Path $here 'results\intermediate'
    Stage 'consolidate' {
        foreach ($p in $GameObjectProfiles) {
            $runs = Get-ChildItem (Join-Path $Output "$p\runs") -Directory | Where-Object { Test-Path (Join-Path $_.FullName 'complete.txt') }
            $args = @('--out', (Join-Path $results $p))
            foreach ($r in $runs) { $args += @('--run', "$($r.Name)=$($r.FullName)") }
            & python (Join-Path $here 'consolidate.py') @args
            if ($LASTEXITCODE -ne 0) { throw "consolidate failed for $p" }
        }
    } {
        foreach ($p in $GameObjectProfiles) { Assert (Test-Path (Join-Path $results $p)) "consolidation output missing for $p" }
    }
    Log 'SEQUENCE COMPLETE'
}
catch { Log "SEQUENCE STOPPED: $($_.Exception.Message)"; exit 1 }
exit 0
