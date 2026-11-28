"""Prepare Unity derivatives with measured quality gates and an immutable source."""

import argparse
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from city_proxy import ORTHOS, bake_views, build_proxy, city_shots, project_surfaces
from category_geometry import specialized_mesh
from category_vehicle import split_vehicle
from category_npc import rig_npc
from city_retopology import (bake, decimate, finalize_mesh, framing_from, quadriflow,
                             remesh, render, scaffold_mesh, select_only, simplify, tri_count)
from lod_profile import CITY_VIEWS as VIEWS, SIZES, VERSION, projected_height, screen_concerns, screen_scores
from prepare_game import collider, digest, inspect_glb, maps, normalization, numbers, select, transform_parts


def import_mesh(path):
    existing = set(bpy.context.scene.objects)
    bpy.ops.import_scene.gltf(filepath=str(path), merge_vertices=False)
    added = set(bpy.context.scene.objects) - existing
    parts = sorted((obj for obj in added if obj.type == "MESH"), key=lambda obj: obj.name)
    if not parts or any(obj.type == "ARMATURE" or obj.animation_data for obj in added):
        raise ValueError("Optimization requires a static mesh")
    for part in parts:
        world = part.matrix_world.copy()
        part.parent = None
        part.matrix_world = world
    for obj in added - set(parts):
        bpy.data.objects.remove(obj, do_unlink=True)
    select(parts)
    if len(parts) > 1:
        bpy.ops.object.join()
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return parts[0]


