"""Executed INSIDE Blender, always in the sandbox (``sandbox.py``), for ``agent.object`` jobs.

    blender -b --factory-startup --python object_runner.py -- build <asset.py> <triangle budget>    -> model.glb, report.json
    blender -b --factory-startup --python object_runner.py -- render <model.glb> <size> <samples> <around> <above>   -> view_<name>.png
    blender -b --factory-startup --python object_runner.py -- texture <model.glb> <picture.png> <around> <above>       -> textured.glb

``build`` runs a script that an AI wrote. Whatever it leaves in the scene becomes one mesh in metres, standing on the ground at the origin.
``report.json`` comes from the same process, so the worker only uses it as a message for the AI and measures the GLB itself.
"""

import importlib.util
import itertools
import json
import math
import sys
import traceback
from pathlib import Path

import bmesh  # type: ignore[import-not-found]
import bpy  # type: ignore[import-not-found]
import numpy as np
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
    for r, z in _smooth(profile, ring_shape):
        if r <= 1e-6:
            rings.append([bm.verts.new((0, 0, z))])
        else:
            rings.append([bm.verts.new((r * math.cos(t), r * math.sin(t), z)) for t in (math.tau * i / segments for i in range(segments))])
    for a, b in zip(rings, [*rings[1:], rings[0]] if ring_shape else rings[1:]):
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


CUTS = itertools.count()


