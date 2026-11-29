"""Derive the intermediate benchmark profiles (p5k / p10k / p20k) from the CURRENT packages, non-destructively.

    blender -b -P derive_intermediate_profiles.py -- <unity-local-dir> <targets-in-thousands e.g. 5,10,20> [--review]

Inputs  (read only):  <dir>/input/{building,vehicle}/model.fbx (+assetforge-import.json, textures, impostor), <dir>/input/current/npc/motion.fbx
Outputs (new folders): <dir>/input/p<N>k/{building,vehicle}/... and <dir>/input/p<N>k/npc/{motion.fbx,review.json}
                       <dir>/review/p<N>k/*.png  (geometry review sheets, same cameras for every profile)

Method: LOD0 of building and vehicle, and the whole NPC mesh, are reduced with Blender's collapse Decimate to ~N*1000 triangles; LOD1/LOD2 (2,400 / 718 / 449 triangles) are
copied unchanged. UVs, materials, textures and the 19-bone rig/vertex groups/Walk+Run clips are kept (the NPC keeps its armature; weights are interpolated by the collapse).
The masters and the `current`/`light` inputs are never modified. The source of every derived mesh is the CURRENT LOD0/NPC mesh (36,525 / 97,931 / 70,002 triangles), NOT the
~1 M-triangle master: textures were baked for the current LOD0 UVs, so re-deriving from the master would need a new bake (documented limitation).
Triangle counts are measured on the derived mesh and written to derive-report.json - nothing is assumed.
"""
import json
import math
import shutil
import sys
from pathlib import Path

import bpy
from mathutils import Vector

ARGS = sys.argv[sys.argv.index("--") + 1:]
BASE = Path(ARGS[0])
TARGETS = [int(x) for x in ARGS[1].split(",")]
REVIEW = "--review" in ARGS
INPUT = BASE / "input"
REPORT = {}


def tris(obj):
    return sum(len(p.vertices) - 2 for p in obj.data.polygons)


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def decimate(obj, target):
    """Collapse decimate to ~target triangles, iterating once to correct the ratio (collapse lands near, not on, the target)."""
    bpy.context.view_layer.objects.active = obj
    for o in bpy.data.objects:
        o.select_set(o == obj)
    # Decimate must be the FIRST modifier so it runs on the bind-pose mesh (the armature modifier follows).
    for _ in range(2):
        before = tris(obj)
        if before <= target * 1.02:
            break
        mod = obj.modifiers.new("assetforge_decimate", "DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = max(0.001, min(1.0, target / before))
        mod.use_collapse_triangulate = True
        while obj.modifiers[0] != mod:
            bpy.ops.object.modifier_move_up(modifier=mod.name)
        bpy.ops.object.modifier_apply(modifier=mod.name)
    # Collapse decimate leaves orphan vertices behind (their faces were removed): drop them so the vertex count (= skinning/upload cost) is honest.
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    bm.to_mesh(obj.data)
    bm.free()
    return tris(obj)


def export(path, armature):
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="SELECT")
    kwargs = dict(filepath=str(path), use_selection=True, apply_unit_scale=True, apply_scale_options="FBX_SCALE_UNITS", axis_forward="-Z", axis_up="Y",
                  add_leaf_bones=False, mesh_smooth_type="FACE")
    if armature:
        kwargs.update(object_types={"ARMATURE", "MESH"}, bake_anim=True, bake_anim_use_all_actions=False, bake_anim_use_nla_strips=True,
                      bake_anim_force_startend_keying=True, bake_anim_simplify_factor=0.0)
    else:
        kwargs.update(object_types={"MESH"}, bake_anim=False)
    bpy.ops.export_scene.fbx(**kwargs)


def copy_support(src, dst):
    for name in ("assetforge-import.json",):
        shutil.copy2(src / name, dst / name)
    for sub in ("textures", "impostor"):
        if (src / sub).is_dir():
            shutil.copytree(src / sub, dst / sub, dirs_exist_ok=True)


def static_category(category, k):
    src, dst = INPUT / category, INPUT / f"p{k}k" / category
    reset()
    bpy.ops.import_scene.fbx(filepath=str(src / "model.fbx"))
    lod0 = next(o for o in bpy.data.objects if o.type == "MESH" and o.name.endswith("_LOD0"))
    before = tris(lod0)
    after = decimate(lod0, k * 1000)
    dst.mkdir(parents=True, exist_ok=True)
    export(dst / "model.fbx", armature=False)
    copy_support(src, dst)
    meta = json.loads((dst / "assetforge-import.json").read_text(encoding="utf-8"))
    meta["lods"][0]["triangles"] = after
    meta["derivedProfile"] = {"profile": f"p{k}k", "target_triangles": k * 1000, "lod0_source_triangles": before, "method": "blender collapse decimate from current LOD0"}
    (dst / "assetforge-import.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    REPORT.setdefault(f"p{k}k", {})[category] = {"lod0_source_triangles": before, "lod0_triangles": after, "target": k * 1000,
                                                  "lods": {o.name: tris(o) for o in bpy.data.objects if o.type == "MESH"}}
    if REVIEW:
        sheet(f"p{k}k", category)


