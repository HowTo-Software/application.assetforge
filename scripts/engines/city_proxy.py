"""Reconstruct and texture a planar visual hull from the master's orthographic views."""

import bpy
import numpy as np
from mathutils import Vector

from city_retopology import render, view_direction


ORTHOS = (("south", 0, 0), ("east", 90, 0), ("north", 180, 0),
          ("west", 270, 0), ("roof", 0, 90), ("base", 0, -90))
FACE_VIEWS = ((3, 1), (0, 2), (5, 4))


def basis(azimuth, elevation):
    rotation = (-view_direction(azimuth, elevation)).to_track_quat("-Z", "Y")
    return np.asarray([tuple(rotation @ Vector(axis)) for axis in ((1, 0, 0), (0, 1, 0))], dtype=np.float32)


def city_shots(high, framing, views, pixels):
    coords = np.empty(len(high.data.vertices) * 3, dtype=np.float32)
    high.data.vertices.foreach_get("co", coords)
    coords = coords.reshape(-1, 3) - np.asarray(framing[0], dtype=np.float32)
    shots = {}
    for name, azimuth, elevation in views:
        xy = coords @ basis(azimuth, elevation).T
        height = float(np.ptp(xy[:, 1]))
        if height <= 0:
            raise ValueError("Master has no projected height")
        width, vertical = np.maximum(abs(xy.min(axis=0)), abs(xy.max(axis=0))) * 2.16
        density = (max(512, pixels) + 4) / height
        dimensions = np.maximum(8, np.rint(np.asarray([width, vertical]) * density)).astype(int)
        shots[name] = (float(max(dimensions) / density), int(dimensions[0]), int(dimensions[1]))
    return shots


def bake_views(high, framing, scratch, threads, load_pixels):
    render(high, framing, scratch, "projection", 256, threads, ORTHOS, standard=True)
    return [load_pixels(scratch / f"projection-{name}.png") for name, _, _ in ORTHOS]


def projection_uv(coords, framing, view):
    _, azimuth, elevation = ORTHOS[view]
    center, extent = framing
    return (coords - np.asarray(center)) @ basis(azimuth, elevation).T / (1.06 * extent) + .5


def hull_grid(high, framing, photos, count, city_masks):
    bounds = np.asarray(high.bound_box, dtype=np.float32)
    start = bounds.min(axis=0)
    extent = bounds.max(axis=0) - start
    shape = np.maximum(2, np.ceil(extent * count / extent.max())).astype(int)
    step = extent / shape
    coords = (np.moveaxis(np.indices(tuple(shape)), 0, -1).reshape(-1, 3) + .5) * step + start
    occupied = np.ones(len(coords), dtype=bool)
    projections = [(photo, projection_uv(coords, framing, i)) for i, photo in enumerate(photos)]
    for photo, (azimuth, elevation), (scale, width, height) in city_masks:
        world = np.asarray((width, height)) * scale / max(width, height)
        uv = (coords - np.asarray(framing[0])) @ basis(azimuth, elevation).T / world + .5
        projections.append((photo, uv))
    for photo, uv in projections:
        size = np.asarray(photo.shape[1::-1])
        indexes = (uv * size).astype(int).clip(0, size - 1)
        occupied &= photo[indexes[:, 1], indexes[:, 0], 3] > .22
    return occupied.reshape(tuple(shape)), start, step


def solid_slices(occupied):
    """Square up compact architectural volumes while leaving setbacks and wings."""
    for slice_ in np.moveaxis(occupied, 2, 0):
        x, y = np.nonzero(slice_)
        if len(x):
            rectangle = slice_[x.min():x.max() + 1, y.min():y.max() + 1]
            if rectangle.mean() >= .82:
                rectangle[:] = True


def vehicle_parts(occupied):
    """Label disconnected low undercarriage islands before merging planar faces."""
    bands = np.zeros_like(occupied, dtype=np.int32)
    bands[occupied] = 1
    floor = max(1, round(occupied.shape[2] * .25))
    bottom = bands[:, :, :floor]
    remaining = {tuple(point) for point in np.argwhere(bottom)}
    label = 2
    while remaining:
        stack = [remaining.pop()]
        while stack:
            point = stack.pop()
            bottom[point] = label
            for axis in range(3):
                for direction in (-1, 1):
                    next_ = list(point)
                    next_[axis] += direction
                    next_ = tuple(next_)
                    if next_ in remaining:
                        remaining.remove(next_)
                        stack.append(next_)
        label += 1
    return bands, label - 2


def rectangles(mask):
    while mask.any():
        y, x = np.argwhere(mask)[0]
        end_x = x + 1
        while end_x < mask.shape[1] and mask[y, end_x]:
            end_x += 1
        end_y = y + 1
        while end_y < mask.shape[0] and mask[end_y, x:end_x].all():
            end_y += 1
        mask[y:end_y, x:end_x] = False
        yield x, y, end_x, end_y


