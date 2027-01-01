"""Measures a GLB that came out of an AI's script, in the sandbox too: a file can be built to exhaust or confuse what reads it.

    python -I object_measure.py <model.glb> <package folder>...    -> measure.json
"""

import json
import sys
from pathlib import Path

sys.path[:0] = sys.argv[2:]

from assetforge_validation.glb_checks import read_glb_json, validate_glb  # noqa: E402


def problem(path: Path) -> str:
    """Why the file is not a model that is complete in itself, or an empty string."""
    try:
        doc, _ = read_glb_json(path)
    except (OSError, ValueError, RecursionError) as exc:
        return f"broken GLB: {exc}"
    if not isinstance(doc, dict):
        return "broken GLB: no glTF document"
    for kind in ("buffers", "images"):
        entries = doc.get(kind, [])
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            return f"broken GLB: {kind}"
        if any("uri" in e for e in entries):
            return "the GLB points to other files"
    return ""


def measure(path: Path) -> dict:
    if reason := problem(path):
        return {"problem": reason}
    report = validate_glb(path)
    if not report.passed:
        return {"problem": "; ".join(f"{c.name}: {c.detail}" for c in report.errors)[:1000]}
    import trimesh

    lo, hi = trimesh.load(str(path), force="scene", process=False).bounds
    return {"problem": "", "triangles": int(report.metrics.get("glb_triangles", 0)), "size": [round(float(b - a), 4) for a, b in zip(lo, hi, strict=True)],
            "validation": report.model_dump(mode="json")}


if __name__ == "__main__":
    Path("measure.json").write_text(json.dumps(measure(Path(sys.argv[1]))), encoding="utf-8")
