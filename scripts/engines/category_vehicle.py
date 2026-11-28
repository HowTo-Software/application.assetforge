"""Identify candidate vehicle parts and split the measured faces of a derivative."""

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

from category_geometry import _coords
from prepare_game import input_image, select


def _paint(mesh, faces):
    colors = np.full((len(faces), 3), np.nan, dtype=np.float32)
    uv = mesh.uv_layers.active
    for index, mat in enumerate(mesh.materials):
        matching = np.flatnonzero([face.material_index == index for face in faces])
        if not len(matching) or not mat or not mat.use_nodes:
            continue
        shader = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if not shader:
            continue
        slot = shader.inputs["Base Color"]
        image, _ = input_image(slot)
        if uv is None or not image:
            colors[matching] = slot.default_value[:3]
            continue
        sampled = image.copy()
        try:
            sampled.scale(160, 160)
            pixels = np.empty(160 * 160 * 4, dtype=np.float32)
            sampled.pixels.foreach_get(pixels)
            points = np.asarray([tuple(uv.data[faces[i].loop_start].uv) for i in matching])
            x, y = ((points % 1) * 160).astype(int).T
            colors[matching] = pixels.reshape(160, 160, 4)[y, x, :3]
        finally:
            bpy.data.images.remove(sampled)
    return colors


def classify(obj):
    mesh = obj.data
    coords = _coords(mesh.vertices, "co", 3)
    centers = _coords(mesh.polygons, "center", 3)
    normals = _coords(mesh.polygons, "normal", 3)
    origin, extent = coords.min(axis=0), np.ptp(coords, axis=0)
    if np.min(extent) < 1e-7:
        raise ValueError("Vehicle bounds are degenerate")
    forward = int(np.argmax(extent[:2]))
    lateral = 1 - forward
    vertices = (coords - origin) / extent
    normalized = (centers - origin) / extent
    length, width, z = normalized[:, forward], normalized[:, lateral], normalized[:, 2]
    labels = np.full(len(centers), "body", dtype=object)
    parts = {}
    for side, w in (("negative", -.5), ("positive", .5)):
        outside = (vertices[:, lateral] - .5) * w > .135
        side_faces = (width - .5) * w > .09
        for axle, l in (("near", -.5), ("far", .5)):
            evidence = vertices[outside & ((vertices[:, forward] - .5) * l > .035) & (vertices[:, 2] < .28)]
            if len(evidence) < 14:
                continue
            lo, hi = np.quantile(evidence[:, [forward, 2]], [.1, .9], axis=0)
            radial_world = (hi - lo) * extent[[forward, 2]]
            ratio = radial_world[0] / max(radial_world[1], 1e-8)
            if not .55 <= ratio <= 2.45 or not .055 <= hi[1] - lo[1] <= .27:
                continue
            axis, height = (lo + hi) / 2
            radius_l, radius_z = np.maximum((hi - lo) * .70, .018)
            mask = side_faces & (((length - axis) / radius_l)**2 + ((z - height) / radius_z)**2 <= 1.25)
            if mask.sum() < 12:
                continue
            label = f"wheel_{side}_{axle}"
            labels[mask] = label
            center = np.zeros(3)
            center[[forward, lateral, 2]] = [axis, np.median(evidence[:, lateral]), height]
            parts[label] = {"pivot": origin + center * extent, "axis_blender": lateral,
                            "evidence": "low_side_round_component", "confidence": "review",
                            "face_count": int(mask.sum())}
    material_names = [mat.name.casefold() if mat else "" for mat in mesh.materials]
    declared = np.asarray([bool(material_names and any(x in material_names[min(p.material_index, len(material_names)-1)]
                                                        for x in ("glass", "window", "vidro", "windscreen")))
                           for p in mesh.polygons])
    colors = _paint(mesh, list(mesh.polygons))
    dark = np.isfinite(colors).all(axis=1) & (colors.mean(axis=1) < .18)
    blue = colors[:, 2] >= colors[:, 0] * 1.04
    window_zone = (.44 < z) & (z < .90) & (abs(normals[:, 2]) < .63) & ((length < .32) | (length > .68))
    glass = ((declared | (dark & blue & window_zone)) & (labels == "body"))
    if int(glass.sum()) >= 18:
        labels[glass] = "glass"
        parts["glass"] = {"pivot": np.median(centers[glass], axis=0), "confidence": "review",
                          "evidence": "material_label" if declared.any() else "dark_inclined_cabin", "face_count": int(glass.sum())}
    parts["body"] = {"pivot": (coords.min(axis=0) + coords.max(axis=0)) / 2,
                     "evidence": "remaining_surface", "confidence": "review", "face_count": int((labels == "body").sum())}
    return labels, parts


def split_vehicle(source, output):
    labels, parts = classify(source)
    created = []
    try:
        for name, part in parts.items():
            chosen = labels == name
            pivot = Vector(part.pop("pivot"))
            part["pivot_gltf"] = [pivot.x, pivot.z, -pivot.y]
            if not chosen.any():
                continue
            mesh = source.data.copy()
            bm = bmesh.new()
            try:
                bm.from_mesh(mesh)
                bm.faces.ensure_lookup_table()
                bmesh.ops.delete(bm, geom=[face for face in bm.faces if not chosen[face.index]], context="FACES")
                bm.to_mesh(mesh)
            finally:
                bm.free()
            mesh.transform(Matrix.Translation(-pivot))
            obj = bpy.data.objects.new(name, mesh)
            bpy.context.collection.objects.link(obj)
            obj.location = pivot
            created.append(obj)
        if len(created) <= 1:
            return {"status": "no_distinct_parts", "parts": parts, "unresolved": ["wheels", "glass", "doors", "hinges"]}
        select(created)
        bpy.ops.export_scene.gltf(filepath=str(output), export_format="GLB", use_selection=True, export_tangents=True)
        return {"status": "needs_review", "parts": parts, "unresolved": ["doors", "hinges", "steering"],
                "triangles_before": sum(len(p.vertices) - 2 for p in source.data.polygons),
                "triangles_after": sum(len(p.vertices) - 2 for obj in created for p in obj.data.polygons)}
    finally:
        for obj in created:
            bpy.data.objects.remove(obj, do_unlink=True)
