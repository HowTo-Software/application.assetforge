"""Plane reconstruction and category-aware reduction on a welded derivative."""

import math

import bpy
import numpy as np

from city_retopology import finalize_mesh, scaffold_mesh, select_only, tri_count


def _coords(values, field, size):
    result = np.empty(len(values) * size, dtype=np.float32)
    values.foreach_get(field, result)
    return result.reshape(-1, size)


def _axes(normals, areas):
    horizontal = abs(normals[:, 2]) < .20
    if not horizontal.any():
        return np.eye(3, dtype=np.float32), 0.0
    angles = np.arctan2(normals[horizontal, 1], normals[horizontal, 0])
    # Fourfold symmetry folds the perpendicular facade directions together.
    phase = np.sum(areas[horizontal] * np.exp(4j * angles))
    yaw = float(np.angle(phase) / 4)
    return np.array([[math.cos(yaw), math.sin(yaw), 0],
                     [-math.sin(yaw), math.cos(yaw), 0], [0, 0, 1]], dtype=np.float32), yaw


def reconstruct_planes(obj):
    mesh = obj.data
    coords = _coords(mesh.vertices, "co", 3)
    centers = _coords(mesh.polygons, "center", 3)
    normals = _coords(mesh.polygons, "normal", 3)
    areas = _coords(mesh.polygons, "area", 1).ravel()
    axes, yaw = _axes(normals, areas)
    normals, centers, points = normals @ axes.T, centers @ axes.T, coords @ axes.T
    extent = float(np.ptp(points, axis=0).max())
    spacing = .004 * extent
    if spacing <= 0 or areas.sum() <= 0:
        raise ValueError("Empty planar scaffold")
    labels, facade_area, roof_area = [], 0.0, 0.0
    face_axes = np.argmax(abs(normals), axis=1)
    strength = np.max(abs(normals), axis=1)
    top = points[:, 2].min() + .67 * np.ptp(points[:, 2])
    for axis in range(3):
        faces = np.where((face_axes == axis) & (strength > .97))[0]
        slots = np.rint(centers[faces, axis] / spacing).astype(int)
        for slot in np.unique(slots):
            selected = faces[slots == slot]
            area = areas[selected].sum()
            if area < areas.sum() * .012:
                continue
            plane = float(np.average(centers[selected, axis], weights=areas[selected]))
            vertices = np.unique([v for i in selected for v in mesh.polygons[int(i)].vertices])
            near = vertices[abs(points[vertices, axis] - plane) <= spacing * 1.4]
            points[near, axis] = plane
            is_roof = axis == 2 and plane > top
            roof_area += float(area) if is_roof else 0
            facade_area += float(area) if axis != 2 else 0
            labels.append({"orientation": axis, "offset": plane, "faces": len(selected),
                           "area_fraction": float(area / areas.sum()), "roof": bool(is_roof)})
    mesh.vertices.foreach_set("co", np.ascontiguousarray(points @ axes, dtype=np.float32).ravel())
    mesh.update()
    sloped = (centers[:, 2] > top) & (normals[:, 2] > .28) & (normals[:, 2] < .97)
    return {"facade_yaw_deg": math.degrees(yaw), "planes": labels,
            "facade_area_fraction": facade_area / float(areas.sum()),
            "flat_roof_area_fraction": roof_area / float(areas.sum()),
            "sloped_roof_area_fraction": float(areas[sloped].sum() / areas.sum())}


def anatomy_mask(obj):
    coords = _coords(obj.data.vertices, "co", 3)
    low, high = coords.min(axis=0), coords.max(axis=0)
    relative = (coords - low) / np.maximum(high - low, 1e-8)
    x, z = abs(relative[:, 0] - .5), relative[:, 2]
    joints = (((abs(z - .26) < .055) & (x > .055)) | (abs(z - .49) < .05) |
              ((abs(z - .73) < .09) & (x > .15)) | ((abs(z - .57) < .07) & (x > .32)))
    return joints


def specialized_mesh(scaffold, target, category, volume=False):
    obj = scaffold_mesh(scaffold)
    select_only(obj)
    facts = {}
    if volume:
        obj.data.remesh_voxel_size = .0075 * max(obj.dimensions)
        bpy.ops.object.voxel_remesh()
    if category in ("building", "vehicle"):
        facts = reconstruct_planes(obj)
        dissolve = obj.modifiers.new("Coplanar surface reconstruction", "DECIMATE")
        dissolve.decimate_type = "DISSOLVE"
        dissolve.angle_limit = math.radians(3 if category == "building" else 2)
        dissolve.delimit = {"NORMAL", "SHARP"}
        bpy.ops.object.modifier_apply(modifier=dissolve.name)
    triangulate = obj.modifiers.new("Triangulate reconstruction", "TRIANGULATE")
    bpy.ops.object.modifier_apply(modifier=triangulate.name)
    count = tri_count(obj)
    if count > target:
        reduction = obj.modifiers.new("Category-aware edge collapse", "DECIMATE")
        reduction.ratio = target / count
        reduction.use_collapse_triangulate = True
        if category == "npc":
            joints = anatomy_mask(obj)
            group = obj.vertex_groups.new(name="Joint support")
            group.add(np.flatnonzero(~joints).tolist(), 1.0, "REPLACE")
            group.add(np.flatnonzero(joints).tolist(), .25, "REPLACE")
            reduction.vertex_group = group.name
            reduction.vertex_group_factor = 1
            facts = {"joint_region_vertices": int(joints.sum()), "scaffold_triangles": count,
                     "topology": "anatomically_weighted_triangles"}
        bpy.ops.object.modifier_apply(modifier=reduction.name)
    finalize_mesh(obj)
    return obj, facts