def cut(name, height, depth, z=(0.0, 1.0), x=(-9.0, 9.0), edge=None, material=None, location=(0, 0, 0)):
    """A part of the real outline of the picture (``outline.npy``), with depth along Y. ``z`` and ``x`` select it, in units of the height."""
    if not Path("outline.npy").is_file():
        raise ValueError("cut() needs a cut-out picture, and this one has a background: use the other helpers")
    grid = np.load("outline.npy", allow_pickle=False)  # how much of each point is inside, top row first
    rows, columns = grid.shape
    edge = depth / 2 if edge is None else edge
    step = 1.0 / (rows - 3)  # one empty point around the outline
    more = 1.5 * step  # neighbouring parts always overlap: no seam between them

    def place(column, row):
        return (column - (columns - 1) / 2) * step, 1 - (row - 1) * step

    spots, faces = {}, []

    def spot(key, column, row):
        return spots.setdefault(key, (len(spots), column, row))[0]

    for r in range(rows - 1):
        for c in range(columns - 1):
            cx, cz = place(c + 0.5, r + 0.5)
            if not (x[0] - more <= cx <= x[1] + more and z[0] - more <= cz <= z[1] + more):
                continue
            ring = [(c, r), (c + 1, r), (c + 1, r + 1), (c, r + 1)]
            face = []
            for a, b in zip(ring, ring[1:] + ring[:1]):
                va, vb = float(grid[a[1], a[0]]), float(grid[b[1], b[0]])
                if va > 0.5:
                    face.append(spot(a, *a))
                if (va > 0.5) != (vb > 0.5):  # the outline crosses this side of the square
                    t = (0.5 - va) / (vb - va)
                    face.append(spot(tuple(sorted((a, b))), a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            values = [float(grid[b, a]) for a, b in ring]
            if len(face) == 6 and len({v > 0.5 for v in values[::2]}) == 1 and sum(values) <= 2:  # only two opposite corners are inside, and not their middle
                first = 0 if values[0] > 0.5 else 1
                faces += [[face[i - 1], face[i], face[(i + 1) % 6]] for i in (first, first + 3)]
            elif len(face) > 2:
                faces.append(face)
    if not faces:
        raise ValueError(f"cut {name!r}: nothing of the outline is in z {z}, x {x}")
    flat = np.array([place(c, r) for _, c, r in spots.values()]) * height
    border = []
    for r in range(rows - 1):  # the whole outline, also where this part is cut off from the rest
        for c in range(columns - 1):
            for a, b in (((c, r), (c + 1, r)), ((c, r), (c, r + 1))):
                va, vb = float(grid[a[1], a[0]]), float(grid[b[1], b[0]])
                if (va > 0.5) != (vb > 0.5):
                    t = (0.5 - va) / (vb - va)
                    border.append(place(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    border = np.array(border) * height
    inside = np.concatenate([np.sqrt(((part[:, None] - border[None]) ** 2).sum(2)).min(1) for part in np.array_split(flat, len(flat) // 500 + 1)])
    half = np.full(len(flat), depth / 2) if edge <= 0 else depth / 2 * np.sqrt(1 - (1 - np.clip(inside / edge, 0, 1)) ** 2)
    half[half < depth * 1e-3] = 0
    half *= 1 + 0.01 * next(CUTS)  # two surfaces in exactly the same place, where parts overlap, would show as a black stripe
    bm = bmesh.new()
    front = [bm.verts.new((px, -h, pz)) for (px, pz), h in zip(flat, half)]
    back = [f if h == 0 else bm.verts.new((px, h, pz)) for f, (px, pz), h in zip(front, flat, half)]
    sides = {}
    for face in faces:
        bm.faces.new([front[i] for i in face])
        mirrored = [back[i] for i in reversed(face)]
        if any(half[i] > 0 for i in face):
            bm.faces.new(mirrored)
        for a, b in zip(face, face[1:] + face[:1]):
            sides[(a, b)] = None
    for a, b in sides:
        if (b, a) not in sides:  # a border of this part: closed between front and back
            wall = list(dict.fromkeys([front[b], front[a], back[a], back[b]]))
            if len(wall) > 2:
                bm.faces.new(wall)
    obj = _add(name, bm, material, location, (0, 0, 0), True, 0)
    obj.data.set_sharp_from_angle(angle=math.radians(50))
    return obj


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


def tilt(degrees):
    """Turns everything built so far in the picture plane, clockwise as seen from the front."""
    bpy.context.view_layer.update()
    turn = Matrix.Rotation(math.radians(degrees), 4, "Y")
    for obj in bpy.context.scene.objects:
        if obj.parent is None:
            obj.matrix_world = turn @ obj.matrix_world


HELPERS = {f.__name__: f for f in (mat, box, lathe, plate, cut, tube, blob, tilt)}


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
    spec = importlib.util.spec_from_file_location("sandbox", Path(__file__).with_name("sandbox.py"))
    sandbox = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sandbox)
    sandbox.forbid_exec()
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        exec(compile(source, "asset.py", "exec"), {"__name__": "asset", "bpy": bpy, "bmesh": bmesh, "math": math, "Vector": Vector, "Matrix": Matrix, **HELPERS})
        notes = []
        size, triangles = one_mesh(budget, notes)
        bpy.ops.export_scene.gltf(filepath=str(Path("model.glb").resolve()), export_format="GLB", export_yup=True, export_apply=True,
                                  export_normals=True, export_materials="EXPORT", export_cameras=False, export_lights=False)
        report = {"ok": True, "size_m": size, "triangles": triangles, "notes": notes[:10]}
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - the AI gets every reason
        lines = [f"line {f.lineno}: {source.splitlines()[f.lineno - 1].strip()[:160]}" for f in traceback.extract_tb(exc.__traceback__)
                 if f.filename == "asset.py" and 0 < f.lineno <= len(source.splitlines())]
        if isinstance(exc, SyntaxError) and exc.lineno:
            lines.append(f"line {exc.lineno}: {(exc.text or '').strip()[:160]}")
        report["error"] = "\n".join([f"{type(exc).__name__}: {str(exc)[:600]}", *lines[-4:]])
    Path("report.json").write_text(json.dumps(report), encoding="utf-8")


# ------------------------------------------------------------------------------------------------ render
def load(glb):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(Path(glb).resolve()))
    corners = [o.matrix_world @ Vector(c) for o in bpy.context.scene.objects if o.type == "MESH" for c in o.bound_box]
    lo, hi = Vector(map(min, zip(*corners))), Vector(map(max, zip(*corners)))
    return (lo + hi) / 2, max((hi - lo).length / 2, 1e-4)


def look(camera, centre, radius, around, above):
    a, e = math.radians(around), math.radians(above)
    camera.location = centre + Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e))) * radius * 4.3
    camera.rotation_euler = (centre - camera.location).to_track_quat("-Z", "Y").to_euler()


def add_camera(radius):
    camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
    camera.data.lens, camera.data.clip_start, camera.data.clip_end = 70, radius * 0.01, radius * 100
    bpy.context.scene.collection.objects.link(camera)
    bpy.context.scene.camera = camera
    return camera


def texture(glb, picture, around, above):
    """Projects the cut-out picture onto the faces that its camera sees. ``picture`` is cropped to the object, so its edges are the outline."""
    from bpy_extras.object_utils import world_to_camera_view  # type: ignore[import-not-found]

    centre, radius = load(glb)
    scene = bpy.context.scene
    obj = next(o for o in scene.objects if o.type == "MESH")
    mesh, world = obj.data, obj.matrix_world
    camera = add_camera(radius)
    look(camera, centre, radius, around, above)
    bpy.context.view_layer.update()
    seen = [world_to_camera_view(scene, camera, world @ v.co) for v in mesh.vertices]
    lo = [min(p[i] for p in seen) for i in (0, 1)]
    span = [max(max(p[i] for p in seen) - lo[i], 1e-9) for i in (0, 1)]
    uv = mesh.uv_layers.new(name="UVMap") if not mesh.uv_layers else mesh.uv_layers[0]
    photo = mat("photo", "#ffffff", roughness=0.55)
    shader = photo.node_tree.nodes["Principled BSDF"]
    node = photo.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = bpy.data.images.load(str(Path(picture).resolve()))
    photo.node_tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])
    if not mesh.materials:  # else the photo would be the first material, which every face already has
        mesh.materials.append(mat("plain", "#8a8a8a"))
    mesh.materials.append(photo)
    slot, depsgraph = len(mesh.materials) - 1, bpy.context.evaluated_depsgraph_get()
    eyes, grazing = [camera.location.copy()], 0.12
    if abs(around) < 10 and abs(above) < 10:  # a thing photographed flat: its back looks like its front
        eyes.append(centre * 2 - eyes[0])
        grazing = 0.02  # front and back meet at the edge: no plain stripe between them
    for face in mesh.polygons:
        middle = world @ face.center
        normal = (world.to_3x3() @ face.normal).normalized()
        points = [middle, *(middle.lerp(world @ mesh.vertices[i].co, 0.6) for i in face.vertices)]
        for eye in eyes:
            if normal.dot((eye - middle).normalized()) < grazing:
                continue
            if any((hit := scene.ray_cast(depsgraph, eye, (p - eye).normalized()))[0] and (hit[1] - p).length < radius * 0.02 for p in points):
                face.material_index = slot
                break
        for loop in face.loop_indices:
            point = seen[mesh.loops[loop].vertex_index]
            uv.data[loop].uv = ((point[0] - lo[0]) / span[0], (point[1] - lo[1]) / span[1])
    bpy.data.objects.remove(camera)
    bpy.ops.export_scene.gltf(filepath=str(Path("textured.glb").resolve()), export_format="GLB", export_yup=True, export_normals=True, export_materials="EXPORT",
                              export_image_format="JPEG", export_image_quality=88, export_cameras=False, export_lights=False)


