"""Compare two preparation batteries on identical masters and screen-size gates."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from optimize_master import inspect_glb


def measurements(entry, payload=None):
    selected = entry["accepted"]
    if selected is None:
        return {"status": entry["status"]}
    figures = {**selected, **(payload or {})}
    scores = [score for size in selected["gated_sizes"] for score in selected["screen_scores"][str(size)].values()]
    return {
        "status": entry["status"], "method": selected["method"], "triangles": entry["triangles"],
        "bytes": entry["bytes"], "materials": figures.get("materials"),
        "texture_rgba8_mip_bytes": figures.get("texture_rgba8_mip_bytes"),
        "silhouette_iou_min": min(v["silhouette_iou"] for v in scores),
        "color_mae_max": max(v["color_mae"] for v in scores),
    }


def package_payloads(folder):
    meta = json.loads((folder / "assetforge-import.json").read_text(encoding="utf-8"))
    metrics = {item["index"]: inspect_glb(folder / item["file"]) for item in meta["lods"]}
    if data := meta.get("impostor"):
        pixels = data["tile_size"] ** 2 * data["columns"] * data["rows"]
        metrics[3] = {"materials": 1, "texture_rgba8_mip_bytes": pixels * 4}
    return metrics


PAYLOAD_KEYS = ("materials", "textures", "unknown_texture_sizes", "texture_rgba8_mip_bytes")


def refresh_payloads(corpus, root, masters):
    for name, report in corpus.items():
        package = root / name / "package"
        seen = {}
        for level in report["levels"]:
            for candidate in level["attempts"] + ([level["accepted"]] if level["accepted"] else []):
                if filename := candidate.get("file"):
                    if filename not in seen:
                        seen[filename] = inspect_glb(package / filename)
                    candidate.update({key: seen[filename][key] for key in PAYLOAD_KEYS})
        if experiment := report.get("experiment"):
            if filename := experiment.get("file"):
                figures = inspect_glb(package / filename)
                experiment.update({key: figures[key] for key in PAYLOAD_KEYS})
        if masters:
            figures = inspect_glb(masters / name / "model.glb")
            report["master_payload"].update({key: figures[key] for key in PAYLOAD_KEYS})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("current", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline-package", action="append", default=[], metavar="MASTER=PATH")
    parser.add_argument("--current-packages", type=Path)
    parser.add_argument("--masters", type=Path)
    parser.add_argument("--enriched-results", type=Path)
    args = parser.parse_args()
    previous, current = (json.loads(path.read_text(encoding="utf-8")) for path in (args.baseline, args.current))
    if previous.keys() != current.keys():
        parser.error("The batteries must contain the same corpus.")
    baseline_metrics = {name: package_payloads(Path(path)) for name, path in
                        (value.split("=", 1) for value in args.baseline_package)}
    if args.current_packages:
        refresh_payloads(current, args.current_packages, args.masters)
    fields = ("status", "method", "triangles", "bytes", "materials", "texture_rgba8_mip_bytes",
              "silhouette_iou_min", "color_mae_max")
    summary = Counter()
    with args.output.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("asset", "category", "level", *(f"{era}_{key}" for era in ("baseline", "current") for key in fields)))
        for name, after in current.items():
            before = previous[name]
            if before["master_sha256"] != after["master_sha256"] or before["screen_sizes"] != after["screen_sizes"]:
                raise ValueError(f"Different master content or screen sizes: {name}")
            for old, new in zip(before["levels"], after["levels"], strict=True):
                if (old["index"], old["target"]) != (new["index"], new["target"]):
                    raise ValueError(f"Different LOD or target: {name}")
                index = new["index"]
                base = measurements(old, baseline_metrics.get(name, {}).get(index))
                active = measurements(new)
                writer.writerow((name, after["category"], index, *(item.get(key) for item in (base, active) for key in fields)))
                summary[after["category"], index, base["status"], active["status"]] += 1
    for key, count in sorted(summary.items()):
        print(*key, count, sep="\t")
    if args.enriched_results:
        args.enriched_results.write_text(json.dumps(current, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