def extend_colors(photo):
    pixels = photo.copy()
    known = pixels[:, :, 3] > .2
    for _ in range(24):
        for axis in (0, 1):
            for direction in (-1, 1):
                propagated = np.roll(known, direction, axis=axis) & ~known
                border = [slice(None)] * 2
                border[axis] = 0 if direction == 1 else -1
                propagated[tuple(border)] = False
                pixels[propagated, :3] = np.roll(pixels[:, :, :3], direction, axis=axis)[propagated]
                known |= propagated
    pixels[~known, :3] = np.median(pixels[known, :3], axis=0) if known.any() else .5
    pixels[:, :, 3] = 1
    return pixels


def photo_material(root, photos):
    if (mat := bpy.data.materials.get("AssetForge projected atlas")) is not None:
        return mat
    tile = photos[0].shape[0]
    atlas = np.zeros((2 * tile, 3 * tile, 4), dtype=np.float32)
    for view, photo in enumerate(photos):
        x, y = view % 3 * tile, view // 3 * tile
        atlas[y:y + tile, x:x + tile] = extend_colors(photo)
    tmp = bpy.data.images.new("Projected city atlas", 3 * tile, 2 * tile, alpha=True)
    tmp.colorspace_settings.name = "Non-Color"
    tmp.pixels.foreach_set(atlas.ravel())
    path = root / "projected-atlas.png"
    tmp.filepath_raw, tmp.file_format = str(path), "PNG"
    tmp.save()
    bpy.data.images.remove(tmp)
    image = bpy.data.images.load(str(path), check_existing=False)
    image.pack()
    mat = bpy.data.materials.new("AssetForge projected atlas")
    mat.use_nodes = True
    tree = mat.node_tree
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    tree.links.new(texture.outputs["Color"], tree.nodes["Material Output"].inputs["Surface"])
    mat["assetforge_unlit"] = True
    return mat


def project_surfaces(obj, framing, photos, scratch, face_views=None):
    mesh = obj.data
    mesh.materials.clear()
    mesh.materials.append(photo_material(scratch, photos))
    if face_views is None:
        face_views = []
        for face in mesh.polygons:
            axis = max(range(3), key=lambda i: abs(face.normal[i]))
            face_views.append(FACE_VIEWS[axis][face.normal[axis] > 0])
    uv = mesh.uv_layers.new(name="Directional atlas")
    mesh.uv_layers.active = uv
    uv.active_render = True
    coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", coords)
    coords = coords.reshape(-1, 3)
    tile = photos[0].shape[0]
    projected = []
    for view in range(len(ORTHOS)):
        pixels = projection_uv(coords, framing, view).clip(.5 / tile, 1 - .5 / tile)
        projected.append((pixels + (view % 3, view // 3)) / (3, 2))
    for polygon, view in zip(mesh.polygons, face_views):
        polygon.material_index = 0
        for loop in polygon.loop_indices:
            uv.data[loop].uv = projected[view][mesh.loops[loop].vertex_index]


def build_proxy(high, framing, photos, city_masks, scratch, category, resolution):
    occupied, start, step = hull_grid(high, framing, photos, resolution, city_masks)
    if not occupied.any():
        raise ValueError("Orthographic masks have no occupied cells")
    if category == "building":
        solid_slices(occupied)
    labels, parts = vehicle_parts(occupied) if category == "vehicle" else (occupied.astype(int), 0)
    coordinates, vertices, faces, face_views = {}, [], [], []
    for axis, views in enumerate(FACE_VIEWS):
        u, v = (axis + 1) % 3, (axis + 2) % 3
        mask = np.transpose(labels, (axis, v, u))
        for sign, view in zip((-1, 1), views):
            for layer, cells in enumerate(mask):
                neighbor = layer + sign
                visible = cells > 0
                if 0 <= neighbor < len(mask):
                    visible &= mask[neighbor] == 0
                for part in np.unique(cells[visible]):
                    for x0, y0, x1, y1 in rectangles(visible & (cells == part)):
                        face = []
                        for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
                            point = [0, 0, 0]
                            point[axis], point[u], point[v] = layer + (sign > 0), x, y
                            index = coordinates.setdefault(tuple(point), len(vertices))
                            if index == len(vertices):
                                vertices.append(start + step * point)
                            face.append(index)
                        faces.append(face if sign > 0 else face[::-1])
                        face_views.append(view)
    mesh = bpy.data.meshes.new("Planar city proxy")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new("Planar city proxy", mesh)
    bpy.context.collection.objects.link(obj)
    project_surfaces(obj, framing, photos, scratch, face_views)
    return obj, {"grid": list(map(int, occupied.shape)), "occupancy": int(occupied.sum()),
                 "undercarriage_parts": parts, "atlas_views": len(photos)}
