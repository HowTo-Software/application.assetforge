#!/usr/bin/env bash
set -euo pipefail

mode="${1:?use stage, build or run}"
packages="$(realpath "${2:?point to the directory with building, npc and vehicle packages}")"
out="$(realpath -m "${3:?choose an output directory}")"
src="$(cd -- "$(dirname -- "$0")" && pwd)"
repo="$(cd -- "$src/../.." && pwd)"
profile="${4:-current}"
if [[ "$profile" != current && "$profile" != light ]]; then exit 2; fi
cases="$(realpath "${ASSETFORGE_BENCH_CASES_FILE:-$src/city-loads.json}")"
mkdir -p "$out"

case "$mode" in
  stage)
    : "${ASSETFORGE_WORKER_IMAGE:?set a local AssetForge worker image containing Blender}"
    docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp \
      -v "$packages:/packages:ro" -v "$repo:/source:ro" -v "$out:/out" \
      --entrypoint "${ASSETFORGE_BLENDER_BIN:-/opt/blender/blender}" "$ASSETFORGE_WORKER_IMAGE" \
      -b --python-exit-code 1 --python /source/integrations/unity-benchmark/stage_motion.py -- /packages /out/motion
    ;;
  build)
    : "${UNITY_EDITOR_IMAGE:?set a licensed Unity 6000.0.65f1 Linux Editor image with Linux Build Support}"
    test -d "$out/motion"
    docker run --rm --name assetforge-unity-benchmark-build \
      -e ASSETFORGE_PACKAGES=/packages -e ASSETFORGE_BENCH_MOTION=/out/motion \
      -e ASSETFORGE_BENCH_PROFILE="$profile" -e ASSETFORGE_BENCH_CASES=/cases.json \
      -e ASSETFORGE_PLAYER="/out/$profile/player/AssetForgeBench" -e ASSETFORGE_BENCH_ALLOW_PARTIAL \
      -v "$cases:/cases.json:ro" \
      -v "$packages:/packages:ro" -v "$src:/template:ro" -v "$src/../unity-export:/integration:ro" -v "$out:/out" \
      --entrypoint /bin/bash "$UNITY_EDITOR_IMAGE" -ec '
        project="/out/$ASSETFORGE_BENCH_PROFILE/project"
        mkdir -p "$project" "$(dirname "$ASSETFORGE_PLAYER")"
        cp -a /template/Assets /template/Packages /template/ProjectSettings "$project/"
        mkdir -p "$project/Assets/AssetForgeIntegration"
        cp -a /integration/Editor /integration/Runtime "$project/Assets/AssetForgeIntegration/"
        unity="${UNITY_BIN:-/opt/unity/Editor/Unity}"
        "$unity" -batchmode -nographics -projectPath "$project" \
          -executeMethod CityBenchBuild.Build -logFile "/out/$ASSETFORGE_BENCH_PROFILE/build.log"
        test -x "$ASSETFORGE_PLAYER"
      '
    ;;
  run)
    : "${UNITY_PLAYER_IMAGE:?set the player runtime image}"
    : "${DISPLAY:?select a GPU-backed X11 display on this Docker host}"
    : "${XAUTHORITY:?set the X11 access file for that display}"
    run_id="${ASSETFORGE_BENCH_RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}"
    [[ "$run_id" =~ ^[a-zA-Z0-9_-]+$ ]]
    result="$out/$profile/runs/$run_id"
    test -x "$out/$profile/player/AssetForgeBench"
    mkdir -p "$(dirname "$result")"
    mkdir "$result"
    docker run --rm --name assetforge-unity-benchmark-run --gpus "${ASSETFORGE_BENCH_GPU:-all}" --network none \
      -e DISPLAY -e XAUTHORITY=/display.auth -e NVIDIA_DRIVER_CAPABILITIES=graphics,display,utility,compute \
      -e ASSETFORGE_BENCH_OUTPUT=/results -e ASSETFORGE_BENCH_MODES -e ASSETFORGE_BENCH_SCENES \
      -e BENCH_VRAM_SAMPLE="${ASSETFORGE_BENCH_VRAM_SAMPLE:-0}" \
      -v "$out/$profile/player:/player:ro" -v "$result:/results" \
      -v "$XAUTHORITY:/display.auth:ro" -v /tmp/.X11-unix:/tmp/.X11-unix:ro \
      --entrypoint /bin/sh "$UNITY_PLAYER_IMAGE" -ec '
        if [ "$BENCH_VRAM_SAMPLE" = 1 ]; then
          printf "timestamp_utc,gpu_uuid,gpu_name,device_used_mib\n" > /results/nvidia-device-memory.csv
          TZ=UTC nvidia-smi --query-gpu=timestamp,uuid,name,memory.used --format=csv,noheader,nounits \
            -lms 1000 >> /results/nvidia-device-memory.csv 2>/results/nvidia-smi.log &
          sampler=$!
          trap "kill $sampler 2>/dev/null || true" EXIT
        fi
        /player/AssetForgeBench -force-vulkan -screen-fullscreen 0 -screen-width 1920 -screen-height 1080 -logFile /results/player.log
        test -s /results/complete.txt
      '
    ;;
  *) exit 2 ;;
esac
