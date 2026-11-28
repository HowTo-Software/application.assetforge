"""Validate the integrated preparation on archived masters, with resumable per-asset reports."""

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmark_retopology import category as archived_category

TARGETS = {"building": "8000,2400,600", "vehicle": "6000,1800,450", "npc": "4000,1200,300", "prop": "4000,1200,300"}


def run(source, args):
    name = source.parent.name
    folder = args.output / name
    result = folder / "quality.json"
    if result.is_file():
        report = json.loads(result.read_text(encoding="utf-8"))
        with source.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != report["master_sha256"]:
                raise ValueError(f"Master changed since the previous run: {name}")
        return name, report
    folder.mkdir(exist_ok=True)
    package = folder / "package"
    category = archived_category(name)
    command = [
        os.environ["BLENDER_BIN"], "-b", "-t", str(args.threads), "--python-exit-code", "1",
        "-P", str(Path(__file__).with_name("prepare_optimized.py")), "--", str(source), str(package),
        "--category", category, "--height-m", "1", "--lod-heights=0.50,0.16,0.04",
        "--triangle-targets", TARGETS[category], "--method", "auto", "--threads", str(args.threads),
        "--bake-size", str(args.bake_size), "--pixels", str(args.pixels),
    ]
    if args.impostor:
        command.append("--impostor")
    try:
        if not package.is_dir():
            with (folder / "blender.log").open("w", encoding="utf-8") as log:
                subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=args.timeout, check=True)
        shutil.copyfile(package / "quality.json", result)
        report = json.loads(result.read_text(encoding="utf-8"))
        if args.metrics_only:
            shutil.rmtree(package)
        print(name, [(item["status"], item["triangles"]) for item in report["levels"]], flush=True)
        return name, report
    except (OSError, subprocess.SubprocessError) as error:
        print(name, error, flush=True)
        return name, {"error": str(error)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("masters", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--pixels", type=int, default=512, help="Minimum source height in the QA camera")
    parser.add_argument("--bake-size", type=int, default=512)
    parser.add_argument("--impostor", action="store_true")
    parser.add_argument("--metrics-only", action="store_true")
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.masters.resolve()):
        parser.error("Choose an output outside the archive")
    sources = sorted(args.masters.glob("*/model.glb"))
    if not sources:
        parser.error("No archived master found")
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    scripts = Path(__file__).resolve().parent
    revision = hashlib.sha256()
    for name in ("benchmark_preparation.py", "prepare_optimized.py", "city_retopology.py", "city_proxy.py",
                 "city_quality.py", "lod_profile.py", "prepare_game.py", "optimize_master.py",
                 "category_geometry.py", "category_vehicle.py", "category_npc.py"):
        revision.update((scripts / name).read_bytes())
    revision.update((scripts.parents[1] / "pipeline/export/assetforge_export/ai_runner.py").read_bytes())
    for name in ("gltfpack", os.environ["BLENDER_BIN"]):
        with Path(shutil.which(name) or name).open("rb") as stream:
            revision.update(hashlib.file_digest(stream, "sha256").digest())
    manifest = {"fingerprint": revision.hexdigest(), "pixels": args.pixels, "bake_size": args.bake_size,
                "threads": args.threads, "impostor": args.impostor, "assets": [p.parent.name for p in sources],
                "targets": TARGETS}
    ledger = args.output / "run.json"
    if ledger.is_file() and json.loads(ledger.read_text(encoding="utf-8")) != manifest:
        parser.error("Pipeline or benchmark configuration changed. Use a new result directory.")
    if not ledger.is_file() and any(args.output.iterdir()):
        parser.error("The result directory must be empty for a new run.")
    ledger.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = dict(pool.map(lambda path: run(path, args), sources))
    (args.output / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    with (args.output / "lods.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("asset", "category", "level", "level_status", "candidate", "selected", "method",
                         "target", "triangles", "bytes", "primitives", "materials", "textures", "texture_rgba8_mip_bytes",
                         "pixels", "worst_iou", "worst_color_mae",
                         "worst_interior_missing", "worst_dark_patches", "issues", "package_seconds"))
        for name, report in results.items():
            for entry in report.get("levels", []):
                accepted = entry["accepted"]
                candidates = {item["id"]: item for item in entry["attempts"]}
                if accepted:
                    candidates[accepted["id"]] = accepted
                for item in candidates.values():
                    for pixels, views in (item.get("screen_scores") or {"": {}}).items():
                        scores = views.values()
                        writer.writerow((name, report["category"], entry["index"], entry["status"], item["id"],
                                         item is accepted, item["method"], entry["target"], item.get("triangles"),
                                         item.get("bytes"), item.get("primitives"), item.get("materials"), item.get("textures"),
                                         item.get("texture_rgba8_mip_bytes"), pixels,
                                         min((v["silhouette_iou"] for v in scores), default=None),
                                         max((v["color_mae"] for v in scores), default=None),
                                         max((v["interior_missing"] for v in scores), default=None),
                                         max((v["dark_patches"] for v in scores), default=None),
                                         "|".join(item["issues"]), report["seconds"]))
    return int(any("error" in report for report in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
