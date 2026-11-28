"""Derive motion test FBXs from existing preparation packages in Blender."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "engines"))
from category_npc import rig_npc
from category_vehicle import split_vehicle
from prepare_game import select


def stage(path, destination, category):
    with path.open("rb") as stream:
        before = hashlib.file_digest(stream, "sha256").hexdigest()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(path))
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    if not meshes:
        raise ValueError(f"No mesh in {path}")
    for obj in meshes:
        transform = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = transform
    select(meshes)
    bpy.context.view_layer.objects.active = meshes[0]
    if len(meshes) > 1:
        bpy.ops.object.join()
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    if bpy.context.object is None:
        raise ValueError(f"No combined mesh in {path}")
    for index, image in enumerate(bpy.data.images):
        if image.type != "IMAGE" or not image.has_data:
            continue
        image.file_format = "PNG"
        image.filepath_raw = str(destination / f"texture-{index:02d}.png")
        image.save()
        image.pack()
    worker = rig_npc if category == "npc" else split_vehicle
    report = worker(bpy.context.object, destination / "motion.glb", fbx=destination / "motion.fbx")
    with path.open("rb") as stream:
        if before != hashlib.file_digest(stream, "sha256").hexdigest():
            raise RuntimeError(f"Input changed during staging: {path}")
    if not (destination / "motion.fbx").is_file():
        raise RuntimeError(f"No motion FBX created: {path}")
    report.update(source=path.name, sha256=before)
    (destination / "review.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source, output = args.packages.resolve(), args.output.resolve()
    if output.is_relative_to(source) or output.exists():
        parser.error("Choose a new output directory outside the input packages.")
    for profile, category, filename in (
        ("current", "npc", "lod0.glb"),
        ("light", "npc", "lod1.glb"),
        ("current", "vehicle", "lod0.glb"),
    ):
        destination = output / profile / category
        destination.mkdir(parents=True)
        stage(source / category / filename, destination, category)


if __name__ == "__main__":
    main()
