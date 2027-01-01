"""Executed INSIDE Blender, always in the sandbox (``sandbox.py``), for ``agent.object`` jobs.

    blender -b --factory-startup --python object_runner.py -- build <asset.py> <triangle budget>    -> model.glb, report.json
    blender -b --factory-startup --python object_runner.py -- render <model.glb> <size> <samples> <around> <above>   -> view_<name>.png

``build`` runs a script that an AI wrote. Whatever it leaves in the scene becomes one mesh in metres, standing on the ground at the origin.
``report.json`` comes from the same process, so the worker only uses it as a message for the AI and measures the GLB itself.
"""

import json
import math
import sys
import traceback
from pathlib import Path

import bmesh  # type: ignore[import-not-found]
import bpy  # type: ignore[import-not-found]
from mathutils import Matrix, Vector  # type: ignore[import-not-found]

VIEWS = {"three_quarter": (40, 22), "back": (200, 15)}  # degrees around and above; the front faces -Y in Blender


# ------------------------------------------------------------------------------------------------ helpers the script may use
def _linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def mat(name, color, metallic=0.0, roughness=0.6, alpha=1.0, emission=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    shader = m.node_tree.nodes["Principled BSDF"]
    h = color.lstrip("#")
    rgba = (*(_linear(int(h[i:i + 2], 16) / 255) for i in (0, 2, 4)), 1.0)
    shader.inputs["Base Color"].default_value = rgba
    shader.inputs["Metallic"].default_value = metallic
    shader.inputs["Roughness"].default_value = roughness
    if alpha < 1:
        shader.inputs["Alpha"].default_value = alpha
        m.surface_render_method = "BLENDED"
    if emission > 0:
        shader.inputs["Emission Color"].default_value = rgba
        shader.inputs["Emission Strength"].default_value = emission
    return m


def _smooth(points, closed):
    """A curve through the points. Corners sharper than 40 degrees stay corners. A slope is never longer than the shorter of the two
    steps around its point, so a short step next to a long one does not swing out."""
    pts = [Vector(p) for p in dict.fromkeys(tuple(map(float, p)) for p in points)]
    n = len(pts)
    if n < 4:
        return pts

    def slope(i):
        """The slope of the curve at a point, or None at an end or a corner."""
        if not closed and i in (0, n - 1):
            return None
        a, b = pts[i] - pts[i - 1], pts[(i + 1) % n] - pts[i]
        if min(a.length, b.length) < 1e-9 or a.angle(b) > math.radians(40):
            return None
        return (a.normalized() + b.normalized()).normalized() * min(a.length, b.length)

    slopes = [slope(i) for i in range(n)]
    out = []
    for i in range(n if closed else n - 1):
        j = (i + 1) % n
        p, q = pts[i], pts[j]
        m = q - p if slopes[i] is None else slopes[i]
        k = q - p if slopes[j] is None else slopes[j]
        for t in (0.0, 0.25, 0.5, 0.75):
            out.append(p * (2 * t**3 - 3 * t**2 + 1) + m * (t**3 - 2 * t**2 + t) + q * (3 * t**2 - 2 * t**3) + k * (t**3 - t**2))
    return out if closed else [*out, pts[-1]]


def _add(name, bm, material, location, rotation, smooth, bevel):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = location
    obj.rotation_euler = [math.radians(a) for a in rotation]
    if material is not None:
        mesh.materials.append(material)
    if smooth:
        for p in mesh.polygons:
            p.use_smooth = True
    if bevel > 0:
        b = obj.modifiers.new("bevel", "BEVEL")
        b.width, b.segments, b.limit_method = bevel, 2, "ANGLE"
    return obj


def box(name, size, location=(0, 0, 0), material=None, rotation=(0, 0, 0), bevel=0.0):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((*size, 1)))
    return _add(name, bm, material, location, rotation, False, bevel)


