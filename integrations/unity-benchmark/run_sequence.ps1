[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Output,
    [ValidatePattern('^(current|light|p[0-9]{1,3}k)$')][string]$Profile = 'current',
    [string[]]$Scenes = @('city-0500','city-1000','city-2000','city-4096'),
    [string]$RunPrefix = 'full',
    [double]$MinFreeGb = 0.7,        # abort the player (never Windows) below this much free RAM
    [int]$StallMinutes = 12,         # abort the player if frames.csv does not grow for this long
    [switch]$Utilization,            # pass through: sample CPU/GPU utilisation (adds a little overhead)
    [switch]$ContinueOnFailure       # legacy behaviour: keep running later scenes after a failed one. DEFAULT IS TO STOP: a failed scene means the cause must be fixed first.
)
# Runs the scenes ONE AT A TIME (separate RunId each, so every scene is its own checkpoint) with a RAM / stall watchdog.
# Writes <Output>\<Profile>\sequence.csv: scene,status,seconds,min_free_gb,note   (status: ok | aborted_memory | aborted_stall | failed)
$ErrorActionPreference = 'Stop'
$Output = [IO.Path]::GetFullPath($Output)
$runner = Join-Path $PSScriptRoot 'run_windows.ps1'
$seq = Join-Path $Output "$Profile\sequence.csv"
if (!(Test-Path $seq)) { 'scene,status,seconds,min_free_gb,note' | Set-Content $seq -Encoding ascii }
function Free-Gb { [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB, 2) }

foreach ($scene in $Scenes) {
    $runId = "$RunPrefix-$scene"
    $dir = Join-Path $Output "$Profile\runs\$runId"
    if (Test-Path (Join-Path $dir 'complete.txt')) { "$scene already complete: skipping"; continue }
    if (Test-Path $dir) { Move-Item $dir ($dir + '_incomplete_' + (Get-Date -Format 'HHmmss')) }   # never reuse a partial measurement
    $cmd = "& '$runner' -Mode run -Profile $Profile -Output '$Output' -RunId $runId -Scenes $scene" + $(if ($Utilization) { ' -Utilization' } else { '' })
    $t0 = Get-Date
    $p = Start-Process powershell.exe -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-Command',('"' + $cmd + '"')) -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput "$Output\$Profile\run_$runId.out.txt" -RedirectStandardError "$Output\$Profile\run_$runId.err.txt"
    $minFree = 999.0; $status = 'ok'; $note = ''; $lastSize = -1; $lastGrow = Get-Date
    while (!$p.HasExited) {
        Start-Sleep -Seconds 5
        $free = Free-Gb; if ($free -lt $minFree) { $minFree = $free }
        $frames = Join-Path $dir 'frames.csv'
        if (Test-Path $frames) {
            $size = (Get-Item $frames).Length
            if ($size -ne $lastSize) { $lastSize = $size; $lastGrow = Get-Date }
        }
        if ($free -lt $MinFreeGb) { $status = 'aborted_memory'; $note = "free RAM $free GB < $MinFreeGb" }
        elseif (((Get-Date) - $lastGrow).TotalMinutes -gt $StallMinutes -and (Test-Path $frames)) { $status = 'aborted_stall'; $note = "frames.csv stalled for $StallMinutes min" }
        if ($status -ne 'ok') {
            Get-Process AssetForgeBench -ErrorAction SilentlyContinue | Stop-Process -Force
            break
        }
    }
    $p.WaitForExit(60000) | Out-Null
    if ($status -eq 'ok' -and !(Test-Path (Join-Path $dir 'complete.txt'))) { $status = 'failed'; $note = (Get-Content "$Output\$Profile\run_$runId.err.txt" -Raw -ErrorAction SilentlyContinue) -replace '[\r\n,]+',' ' }
    ('{0},{1},{2},{3},{4}' -f $scene, $status, [int]((Get-Date) - $t0).TotalSeconds, $minFree, $note) | Add-Content $seq -Encoding ascii
    "$scene -> $status ($([int]((Get-Date)-$t0).TotalSeconds) s, min free RAM $minFree GB) $note"
    if ($status -ne 'ok' -and -not $ContinueOnFailure) {
        # A failed scene stops the whole profile: later scenes would only repeat the same failure (or hide it) and waste the machine.
        "STOP: $scene ended as $status; the remaining scenes of $Profile were NOT started. Fix the cause, then run again (completed scenes are skipped)."
        exit 1
    }
    if ($status -eq 'aborted_memory') { Start-Sleep -Seconds 20 }   # let Windows recover before the next scene
}
exit 0
