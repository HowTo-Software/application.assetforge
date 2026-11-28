"""Fit a humanoid skeleton, bind a static derivative, and test locomotion clips."""

import math

import bpy
import numpy as np
from mathutils import Vector

from category_geometry import _coords
from prepare_game import select


def fit_landmarks(obj):
    points = _coords(obj.data.vertices, "co", 3)
    bottom, top = points.min(axis=0), points.max(axis=0)
    height = float(top[2] - bottom[2])
    if height <= 1e-8:
        raise ValueError("NPC has no height")
    mid = (bottom + top) / 2
    relative = (points[:, 2] - bottom[2]) / height
    width = np.ptp(points[(relative > .48) & (relative < .85), :2], axis=0)
    lateral = int(np.argmax(width))
    depth = 1 - lateral
    width = float(width[lateral])
    if width <= height * .08:
        raise ValueError("No useful upright humanoid cross-section")
    sagittal = float(np.median(points[(relative > .43) & (relative < .80), depth]))

    def point(x, y, z):
        pos = [0.0, 0.0, float(bottom[2]) + z * height]
        pos[lateral], pos[depth] = float(mid[lateral]) + x * width, sagittal + y * height
        return Vector(pos)

    specs = {
        "hips": (point(0, 0, .49), point(0, 0, .56), None),
        "spine": (point(0, 0, .56), point(0, 0, .72), "hips"),
        "chest": (point(0, 0, .72), point(0, 0, .81), "spine"),
        "neck": (point(0, 0, .81), point(0, 0, .87), "chest"),
        "head": (point(0, 0, .87), point(0, 0, .98), "neck"),
    }
    feet = {}
    for side, sign in (("L", -1), ("R", 1)):
        zone = (points[:, lateral] - mid[lateral]) * sign > 0
        ankle_section = points[zone & (relative < .15) & (relative > .025)]
        hand_section = points[zone & (relative > .47) & (relative < .72)
                              & (abs(points[:, lateral] - mid[lateral]) > width * .27)]
        ankle = float(np.median(ankle_section[:, lateral] - mid[lateral]) / width) if len(ankle_section) > 8 else sign * .14
        hand = float(np.quantile(abs(hand_section[:, lateral] - mid[lateral]), .8) / width) * sign if len(hand_section) > 8 else sign * .40
        hand_z = float(np.median((hand_section[:, 2] - bottom[2]) / height)) if len(hand_section) else .51
        shoulder = point(sign * .24, 0, .76)
        elbow = point((sign * .24 + hand) / 2, -.018, (.76 + hand_z) / 2)
        wrist = point(hand, -.01, hand_z)
        hip = point(sign * .11, 0, .49)
        knee = point((sign * .11 + ankle) / 2, -.035, .28)
        foot = point(ankle, 0, .085)
        feet[side] = len(ankle_section)
        items = [
            ("clavicle", point(sign * .06, 0, .77), shoulder, "chest"),
            ("upper_arm", shoulder, elbow, f"clavicle.{side}"),
            ("forearm", elbow, wrist, f"upper_arm.{side}"),
            ("hand", wrist, point(hand + sign * .02, -.02, hand_z - .04), f"forearm.{side}"),
            ("thigh", hip, knee, "hips"),
            ("shin", knee, foot, f"thigh.{side}"),
            ("foot", foot, point(ankle, -.075, .045), f"shin.{side}"),
        ]
        specs.update({f"{name}.{side}": (head, tail, parent) for name, head, tail, parent in items})
    return specs, points, height, relative, lateral, float(mid[lateral]), feet


def bind(obj, specs, points, height, relative, lateral, mid):
    data = bpy.data.armatures.new("AssetForge Humanoid")
    rig = bpy.data.objects.new(data.name, data)
    bpy.context.collection.objects.link(rig)
    select([rig])
    bpy.ops.object.mode_set(mode="EDIT")
    for name, (head, tail, parent) in specs.items():
        bone = data.edit_bones.new(name)
        bone.head, bone.tail = head, tail
        if parent:
            bone.parent = data.edit_bones[parent]
    bpy.ops.object.mode_set(mode="OBJECT")
    names = list(specs)
    distances = np.empty((len(points), len(names)), dtype=np.float32)
    # Side and height priors keep fused limbs from binding across the midline.
    for i, name in enumerate(names):
        head, tail, _ = specs[name]
        point = points - np.asarray(head, dtype=np.float32)
        axis = np.asarray(tail - head, dtype=np.float32)
        along = np.clip(point @ axis / (axis @ axis), 0, 1)
        distances[:, i] = np.linalg.norm(point - along[:, None] * axis, axis=1) / height
        if "." in name:
            sign = -1 if name.endswith(".L") else 1
            distances[:, i] += .55 * ((points[:, lateral] - mid) * sign < 0)
        if name.startswith(("thigh", "shin", "foot")):
            distances[:, i] += .5 * (relative > .56)
        if name.startswith(("clavicle", "upper_arm", "forearm", "hand")):
            distances[:, i] += .5 * (relative < .43)
    weight = np.exp(-np.minimum((distances * 23) ** 2, 64))
    weight /= weight.sum(axis=1, keepdims=True)
    edges = np.empty(len(obj.data.edges) * 2, dtype=np.int32)
    obj.data.edges.foreach_get("vertices", edges)
    left, right = edges.reshape(-1, 2).T
    degree = np.bincount(edges, minlength=len(points))[:, None]
    for _ in range(4):
        smooth = np.zeros_like(weight)
        np.add.at(smooth, left, weight[right])
        np.add.at(smooth, right, weight[left])
        weight = np.where(degree > 0, .65 * weight + .35 * smooth / np.maximum(degree, 1), weight)
    for group in list(obj.vertex_groups):
        obj.vertex_groups.remove(group)
    groups = [obj.vertex_groups.new(name=name) for name in names]
    top = np.argpartition(weight, -4, axis=1)[:, -4:]
    for i, indices in enumerate(top):
        values = weight[i, indices].copy()
        values[values < values.max() * .04] = 0
        values /= values.sum()
        for index, value in zip(indices, values):
            if value > 0:
                groups[int(index)].add([i], float(value), "REPLACE")
    obj.parent = rig
    mod = obj.modifiers.new("Four-influence skin", "ARMATURE")
    mod.object = rig
    mod.use_deform_preserve_volume = True
    return rig, left, right