def lathe(name, profile, location=(0, 0, 0), material=None, rotation=(0, 0, 0), segments=32):
    bm = bmesh.new()
    rings = []
    ring_shape = len(profile) > 2 and tuple(profile[0]) == tuple(profile[-1])
    points = _smooth(profile, ring_shape)
    for r, z in [*points, points[0]] if ring_shape else points:
        if r <= 1e-6:
            rings.append([bm.verts.new((0, 0, z))])
        else:
            rings.append([bm.verts.new((r * math.cos(t), r * math.sin(t), z)) for t in (math.tau * i / segments for i in range(segments))])
    for a, b in zip(rings, rings[1:]):
        for i in range(segments):
            j = (i + 1) % segments
            face = [a[i % len(a)], a[j % len(a)], b[j % len(b)], b[i % len(b)]]
            face = list(dict.fromkeys(face))
            if len(face) > 2:
                bm.faces.new(face)
    for ring in () if ring_shape else (rings[0], rings[-1]):
        if len(ring) > 2:
            bm.faces.new(ring)
    obj = _add(name, bm, material, location, rotation, True, 0)
    obj.data.set_sharp_from_angle(angle=math.radians(40))
    return obj


def plate(name, outline, thickness, location=(0, 0, 0), material=None, rotation=(0, 0, 0), bevel=0.0):
    bm = bmesh.new()
    face = bm.faces.new([bm.verts.new((x, -thickness / 2, z)) for x, z in _smooth(outline, True)])
    extruded = bmesh.ops.extrude_face_region(bm, geom=[face])
    bmesh.ops.translate(bm, vec=(0, thickness, 0), verts=[v for v in extruded["geom"] if isinstance(v, bmesh.types.BMVert)])
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
    return _add(name, bm, material, location, rotation, False, bevel)


def tube(name, points, radius, material=None, closed=False, segments=12):
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions, curve.bevel_resolution, curve.resolution_u, curve.use_fill_caps = "3D", max(1, segments // 4 - 1), 6, True
    radii = radius if isinstance(radius, (list, tuple)) else [radius] * len(points)
    curve.bevel_depth = 1.0
    spline = curve.splines.new("NURBS")
    spline.points.add(len(points) - 1)
    for p, co, r in zip(spline.points, points, radii):
        p.co, p.radius = (*co, 1), r
    spline.use_endpoint_u, spline.order_u, spline.use_cyclic_u = not closed, min(4, len(points)), closed
    obj = bpy.data.objects.new(name, curve)
    bpy.context.scene.collection.objects.link(obj)
    if material is not None:
        curve.materials.append(material)
    return obj


def blob(name, size, location=(0, 0, 0), material=None, rotation=(0, 0, 0), detail=3):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=min(5, detail), radius=0.5, matrix=Matrix.Diagonal((*size, 1)))
    return _add(name, bm, material, location, rotation, True, 0)


HELPERS = {f.__name__: f for f in (mat, box, lathe, plate, tube, blob)}


# ------------------------------------------------------------------------------------------------ build
def one_mesh(budget, notes):
    scene = bpy.context.scene
    for o in list(scene.objects):
        if o.type not in {"MESH", "CURVE", "SURFACE", "FONT", "META"} or o.hide_render:
            bpy.data.objects.remove(o, do_unlink=True)
    for o in scene.objects:
        o.hide_viewport = False
        o.hide_set(False)
    parts = list(scene.objects)
    if not parts:
        raise ValueError("the script left no mesh in the scene")
    bpy.context.view_layer.objects.active = parts[0]
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.convert(target="MESH")
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    bpy.ops.object.make_single_user(object=True, obdata=True)
    parts = [o for o in scene.objects if o.type == "MESH" and o.data.polygons]
    if not parts:
        raise ValueError("the meshes of the script have no faces")
    bpy.ops.object.select_all(action="DESELECT")
    for o in parts:
        o.select_set(True)
    bpy.context.view_layer.objects.active = parts[0]
    if len(parts) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    triangles = sum(len(p.vertices) - 2 for p in obj.data.polygons)
    if triangles > budget:
        notes.append(f"{triangles} triangles were reduced to the limit of {budget}")
        for _ in range(4):
            m = obj.modifiers.new("budget", "DECIMATE")
            m.ratio = budget / triangles * 0.98
            bpy.ops.object.modifier_apply(modifier=m.name)
            triangles = sum(len(p.vertices) - 2 for p in obj.data.polygons)
            if triangles <= budget:
                break
    points = [v.co for v in obj.data.vertices]
    lo = Vector(map(min, zip(*points)))
    hi = Vector(map(max, zip(*points)))
    obj.data.transform(Matrix.Translation((-(lo.x + hi.x) / 2, -(lo.y + hi.y) / 2, -lo.z)))
    for m in obj.data.materials:
        if m and m.use_nodes:
            for node in m.node_tree.nodes:
                if node.type == "BSDF_PRINCIPLED" and node.inputs["Base Color"].is_linked:
                    notes.append(f"material {m.name}: node textures are lost in the GLB; use a plain colour")
    obj.name = obj.data.name = "model"
    return [round(v, 4) for v in hi - lo], triangles


