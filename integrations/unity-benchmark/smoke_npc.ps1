[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$InputRoot,
    [Parameter(Mandatory)][string]$Output,
    [Parameter(Mandatory)][string]$Project,                 # an existing, already-imported Unity project of the benchmark (its Library is reused to avoid a full reimport)
    [string[]]$Profiles = @('p5k','p10k','p20k'),
    [string[]]$Controls = @('light'),                        # profiles known to work: they must keep passing (proves the fix did not change them)
    [string]$Editor = 'C:\Program Files\Unity\Hub\Editor\6000.6.11f1\Editor\Unity.exe'
)
# Step 4 and 5 of the NPC fix: (4) validate the NPC of each profile with the real importer path; (5) smoke test one animated NPC in a COMPILED player.
# Everything runs one process at a time. Any failure stops the script (non-zero exit) and nothing later is started.
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$Output = [IO.Path]::GetFullPath($Output)
$Project = [IO.Path]::GetFullPath($Project)
$out = Join-Path $Output 'smoke'
New-Item -ItemType Directory -Force $out | Out-Null
$all = @($Controls) + @($Profiles)

function Run-Unity([string]$method, [string]$log) {
    if (Get-Process Unity, AssetForgeBench, AssetForgeSmoke -ErrorAction SilentlyContinue) { throw 'Another Unity/player process is running; refusing to start (no concurrent loads).' }
    $p = Start-Process -FilePath $Editor -Wait -PassThru -ArgumentList @('-batchmode', '-nographics', '-projectPath', ('"' + $Project + '"'), '-executeMethod', $method, '-logFile', ('"' + $log + '"'))
    if ($p.ExitCode -ne 0) { throw "$method failed (exit $($p.ExitCode)); log $log" }
}

# Updated shared sources into the project (identical files to the repo)
Copy-Item -Force (Join-Path $here 'Assets\Editor\CityBenchBuild.cs'), (Join-Path $here 'Assets\Editor\CityBenchSmokeBuild.cs'), (Join-Path $here 'Assets\Editor\CityBenchClipInspect.cs') (Join-Path $Project 'Assets\Editor\')
Copy-Item -Force (Join-Path $here 'Assets\CityBenchSmoke.cs') (Join-Path $Project 'Assets\')

$env:ASSETFORGE_BENCH_MOTION = (Resolve-Path -LiteralPath $InputRoot).Path
try {
    # 4) validation of every profile's NPC with the real import path
    # one clean Unity process per profile (no state shared between imports)
    foreach ($p in $all) {
        $env:ASSETFORGE_VALIDATE_PROFILES = $p
        $env:ASSETFORGE_AUDIT_OUT = Join-Path $out "npc-validate-$p.json"
        Remove-Item $env:ASSETFORGE_AUDIT_OUT -ErrorAction SilentlyContinue
        try { Run-Unity 'CityBenchSmokeBuild.Validate' (Join-Path $out "npc-validate-$p.log") } catch { $failed = $_.Exception.Message }
        if (Test-Path $env:ASSETFORGE_AUDIT_OUT) {
            $r = (Get-Content $env:ASSETFORGE_AUDIT_OUT -Raw | ConvertFrom-Json).profiles[0]
            "{0}: states=[{1}] walk={2} run={3} verts={4} tris={5} bones={6} walkMotion={7:N3} runMotion={8:N3} {9}" -f $r.profile, $r.states, $r.walkState, $r.runState, $r.vertices, $r.triangles, $r.bones, $r.walkMaxVertexMove, $r.runMaxVertexMove, $r.error
        }
        if ($failed) { throw "NPC validation failed for ${p}: $failed" }
    }

    # 5) smoke test in the compiled player, one profile at a time
    foreach ($p in $all) {
        $dir = Join-Path $out $p
        New-Item -ItemType Directory -Force $dir | Out-Null
        $exe = Join-Path $dir 'player\AssetForgeSmoke.exe'
        $env:ASSETFORGE_BENCH_PROFILE = $p
        $env:ASSETFORGE_PLAYER = $exe
        Run-Unity 'CityBenchSmokeBuild.Build' (Join-Path $dir 'build.log')
        if (!(Test-Path $exe)) { throw "Smoke player missing for $p" }
        $env:ASSETFORGE_BENCH_OUTPUT = $dir
        Remove-Item (Join-Path $dir 'smoke.json') -ErrorAction SilentlyContinue
        $proc = Start-Process -FilePath $exe -Wait -PassThru -ArgumentList @('-force-d3d11', '-screen-fullscreen', '0', '-screen-width', '640', '-screen-height', '360', '-logFile', ('"' + (Join-Path $dir 'player.log') + '"'))
        if (!(Test-Path (Join-Path $dir 'smoke.json'))) { throw "Smoke player for $p wrote no smoke.json (exit $($proc.ExitCode)); see $dir\player.log" }
        $s = Get-Content (Join-Path $dir 'smoke.json') -Raw | ConvertFrom-Json
        foreach ($c in $s.clips) { "{0} smoke {1}: state={2} playing={3} timeAdvances={4} bonesMove={5} (maxAngle {6:N1} deg, maxTravel {7:N4})" -f $p, $c.clip, $c.stateFound, $c.isPlaying, $c.timeAdvances, $c.bonesMove, $c.maxBoneAngleDegrees, $c.maxBoneTravel }
        "{0} smoke: passed={1} visible={2} verts={3} tris={4} bones={5} exit={6}" -f $p, $s.passed, $s.skinnedRendererVisibleAtEnd, $s.meshVertices, $s.meshTriangles, $s.bones, $proc.ExitCode
        if (-not $s.passed -or $proc.ExitCode -ne 0) { throw "Smoke test FAILED for $p" }
    }
    'SMOKE OK: ' + ($all -join ', ')
}
finally {
    Remove-Item env:ASSETFORGE_VALIDATE_PROFILES, env:ASSETFORGE_AUDIT_OUT, env:ASSETFORGE_BENCH_PROFILE, env:ASSETFORGE_PLAYER, env:ASSETFORGE_BENCH_OUTPUT, env:ASSETFORGE_BENCH_MOTION -ErrorAction SilentlyContinue
}