def render(glb, size, samples, around, above):
    centre, radius = load(glb)
    scene = bpy.context.scene
    world = bpy.data.worlds.new("world")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.5, 0.5, 0.5, 1)
    scene.world = world
    for energy, turn in ((2.2, (50, 0, -40)), (0.7, (60, 0, 130))):
        sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
        sun.data.energy, sun.data.angle = energy, math.radians(12)
        sun.rotation_euler = [math.radians(a) for a in turn]
        scene.collection.objects.link(sun)
    camera = add_camera(radius)
    scene.render.engine = "CYCLES"
    scene.cycles.device, scene.cycles.samples, scene.cycles.use_denoising = "CPU", samples, True
    scene.view_settings.view_transform = "Standard"
    scene.render.resolution_x = scene.render.resolution_y = size
    scene.render.film_transparent = True
    scene.render.image_settings.file_format, scene.render.image_settings.color_mode = "PNG", "RGBA"
    for name, (turn, height) in {"reference": (around, above), **VIEWS}.items():
        look(camera, centre, radius, turn, height)
        scene.render.filepath = str(Path(f"view_{name}.png").resolve())
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    mode, *args = sys.argv[sys.argv.index("--") + 1:]
    if mode == "build":
        build(args[0], int(args[1]))
    elif mode == "texture":
        texture(args[0], args[1], float(args[2]), float(args[3]))
    else:
        render(args[0], int(args[1]), int(args[2]), float(args[3]), float(args[4]))