def build(script, budget):
    source = Path(script).read_text(encoding="utf-8")
    report = {"ok": False}
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        exec(compile(source, "asset.py", "exec"), {"__name__": "asset", "bpy": bpy, "bmesh": bmesh, "math": math, "Vector": Vector, "Matrix": Matrix, **HELPERS})
        notes = []
        size, triangles = one_mesh(budget, notes)
        bpy.ops.export_scene.gltf(filepath=str(Path("model.glb").resolve()), export_format="GLB", export_yup=True, export_apply=True,
                                  export_normals=True, export_materials="EXPORT", export_cameras=False, export_lights=False)
        report = {"ok": True, "size_m": size, "triangles": triangles, "notes": notes[:10]}
    except BaseException as exc:  # noqa: BLE001 - also SystemExit: the AI gets every reason
        lines = [f"line {f.lineno}: {source.splitlines()[f.lineno - 1].strip()[:160]}" for f in traceback.extract_tb(exc.__traceback__)
                 if f.filename == "asset.py" and 0 < f.lineno <= len(source.splitlines())]
        if isinstance(exc, SyntaxError) and exc.lineno:
            lines.append(f"line {exc.lineno}: {(exc.text or '').strip()[:160]}")
        report["error"] = "\n".join([f"{type(exc).__name__}: {str(exc)[:600]}", *lines[-4:]])
    Path("report.json").write_text(json.dumps(report), encoding="utf-8")


# ------------------------------------------------------------------------------------------------ render
def render(glb, size, samples, around, above):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(Path(glb).resolve()))
    scene = bpy.context.scene
    corners = [o.matrix_world @ Vector(c) for o in scene.objects if o.type == "MESH" for c in o.bound_box]
    lo = Vector(map(min, zip(*corners)))
    hi = Vector(map(max, zip(*corners)))
    centre, radius = (lo + hi) / 2, max((hi - lo).length / 2, 1e-4)
    world = bpy.data.worlds.new("world")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.5, 0.5, 0.5, 1)
    scene.world = world
    for energy, turn in ((2.2, (50, 0, -40)), (0.7, (60, 0, 130))):
        sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
        sun.data.energy, sun.data.angle = energy, math.radians(12)
        sun.rotation_euler = [math.radians(a) for a in turn]
        scene.collection.objects.link(sun)
    camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
    camera.data.lens, camera.data.clip_start, camera.data.clip_end = 70, radius * 0.01, radius * 100
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.engine = "CYCLES"
    scene.cycles.device, scene.cycles.samples, scene.cycles.use_denoising = "CPU", samples, True
    scene.view_settings.view_transform = "Standard"
    scene.render.resolution_x = scene.render.resolution_y = size
    scene.render.film_transparent = True
    scene.render.image_settings.file_format, scene.render.image_settings.color_mode = "PNG", "RGBA"
    for name, (turn, height) in {"reference": (around, above), **VIEWS}.items():
        a, e = math.radians(turn), math.radians(height)
        camera.location = centre + Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e))) * radius * 4.3
        camera.rotation_euler = (centre - camera.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(Path(f"view_{name}.png").resolve())
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    mode, *args = sys.argv[sys.argv.index("--") + 1:]
    if mode == "build":
        build(args[0], int(args[1]))
    else:
        render(args[0], int(args[1]), int(args[2]), float(args[3]), float(args[4]))