def npc(k):
    src, dst = INPUT / "current" / "npc", INPUT / f"p{k}k" / "npc"
    reset()
    bpy.ops.import_scene.fbx(filepath=str(src / "motion.fbx"))
    mesh = next(o for o in bpy.data.objects if o.type == "MESH")
    arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    # Imported takes are named "<armature>|<clip>"; re-exporting prefixes them again ("A|A|A|Walk") and the importer's clip lookup breaks.
    # Normalise to the bare clip names before export so the take becomes "Humanoid|Walk" / "Humanoid|Run".
    arm.name = "Humanoid"
    for action in bpy.data.actions:
        action.name = "Walk" if "walk" in action.name.lower() else "Run" if "run" in action.name.lower() else action.name
    # Blender 4.4+ actions live in slots. FBX export with bake_anim_use_all_actions only activates the first slot, so the second action (Run) was baked FLAT
    # (199 fcurves, 0 varying) in the first derived packages. Put every action on its own NLA track with its slot set explicitly and export the NLA strips instead.
    ad = arm.animation_data
    ad.action = None
    for act in list(bpy.data.actions):
        track = ad.nla_tracks.new()
        track.name = act.name
        strip = track.strips.new(act.name, int(act.frame_range[0]), act)
        if hasattr(strip, "action_slot") and len(act.slots):
            strip.action_slot = act.slots[0]
    before = tris(mesh)
    after = decimate(mesh, k * 1000)
    dst.mkdir(parents=True, exist_ok=True)
    export(dst / "motion.fbx", armature=True)
    unbound = sum(1 for v in mesh.data.vertices if not any(g.weight > 0 for g in v.groups))
    review = {"status": "needs_review", "bones": len(arm.data.bones), "skin_vertices": len(mesh.data.vertices), "unbound_vertices": unbound,
              "source": "current/npc/motion.fbx", "derived": True, "method": "blender collapse decimate (weights interpolated), same rig and Walk/Run clips",
              "note": "NOT motion-screened: strain/penetration metrics of the current profile do not apply to the decimated mesh; visual review pending."}
    (dst / "review.json").write_text(json.dumps(review, indent=2), encoding="utf-8")
    REPORT.setdefault(f"p{k}k", {})["npc"] = {"source_triangles": before, "triangles": after, "target": k * 1000, "vertices": len(mesh.data.vertices), "bones": len(arm.data.bones),
                                              "unbound_vertices": unbound, "actions": [a.name for a in bpy.data.actions]}
    if REVIEW:
        sheet(f"p{k}k", "npc")


def sheet(profile, category):
    """Geometry review sheet: same camera angles for every profile, flat clay + wire overlay (Workbench, no textures - textured review happens in Unity)."""
    out = BASE / "review" / profile
    out.mkdir(parents=True, exist_ok=True)
    meshes = [o for o in bpy.data.objects if o.type == "MESH" and not o.name.endswith(("_LOD1", "_LOD2"))]
    pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    centre, radius = (lo + hi) / 2, (hi - lo).length / 2
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = scene.render.resolution_y = 768
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "SINGLE"
    scene.display.shading.single_color = (0.72, 0.72, 0.72)
    scene.display.shading.show_cavity = True
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    scene.collection.objects.link(cam)
    scene.camera = cam
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = radius * 2.3
    for name, az, el in (("iso_ne", 45, 28), ("iso_sw", 225, 28), ("front", 0, 5)):
        a, e = math.radians(az), math.radians(el)
        cam.location = centre + Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e))) * radius * 4
        cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(out / f"{category}-{name}.png")
        bpy.ops.render.render(write_still=True)


NPC_ONLY = "--npc-only" in ARGS
for k in TARGETS:
    if not NPC_ONLY:
        static_category("building", k)
        static_category("vehicle", k)
    npc(k)
out = BASE / "derive-report.json"
prev = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
prev.update(REPORT)
out.write_text(json.dumps(prev, indent=2), encoding="utf-8")
print("DERIVE_REPORT", json.dumps(REPORT))