def geometry(obj):
    edges = {}
    axes = area = 0.0
    parent = list(range(len(obj.data.vertices)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for face in obj.data.polygons:
        axes += face.area * (max(map(abs, face.normal)) > 0.97)
        area += face.area
        for edge in face.edge_keys:
            edges[edge] = edges.get(edge, 0) + 1
            parent[root(edge[0])] = root(edge[1])
    areas = {}
    for face in obj.data.polygons:
        component = root(face.vertices[0])
        areas[component] = areas.get(component, 0) + face.area
    return {"axis_aligned_area": axes / max(area, 1e-12),
            "boundary_fraction": sum(value == 1 for value in edges.values()) / max(1, len(edges)),
            "non_manifold_fraction": sum(value > 2 for value in edges.values()) / max(1, len(edges)),
            "significant_islands": sum(value >= area * 0.01 for value in areas.values())}


def recommended(category, shape, level):
    if category == "npc":
        return "hybrid" if level == 0 and shape["boundary_fraction"] < 0.08 else "voxel"
    if level > 0 and (category == "building" or shape["boundary_fraction"] >= 0.04
                      or shape["axis_aligned_area"] >= 0.55):
        return "voxel"
    return "hybrid" if category in ("building", "vehicle") or shape["axis_aligned_area"] >= 0.55 else "conservative"


def candidate(method, source, scaffold, scratch, target, category, level, threads):
    if method == "conservative":
        path = scratch / "_conservative.glb"
        simplify(source, path, target)
        return import_mesh(path)
    if method == "instant":
        return remesh(scaffold, scratch, target, {"building": 40, "vehicle": 55}.get(category, 75), threads)
    cell = 0.008 if category == "npc" else 0.010
    if method == "quadri":
        return quadriflow(scaffold, target, cell)
    low = scaffold_mesh(scaffold)
    select_only(low)
    if method == "voxel":
        low.data.remesh_voxel_size = cell * max(low.dimensions) * (1.35 if level >= 2 else 0.85)
        bpy.ops.object.voxel_remesh()
    if category in ("building", "vehicle"):
        planar = low.modifiers.new("Protect planar features", "DECIMATE")
        planar.decimate_type = "DISSOLVE"
        planar.angle_limit = math.radians(6 if category == "building" else 3)
        planar.delimit = {"NORMAL", "SHARP"}
        bpy.ops.object.modifier_apply(modifier=planar.name)
    triangulate = low.modifiers.new("Triangulate", "TRIANGULATE")
    bpy.ops.object.modifier_apply(modifier=triangulate.name)
    triangles = tri_count(low)
    if triangles > target:
        decimate(low, target / triangles)
    finalize_mesh(low)
    return low


def projection_settings(tree, low, extent, mode):
    low.data.calc_loop_triangles()
    cage = None
    if mode == "adaptive":
        cage = low.copy()
        cage.data = low.data.copy()
        cage.name = "AssetForge projection cage"
        bpy.context.collection.objects.link(cage)
        distances = []
        for vertex, outer in zip(low.data.vertices, cage.data.vertices):
            hit, _, _, distance = tree.find_nearest(vertex.co)
            signed = (hit - vertex.co).dot(vertex.normal) if hit is not None else 0
            push = min(extent * 0.035, max(extent * 0.002, signed + extent * 0.002))
            outer.co = vertex.co + vertex.normal * push
            distances.append((distance or 0) + push)
        cage.data.update()
        limit = min(extent * 0.11, max(extent * 0.012, float(np.quantile(distances, 0.98)) * 2))
    else:
        limit = extent * 0.072
    samples = low.data.loop_triangles
    misses, total = 0, 0
    for index in range(0, len(samples), max(1, len(samples) // 2000)):
        tri = samples[index]
        verts = [low.data.vertices[i] for i in tri.vertices]
        point = sum((v.co for v in verts), verts[0].co * 0) / 3
        if cage:
            origin = sum((cage.data.vertices[i].co for i in tri.vertices), point * 0) / 3
        else:
            origin = point + tri.normal * (extent * 0.018)
        direction = (point - origin).normalized()
        misses += tree.ray_cast(origin, direction, limit)[0] is None
        total += 1
    return cage, limit, misses / max(1, total)


def load_pixels(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"
        values = np.empty(int(image.size[0] * image.size[1] * 4), dtype=np.float32)
        image.pixels.foreach_get(values)
        return values.reshape(image.size[1], image.size[0], 4)
    finally:
        bpy.data.images.remove(image)


def drift(tree, low, high, extent):
    reverse = BVHTree.FromObject(low, bpy.context.evaluated_depsgraph_get())
    values = []
    for obj, surface in ((low, tree), (high, reverse)):
        vertices = obj.data.vertices
        sample = (vertices[i].co for i in range(0, len(vertices), max(1, len(vertices) // 2500)))
        distances = [surface.find_nearest(point)[3] for point in sample]
        values.append(float(np.quantile([x if x is not None else extent for x in distances], 0.95) / extent))
    return max(values)


def measure(original, images, args, level, deformed=None, miss=None):
    sizes = {str(size): {} for size in SIZES}
    for name, image in images.items():
        for size, score in screen_scores(original[name], image, args.category).items():
            sizes[size][name] = score
    issues, limits, gated = screen_concerns(sizes, level, deformed, miss)
    return {"views": sizes[str(gated[0])], "screen_scores": sizes, "gated_sizes": gated,
            "surface_drift_p95": deformed, "projection_miss": miss, "issues": issues, "limits": limits}


def atlas(master, root, source_hash, args, threshold, framing, matrix):
    folder = root / "impostor"
    folder.mkdir()
    directions = [(a * 45, elevation) for elevation in (35, 55) for a in range(8)]
    azimuths = [(f"view-{i}", a, e) for i, (a, e) in enumerate(directions)]
    tile = 256
    render(master, framing, folder, "atlas", tile, args.threads, azimuths, standard=True)
    packed = np.zeros((4 * tile, 4 * tile, 4), dtype=np.float32)
    frames, photos = [], []
    for i, (name, azimuth, elevation) in enumerate(azimuths):
        x, y = i % 4 * tile, (3 - i // 4) * tile
        path = folder / f"atlas-{name}.png"
        data = load_pixels(path)
        if not np.any(data[:, :, 3] > 0.5):
            raise ValueError(f"Empty impostor view {name}")
        packed[y:y + tile, x:x + tile] = data
        photos.append(data)
        frames.append({"azimuth_degrees": azimuth, "elevation_degrees": elevation, "x": x, "y": y})
        path.unlink()
    image = bpy.data.images.new("Impostor atlas", 4 * tile, 4 * tile, alpha=True)
    image.colorspace_settings.name = "Non-Color"
    image.pixels.foreach_set(packed.ravel())
    image.filepath_raw, image.file_format = str(folder / "atlas.png"), "PNG"
    image.save()
    bpy.data.images.remove(image)
    center = matrix @ framing[0]
    report = {"atlas": "impostor/atlas.png", "tile_size": tile, "columns": 4, "rows": 4,
              "directional_frames": True, "origin": "bottom_left", "frames": frames,
              "relativeHeight": 0.0, "meshTransitionHeight": threshold,
              "world_extent": framing[1] * 1.06 * matrix.to_scale().x, "center_gltf": [center.x, center.z, -center.y],
              "master_sha256": source_hash}
    (folder / "atlas.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report, photos


def nearest_frame(frames, azimuth, elevation):
    alt = math.radians(elevation)

    def match(frame):
        frame_alt = math.radians(frame["elevation_degrees"])
        delta = math.radians(azimuth - frame["azimuth_degrees"])
        return math.sin(alt) * math.sin(frame_alt) + math.cos(alt) * math.cos(frame_alt) * math.cos(delta)

    return max(range(len(frames)), key=lambda index: match(frames[index]))


def billboard_image(photo, shot, extent):
    scale, width, height = shot
    square = 1.06 * extent
    u = (np.arange(width) + .5 - width / 2) * (scale / max(width, height)) / square + .5
    v = (np.arange(height) + .5 - height / 2) * (scale / max(width, height)) / square + .5
    x, y = (u * (photo.shape[1] - 1)).clip(0, photo.shape[1] - 1), (v * (photo.shape[0] - 1)).clip(0, photo.shape[0] - 1)
    cols, rows = x.astype(int), y.astype(int)
    upper = np.minimum(cols + 1, photo.shape[1] - 1)
    next_ = np.minimum(rows + 1, photo.shape[0] - 1)
    tx = (x - cols).astype(np.float32)[None, :, None]
    ty = (y - rows).astype(np.float32)[:, None, None]
    first = photo[rows[:, None], cols] * (1 - tx) + photo[rows[:, None], upper] * tx
    second = photo[next_[:, None], cols] * (1 - tx) + photo[next_[:, None], upper] * tx
    result = first * (1 - ty) + second * ty
    result[:, :, 3] = ((result[:, :, 3] >= .45) & (v[:, None] >= 0) & (v[:, None] <= 1) & (u >= 0) & (u <= 1))
    return result


def view_png(values, path):
    height, width = values.shape[:2]
    image = bpy.data.images.new("QA frame", width, height, alpha=True)
    image.colorspace_settings.name = "Non-Color"
    image.pixels.foreach_set(np.ascontiguousarray(values, dtype=np.float32).ravel())
    image.filepath_raw, image.file_format = str(path), "PNG"
    image.save()
    bpy.data.images.remove(image)


def export_package(levels, root, args, source_hash, quality, export_height, matrix, dimensions, billboard):
    transform_parts(list(levels.values()), matrix)
    bpy.context.scene.unit_settings.system = "METRIC"
    (root / "textures").mkdir()
    (root / "unity").mkdir()
    templates = Path(__file__).resolve().parents[2] / "integrations/unity-export"
    for directory in ("Editor", "Runtime"):
        shutil.copytree(templates / directory, root / "unity" / directory)
    report = {"schema": 2, "sourceSha256": source_hash, "category": args.category,
              "units": "meters", "pivot": "ground_center", "rotationBlenderDegrees": args.rotation_deg,
              "dimensions": [dimensions.x, dimensions.z, dimensions.y], "quality": "quality.json",
              "collider": collider(args.category, dimensions), "materials": maps(levels.values(), root), "lods": [],
              "missingLods": [entry["index"] for entry in quality["levels"] if entry["status"] == "missing"]}
    shutil.copy2(templates / "README.md", root / "unity" / "README.md")
    if billboard:
        report["impostor"] = billboard
    hierarchy = bpy.data.objects.new("AssetForge", None)
    bpy.context.collection.objects.link(hierarchy)
    for i, part in levels.items():
        part.name = f"Part_00_LOD{i}"
        part.parent = hierarchy
        select_only(part)
        name = f"lod{i}.glb"
        bpy.ops.export_scene.gltf(filepath=str(root / name), export_format="GLB", use_selection=True, export_tangents=True)
        metrics = inspect_glb(root / name)
        count = metrics["triangles"]
        if not count:
            raise ValueError(f"LOD {i} has no triangles")
        entry = quality["levels"][i]
        selected = entry["accepted"]
        if selected.get("file"):
            (root / selected["file"]).unlink()
        selected["file"] = name
        selected.update({key: metrics[key] for key in PAYLOAD_METRICS})
        entry.update(triangles=count, bytes=(root / name).stat().st_size, target_met=count <= entry["target"])
        report["lods"].append({"index": i, "relativeHeight": export_height[i], "file": name, "triangles": count,
                               "materialSlots": [item.name if item else "" for item in part.data.materials]})
    select([hierarchy, *levels.values()])
    bpy.ops.export_scene.fbx(filepath=str(root / "model.fbx"), use_selection=True, apply_unit_scale=True,
                             apply_scale_options="FBX_SCALE_UNITS", axis_forward="-Z", axis_up="Y",
                             path_mode="COPY", embed_textures=True)
    bpy.data.orphans_purge(do_recursive=True)
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(root / "model.blend"))
    (root / "assetforge-import.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


def base_strategies(args, level, default):
    if level == 3:
        return [("screen_proxy", None)]
    if level and args.category in ("building", "vehicle"):
        own = "architectural_proxy" if args.category == "building" else "vehicle_components"
        detailed = ("planar_proxy_simplified", None)
        projected = ("projected_surface", None)
        if args.method == "auto":
            return [(own, None), detailed, projected, (default, args.projection)]
        return [(default, None if default == "conservative" else args.projection), (own, None), detailed, projected]
    choices = [(default, None if default == "conservative" else args.projection)]
    if level == 0 and default != "conservative":
        if args.compare_projection or args.category == "vehicle" and args.projection == "adaptive":
            choices.append((default, "fixed" if args.projection == "adaptive" else "adaptive"))
        choices.append(("conservative", None))
    return choices


def strategies_for(args, level, default):
    choices = base_strategies(args, level, default)
    if args.compatible_screen_v1 or args.method != "auto" or level > 2:
        return choices
    if args.category == "building":
        choices.append(("architectural_planes", "fixed" if level == 0 else None))
        if level == 0:
            choices.append(("architectural_planes_detail", "fixed"))
    elif args.category == "vehicle" and level < 2:
        choices.append(("vehicle_planes", "fixed" if level == 0 else None))
        if level == 0:
            choices.append(("vehicle_planes_detail", "fixed"))
    elif args.category == "npc":
        choices.append(("anatomy_surface", "fixed"))
    return choices


PAYLOAD_METRICS = ("triangles", "bytes", "primitives", "materials", "textures",
                   "texture_rgba8_mip_bytes", "unknown_texture_sizes")


def export_candidate(low, matrix, path):
    version = low.copy()
    bpy.context.collection.objects.link(version)
    try:
        transform_parts([version], matrix)
        select_only(version)
        bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True, export_tangents=True)
    finally:
        bpy.data.objects.remove(version, do_unlink=True)
    result = inspect_glb(path)
    return {key: result[key] for key in PAYLOAD_METRICS}


def choose_level(context, args, level, target, selection):
    high, tree, framing, shots, original, scratch, root, source, scaffold, matrix = context
    choices = strategies_for(args, level, selection)
    result, best, best_rank = [], None, None
    existing = set(bpy.context.scene.objects)
    evidence = root / "quality"
    for index, (method, mode) in enumerate(choices, 1):
        started = time.monotonic()
        prefix = f"lod{level}-candidate{index}"
        entry = {"id": prefix, "method": method, "projection": mode, "issues": []}
        low = None
        retained = False
        try:
            if method in ("architectural_planes", "vehicle_planes", "anatomy_surface",
                          "architectural_planes_detail", "vehicle_planes_detail"):
                budget = target * 2 if method.endswith("_detail") else target
                low, entry["specialization"] = specialized_mesh(scaffold, budget, args.category,
                                                                 volume=method == "vehicle_planes" and level == 1)
                if mode is None:
                    if not (scratch / "projection-south.png").exists():
                        photos = bake_views(high, framing, scratch, args.threads, load_pixels)
                    else:
                        photos = [load_pixels(scratch / f"projection-{name}.png") for name, _, _ in ORTHOS]
                    project_surfaces(low, framing, photos, scratch)
            elif method in ("architectural_proxy", "vehicle_components", "screen_proxy", "planar_proxy_simplified", "projected_surface"):
                if not (scratch / "projection-south.png").exists():
                    photos = bake_views(high, framing, scratch, args.threads, load_pixels)
                else:
                    photos = [load_pixels(scratch / f"projection-{name}.png") for name, _, _ in ORTHOS]
                if method == "projected_surface":
                    low = candidate("hybrid", source, scaffold, scratch, target, args.category, level, args.threads)
                    project_surfaces(low, framing, photos, scratch)
                else:
                    masks = [(original[name], (azimuth, elevation), shots[name]) for name, azimuth, elevation in VIEWS]
                    resolutions = ((42 if level == 1 else 30),) if method == "planar_proxy_simplified" else {
                        1: (36, 28), 2: (26, 19, 14), 3: (16, 12, 8)}[level]
                    for resolution in resolutions:
                        if low:
                            bpy.data.objects.remove(low, do_unlink=True)
                        low, entry["proxy"] = build_proxy(high, framing, photos, masks, scratch, args.category, resolution)
                        if tri_count(low) <= target:
                            break
                    if method == "planar_proxy_simplified" and (count := tri_count(low)) > target:
                        decimate(low, target / count)
            else:
                low = candidate(method, source, scaffold, scratch, target, args.category, level, args.threads)
            count = tri_count(low)
            entry["triangles"] = count
            entry["target_met"] = count <= target
            if not count:
                entry["issues"] = ["method_failed"]
                continue
            if level and count > max(250, target * 4):
                entry["issues"] = ["over_target"]
                continue
            miss = None
            if mode:
                cage, limit, miss = projection_settings(tree, low, max(high.dimensions), mode)
                entry["projection_distance"] = limit
                bake(high, low, max(128, args.bake_size >> level), cage=cage, max_distance=limit)
            render(low, framing, evidence, prefix, args.pixels, args.threads, VIEWS, shots=shots, standard=True)
            images = {name: load_pixels(evidence / f"{prefix}-{name}.png") for name, _, _ in VIEWS}
            deformation = drift(tree, low, high, framing[1]) if level < 2 else None
            entry.update(measure(original, images, args, level, deformation, miss))
            entry["preview_prefix"] = prefix
            path = root / "candidates" / f"{prefix}.glb"
            entry.update(export_candidate(low, matrix, path))
            entry["file"] = path.relative_to(root).as_posix()
            entry["target_met"] = entry["triangles"] <= target
            if not entry["target_met"]:
                entry["issues"].append("over_target")
            if not entry["issues"] or (level == 0 and entry["issues"] == ["over_target"]):
                rank = (not entry["target_met"], entry["triangles"], entry["bytes"])
                if best_rank is None or rank < best_rank:
                    if best is not None:
                        bpy.data.objects.remove(best[0], do_unlink=True)
                    best = (low, entry)
                    best_rank = rank
                    retained = True
                    existing.add(low)
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
            entry.update(issues=["method_failed"], error=str(error))
        finally:
            entry["seconds"] = round(time.monotonic() - started, 3)
            result.append(entry)
            for obj in set(bpy.context.scene.objects) - existing:
                if not retained or obj != low:
                    bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.orphans_purge(do_recursive=True)
    return best, result


def category_artifacts(root, levels, quality, category):
    if category not in ("vehicle", "npc"):
        return
    folder = root / "experiments"
    folder.mkdir()
    file = folder / ("vehicle-parts.glb" if category == "vehicle" else "npc-rig.glb")
    imported = None
    try:
        if category == "vehicle":
            source = levels.get(1, levels[0])
            result = split_vehicle(source, file)
        else:
            tested = (item for entry in quality["levels"][:2] for item in entry["attempts"]
                      if item["method"] == "anatomy_surface" and item.get("file"))
            anatomy = min(tested, key=lambda item: (len(set(item["issues"]) - {"over_target"}), item["triangles"]), default=None)
            if anatomy:
                imported = import_mesh(root / anatomy["file"])
            source = imported or levels.get(1, levels[0])
            result = rig_npc(source, file)
            result["topology_source"] = anatomy["method"] if anatomy else "selected_static_derivative"
            result["static_screen_issues"] = anatomy["issues"] if anatomy else []
        if file.is_file():
            stats = inspect_glb(file)
            result.update({key: stats[key] for key in (*PAYLOAD_METRICS, "skins", "animations")})
            result["file"] = file.relative_to(root).as_posix()
            if category == "npc" and (stats["skins"] == 0 or not {"Walk", "Run"}.issubset(stats["animations"])):
                result["status"] = "invalid_animation_export"
    except (RuntimeError, ValueError, IndexError, TypeError) as error:
        result = {"status": "failed", "reason": str(error)}
    finally:
        if imported:
            bpy.data.objects.remove(imported, do_unlink=True)
    quality["experiment"] = result
    (folder / "review.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("master", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--category", choices=("building", "vehicle", "npc", "prop"), required=True)
    parser.add_argument("--height-m", type=float, required=True)
    parser.add_argument("--rotation-deg", type=numbers, default=[0, 0, 0])
    parser.add_argument("--lod-heights", type=numbers, required=True)
    parser.add_argument("--triangle-targets", type=lambda v: [int(x) for x in v.split(",")], required=True)
    parser.add_argument("--method", choices=("auto", "hybrid", "voxel", "instant", "quadri", "conservative"), required=True)
    parser.add_argument("--bake-size", type=int, default=512)
    parser.add_argument("--pixels", type=int, default=192)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--projection", choices=("adaptive", "fixed"), default="adaptive")
    parser.add_argument("--compare-projection", action="store_true", help="Benchmark both projection modes")
    parser.add_argument("--impostor", action="store_true")
    parser.add_argument("--compatible-screen-v1", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    args.master, args.output_dir = args.master.resolve(), args.output_dir.resolve()
    if args.output_dir.exists() or args.master.is_relative_to(args.output_dir):
        parser.error("Choose a new derivative directory outside the master")
    if len(args.lod_heights) != len(args.triangle_targets) or len(args.triangle_targets) > 4:
        parser.error("Provide up to four screen heights and one target per level")
    if args.impostor and len(args.triangle_targets) == 3:
        args.triangle_targets.append(max(4, args.triangle_targets[-1] // 4))
        args.lod_heights.append(0)
    started = time.monotonic()
    source_hash = digest(args.master)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    high = import_mesh(args.master)
    args.output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".optimize-", dir=args.output_dir.parent) as temp:
        scratch, root = Path(temp) / "scratch", Path(temp) / "package"
        scratch.mkdir()
        root.mkdir()
        evidence = root / "quality"
        evidence.mkdir()
        (root / "candidates").mkdir()
        original_payload = inspect_glb(args.master)
        high_count = original_payload["triangles"]
        source = args.master
        if any(args.rotation_deg):
            from mathutils import Euler
            axes = Euler(tuple(map(math.radians, args.rotation_deg)), "XYZ").to_matrix().to_4x4()
            transform_parts([high], axes)
            source = scratch / "_oriented.glb"
            select_only(high)
            bpy.ops.export_scene.gltf(filepath=str(source), export_format="GLB", use_selection=True, export_tangents=True)
        matrix, dimensions = normalization([high], (0, 0, 0), args.height_m)
        framing = framing_from(high)
        shots = city_shots(high, framing, VIEWS, args.pixels)
        tree = BVHTree.FromObject(high, bpy.context.evaluated_depsgraph_get())
        scaffold = scratch / "_scaffold.glb"
        simplify(source, scaffold, max(90000, args.triangle_targets[0] * 6))
        sample = scaffold_mesh(scaffold)
        shape = geometry(sample)
        bpy.data.objects.remove(sample, do_unlink=True)
        render(high, framing, evidence, "master", args.pixels, args.threads, VIEWS, shots=shots, standard=True)
        original = {name: load_pixels(evidence / f"master-{name}.png") for name, _, _ in VIEWS}
        quality = {"schema": 2, "pipeline_version": VERSION,
                   "master_sha256": source_hash, "master_triangles": high_count,
                   "master_bytes": args.master.stat().st_size, "category": args.category,
                   "master_payload": {key: original_payload[key] for key in PAYLOAD_METRICS},
                   "requested_method": args.method, "geometry": shape, "semantic_review_required": True,
                   "views": [name for name, _, _ in VIEWS], "screen_sizes": SIZES,
                   "camera_angles": [{"name": name, "azimuth": az, "elevation": el} for name, az, el in VIEWS],
                   "frames": {name: {"width": shots[name][1], "height": shots[name][2],
                                     "object_height": projected_height(original[name])} for name, _, _ in VIEWS},
                   "levels": []}
        levels, billboard = {}, None
        context = high, tree, framing, shots, original, scratch, root, source, scaffold, matrix
        for i, target in enumerate(args.triangle_targets):
            selection = recommended(args.category, shape, i) if args.method == "auto" else args.method
            best, attempts = choose_level(context, args, i, target, selection)
            if i == 3 and args.impostor:
                started_atlas = time.monotonic()
                metadata, photos = atlas(high, root, source_hash, args, args.lod_heights[i - 1], framing, matrix)
                metadata["relativeHeight"] = args.lod_heights[i]
                prefix = "lod3-impostor"
                images = {name: billboard_image(photos[nearest_frame(metadata["frames"], azimuth, elevation)], shots[name], framing[1])
                          for name, azimuth, elevation in VIEWS}
                for name, image in images.items():
                    view_png(image, evidence / f"{prefix}-{name}.png")
                impostor = measure(original, images, args, i)
                impostor.update(id=prefix, method="impostor", projection=None, triangles=2, primitives=1,
                                bytes=(root / metadata["atlas"]).stat().st_size, target_met=True, materials=1, textures=1,
                                texture_rgba8_mip_bytes=4 * metadata["tile_size"]**2 * metadata["columns"] * metadata["rows"],
                                unknown_texture_sizes=0,
                                atlas=metadata["atlas"], preview_prefix=prefix,
                                seconds=round(time.monotonic() - started_atlas, 3))
                attempts.append(impostor)
                if not impostor["issues"]:
                    if best:
                        bpy.data.objects.remove(best[0], do_unlink=True)
                    best = (None, impostor)
                    billboard = metadata
            if i == 0 and best is None:
                preserved = high.copy()
                bpy.context.collection.objects.link(preserved)
                entry = measure(original, original, args, i, 0)
                entry.update(id="master", method="preserve_master", projection=None, triangles=high_count,
                             bytes=args.master.stat().st_size, target_met=high_count <= target, preview_prefix="master")
                best = (preserved, entry)
            level = {"index": i, "target": target, "selected_method": selection, "status": "missing",
                     "accepted": None, "attempts": attempts, "triangles": None, "bytes": None, "target_met": False}
            if best:
                low, accepted = best
                level.update(accepted=accepted, status="above_target" if not accepted["target_met"] else "published",
                             triangles=accepted["triangles"], bytes=accepted["bytes"], target_met=accepted["target_met"])
                if low is not None:
                    levels[i] = low
            quality["levels"].append(level)
        bpy.data.objects.remove(high, do_unlink=True)
        export_package(levels, root, args, source_hash, quality, args.lod_heights, matrix, dimensions, billboard)
        if not args.compatible_screen_v1:
            category_artifacts(root, levels, quality, args.category)
        if digest(args.master) != source_hash:
            raise RuntimeError("Master changed during package construction")
        quality["seconds"] = round(time.monotonic() - started, 3)
        (root / "quality.json").write_text(json.dumps(quality, indent=2), encoding="utf-8")
        root.replace(args.output_dir)


if __name__ == "__main__":
    main()