def _pose(rig, lateral, height, phase, run, frame):
    world_axis = Vector(tuple(i == lateral for i in range(3)))
    sway = math.sin(phase)
    for bone in rig.pose.bones:
        angle = 0.0
        sign = -1 if bone.name.endswith(".L") else 1
        step = sign * sway
        name = bone.name.split(".")[0]
        if name == "thigh":
            angle = step * (40 if run else 27)
        elif name == "shin":
            angle = -max(0, -step) * (58 if run else 44)
        elif name == "foot":
            angle = -step * (15 if run else 10)
        elif name == "upper_arm":
            angle = -step * (34 if run else 19)
        elif name == "forearm":
            angle = (32 if run else 12) + max(0, step) * 15
        elif name == "spine":
            angle = -9 if run else -3
        bone.rotation_mode = "AXIS_ANGLE"
        axis = bone.bone.matrix_local.to_3x3().inverted() @ world_axis
        bone.rotation_axis_angle = (math.radians(angle), *axis)
        bone.keyframe_insert(data_path="rotation_axis_angle", frame=frame, group=bone.name)
    hips = rig.pose.bones["hips"]
    delta = height * ((.028 if run else .014) * (1 - math.cos(phase * 2)))
    hips.location = hips.bone.matrix_local.to_3x3().inverted() @ Vector((0, 0, delta))
    hips.keyframe_insert(data_path="location", frame=frame, group=hips.name)


def locomotion(rig, obj, points, edges, height, lateral):
    scene = bpy.context.scene
    scene.render.fps = 24
    left, right = edges
    base = np.linalg.norm(points[left] - points[right], axis=1)
    useful = base > height * .0005
    report = {}
    tracks = []
    animation = rig.animation_data_create()
    for name, frames, run in (("Walk", 24, False), ("Run", 16, True)):
        action = bpy.data.actions.new(name)
        animation.action = action
        for frame in range(1, frames + 2, 2):
            _pose(rig, lateral, height, math.tau * (frame - 1) / frames, run, frame)
        max_move, worst, lowest = 0.0, 0.0, float(points[:, 2].min())
        for frame in range(1, frames + 2, 2):
            scene.frame_set(frame)
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            deformed = _coords(evaluated.data.vertices, "co", 3)
            distances = np.linalg.norm(deformed[left] - deformed[right], axis=1)
            worst = max(worst, float(np.quantile(abs(distances[useful] / base[useful] - 1), .95)))
            max_move = max(max_move, float(np.linalg.norm(deformed - points, axis=1).max() / height))
            lowest = min(lowest, float(deformed[:, 2].min()))
        report[name] = {"frames": frames, "samples": frames // 2 + 1, "duration_seconds": frames / 24,
                        "edge_strain_p95_worst": worst, "max_vertex_motion_fraction": max_move,
                        "ground_penetration_fraction": (float(points[:, 2].min()) - lowest) / height}
        slot = animation.action_slot
        animation.action = None
        track = animation.nla_tracks.new()
        track.name = name
        strip = track.strips.new(name, 1, action)
        if slot:
            strip.action_slot = slot
        track.mute = True
        tracks.append(track)
    for track in tracks:
        track.mute = False
    scene.frame_set(1)
    return report


def rig_npc(source, output):
    obj = source.copy()
    obj.data = source.data.copy()
    obj.name = "Humanoid"
    bpy.context.collection.objects.link(obj)
    rig = None
    try:
        specs, points, height, relative, lateral, mid, feet = fit_landmarks(obj)
        rig, left, right = bind(obj, specs, points, height, relative, lateral, mid)
        clips = locomotion(rig, obj, points, (left, right), height, lateral)
        unbound = sum(not vertex.groups for vertex in obj.data.vertices)
        issues = [name for name, test in clips.items() if test["edge_strain_p95_worst"] > .35
                  or test["ground_penetration_fraction"] > .09 or test["max_vertex_motion_fraction"] < .08]
        if unbound or min(feet.values()) < 8:
            issues.append("landmarks_or_weights")
        select([rig, obj])
        bpy.ops.export_scene.gltf(filepath=str(output), export_format="GLB", use_selection=True,
                                  export_animation_mode="NLA_TRACKS", export_tangents=True)
        return {"status": "failed_motion_screen" if issues else "needs_review", "bones": len(specs),
                "unbound_vertices": unbound, "skin_vertices": len(points), "foot_landmark_samples": feet,
                "issues": issues, "clips": clips}
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        if rig:
            bpy.data.objects.remove(rig, do_unlink=True)
