"""Summarize complete graphics runs and compare matching baseline/light cases."""

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def read_rows(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, skipinitialspace=True))


def load(path):
    environment = (path / "environment.txt").read_text(encoding="utf-8").splitlines()
    if len(environment) != 8 or environment[2].lower() == "null" or not (path / "complete.txt").is_file():
        raise ValueError(f"Missing a completed Unity graphics run in {path}")
    profile = environment[5]
    scenes = {}
    for row in read_rows(path / "scenes.csv"):
        key = f"{row['scenario']}/{row['mode']}"
        if key in scenes or row["profile"] != profile:
            raise ValueError(f"Invalid or duplicate scene record: {key}")
        scenes[key] = row
    frames = defaultdict(list)
    for row in read_rows(path / "frames.csv"):
        key = f"{row['scenario']}/{row['mode']}"
        if key not in scenes or row["profile"] != profile or row["instances"] != scenes[key]["instances"]:
            raise ValueError(f"Frame does not match a scene record: {key}")
        frames[key].append(row)
    if not scenes or scenes.keys() != frames.keys():
        raise ValueError("Some Unity cases have no frame samples.")

    device = path / "nvidia-device-memory.csv"
    windows = path / "windows-gpu-memory.csv"
    process_gpu = [(datetime.fromisoformat(row["timestamp_utc"]), int(row["dedicated_bytes"]), int(row["shared_bytes"]))
                   for row in read_rows(windows)] if windows.is_file() else []
    telemetry = defaultdict(list)
    if device.is_file():
        for row in read_rows(device):
            if row["device_used_mib"].isdigit():
                stamp = datetime.strptime(row["timestamp_utc"], "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=timezone.utc)
                telemetry[row["gpu_uuid"]].append((stamp, int(row["device_used_mib"])))
    report = {}
    for key, rows in frames.items():
        if [int(row["frame"]) for row in rows] != list(range(600)):
            raise ValueError(f"Missing or duplicate frames in {key}")
        times = sorted(float(row["frame_ms"]) for row in rows)
        if min(times) <= 0 or not all(map(math.isfinite, times)):
            raise ValueError(f"Invalid frame time in {key}")
        info = scenes[key]
        start, end = [datetime.fromisoformat(info[field]) for field in ("start_utc", "end_utc")]
        samples = {
            "instances": int(info["instances"]), "frames": len(times),
            "mean_fps": 1000 / statistics.mean(times),
            "one_percent_low_fps": 1000 / statistics.mean(times[-math.ceil(.01 * len(times)):]),
            "p50_frame_ms": statistics.median(times), "p95_frame_ms": times[math.ceil(.95 * len(times)) - 1],
            "p99_frame_ms": times[math.ceil(.99 * len(times)) - 1],
            "frustum_inside": int(info["frustum_inside"]), "frustum_outside": int(info["frustum_outside"]),
            "occlusion_data_bytes": int(info["occlusion_data_bytes"]),
            "animated_npcs": int(info["animated_npcs"]), "moving_vehicles": int(info["moving_vehicles"]),
            "peak_device_used_mib": {gpu: max((value for stamp, value in readings if start <= stamp <= end), default=None)
                                     for gpu, readings in telemetry.items()},
        }
        for index, name in ((1, "dedicated"), (2, "shared")):
            samples[f"peak_windows_gpu_{name}_bytes"] = max(
                (row[index] for row in process_gpu if start <= row[0] <= end), default=None)
        for metric in ("draw_calls", "batches", "instanced_draw_calls", "rendered_triangles", "unity_used_bytes",
                       "process_rss_bytes", "gfx_driver_bytes", "texture_bytes"):
            values = [int(row[metric]) for row in rows if row[metric] != ""]
            samples[f"peak_{metric}"] = max(values, default=None)
            if metric in ("draw_calls", "batches", "instanced_draw_calls"):
                samples[f"mean_{metric}"] = statistics.mean(values) if values else None
        report[key] = samples
    return {"environment": environment, "scenarios": report}


def compare(current, light):
    first, second = current["environment"], light["environment"]
    if first[:5] != second[:5] or first[6:] != second[6:] or [first[5], second[5]] != ["current", "light"]:
        raise ValueError("Compare current then light using the same Unity, device, backend and resolution.")
    if current["scenarios"].keys() != light["scenarios"].keys():
        raise ValueError("The graphics runs did not exercise the same set of cases.")
    changes = {}
    for key, base in current["scenarios"].items():
        candidate = light["scenarios"][key]
        if any(base[name] != candidate[name] for name in ("instances", "animated_npcs", "moving_vehicles", "frames")):
            raise ValueError(f"Scenario composition differs: {key}")
        changes[key] = {name: candidate[name] - base[name] for name in (
            "mean_fps", "one_percent_low_fps", "p95_frame_ms", "mean_draw_calls", "peak_process_rss_bytes",
            "peak_gfx_driver_bytes", "peak_windows_gpu_dedicated_bytes", "peak_windows_gpu_shared_bytes")
                        if candidate[name] is not None and base[name] is not None}
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("current", type=Path)
    parser.add_argument("light", type=Path, nargs="?")
    args = parser.parse_args()
    current = load(args.current)
    report = current
    if args.light:
        light = load(args.light)
        report = {"current": current, "light": light, "light_minus_current": compare(current, light)}
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
