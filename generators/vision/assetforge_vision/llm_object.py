"""What the gateway model is asked in ``agent.object`` jobs: a Blender script of the thing in the picture, then a review of its renders.

Its script IS executed, unlike every other answer of the AI: by the worker, in the sandbox of ``assetforge_export.sandbox``. ``check_code``
only answers sooner and more clearly than a failed run; the sandbox is what keeps the worker safe.
"""

from __future__ import annotations

import ast
import io

import numpy as np
from PIL import Image

PROMPT_VERSION = "object-4"
MAX_CODE = 40_000
MAX_ANSWER = 9000  # tokens: a longer answer is a model that lost its way, and would only end at the time limit
REASONING = "low"  # the code matters, not long thinking: a local model answers several times sooner

CAMERA = {"camera_around": {"type": "number", "description": "degrees the reference camera stands to the right of the front (-90 to 90)"},
          "camera_above": {"type": "number", "description": "degrees the reference camera looks down (0 = level, 90 = from straight above)"}}
CODE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["subject", "camera_around", "camera_above", "code"],
    "properties": {"subject": {"type": "string", "description": "what the thing is, in a few words"}, **CAMERA,
                   "code": {"type": "string", "description": "the complete Python script"}},
}
REVIEW_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["score", "issues", "camera_around", "camera_above", "code"],
    "properties": {"score": {"type": "number", "description": "0 to 10"},
                   "issues": {"type": "array", "items": {"type": "string"}}, **CAMERA,
                   "code": {"type": "string", "description": "the complete corrected Python script"}},
}

SYSTEM = ("You are a senior 3D artist who builds game assets by writing Blender 4.5 Python. You model the real object with clean, recognisable "
          "shapes and the right proportions and colours. You answer only with the JSON document of the given schema.")

RULES = """Rules for the script:
- It runs in an empty scene. `bpy`, `bmesh`, `math`, `Vector` and `Matrix` are already there. You may import only math, random, mathutils, bmesh, bpy and numpy.
- Metres, real-world size. Z is up, the FRONT of the object faces -Y.
- camera_around and camera_above say from where the reference was taken; the model is rendered from there to compare it. A can, mug or box stands upright
  and the picture usually looks down on it (camera_above 15 to 40). A flat or long thing (knife, axe, tool, cloth) that fills the picture is built in the
  X-Z plane exactly as the picture shows it, also when it is diagonal, with camera_around 0 and camera_above 0. Then the measured outline fits directly.
- Model the object only: no ground, background, camera, light, text labels, shadow or packaging that is not part of it.
- It is a solid 3D object: give every part its real depth along Y. Parts must touch or overlap slightly; nothing floats.
- At most {budget} triangles. Put them where the silhouette needs them.
{surface}
- Prefer the helpers. Use bpy or bmesh yourself only for shapes they cannot make. No bpy.ops that need a window, no files, no render, no export.

Helpers (all return the object; rotation is in degrees around X, Y, Z; location is the origin of the shape):
  mat(name, "#rrggbb", metallic=0, roughness=0.6, alpha=1, emission=0)
  box(name, (x, y, z), location, material, rotation, bevel=0)          centred on location; bevel in metres
  lathe(name, [(radius, z), ...], location, material, rotation, segments=32)    round things around Z: cans, bottles, handles, wheels, rings (repeat the
      first point at the end for a ring); radius 0 closes an end. 6 to 14 points: a smooth curve goes through them, and corners sharper than 40 degrees stay
  plate(name, [(x, z), ...], thickness, location, material, rotation, bevel=0)  an outline drawn in the X-Z plane (as seen from the front) with depth along Y:
      blades, boards, fabric panels, labels. Draw real outlines with 12 to 60 points, in order, without crossing lines; smoothed like lathe
{cut}  tube(name, [(x, y, z), ...], radius, material, closed=False, segments=12)     a smooth tube along points; radius may be a list, one per point: wires, straps,
      handles, stems, limbs
  blob(name, (x, y, z), location, material, rotation, detail=3)        an ellipsoid of that size: organic lumps, knobs
  tilt(degrees)      turns everything built so far in the picture plane, clockwise as seen from the front. For a diagonal round thing: build it upright
      around Z, then call tilt() once at the end
The helpers return normal Blender objects: you can still change obj.location, obj.scale, obj.rotation_euler (radians) or add modifiers (subdivision, mirror,
boolean, solidify). Modifiers are applied for you.

Example (a red mug):
red = mat("red", "#b3261e", roughness=0.35)
lathe("cup", [(0, 0), (0.038, 0), (0.041, 0.004), (0.041, 0.095), (0.037, 0.095), (0.036, 0.006), (0, 0.006)], (0, 0, 0), red)
tube("handle", [(0.038, 0, 0.078), (0.068, 0, 0.080), (0.072, 0, 0.045), (0.060, 0, 0.022), (0.038, 0, 0.020)], 0.0055, red)"""


CUT = """  cut(name, height, depth, z=(0, 1), x=(-9, 9), edge=None, material=None)       the best helper: a part cut out of the REAL outline of the picture, in its
      place, with depth along Y. height = real height in metres of the WHOLE object in the picture, the same in every cut. z and x choose the part, in the
      units of the measured outline. edge = how far in from the outline it takes to reach the full depth, in metres: default depth / 2 (rounded rim);
      0 = flat plate with a sharp rim; about half the width of the part = a round rod or a plump body; much more = a lens or a blade that thins out
"""
CUT_RULE = """- FIRST decide how to build it:
  A. Clothes, bags, cloth, animals, plants, food, body parts, jewellery, paper, and everything flat or soft: exactly ONE cut() of the whole outline, and nothing
     else. Sleeves, fins, ears, straps, holes and leaves are already in the outline. Camera 0 and 0. The whole script is two lines.
  B. Tools, weapons and other things seen from their broad side: one cut() per part that has its own depth or material (two to four). Camera 0 and 0.
  C. Only a can, mug, bottle, pan, box or device that the camera looks down on: the other helpers, with its real camera angle.
  In A and B never draw a shape with plate(), tube(), lathe() or bmesh: the outline has it exactly, your drawing does not.
"""
CUT_EXAMPLE = """

Example (a jacket, a fish, a glove, a slice of bread: one cut):
denim = mat("denim", "#4a6484", roughness=0.9)
cut("jacket", 0.72, 0.07, edge=0.04, material=denim)

Example (an axe, seen from its side; the head is the part above z 0.68, and the handle goes up into it):
steel = mat("steel", "#6b625c", metallic=0.8, roughness=0.5)
wood = mat("wood", "#9f846b", roughness=0.7)
cut("head", 0.38, 0.034, z=(0.68, 1), edge=0.05, material=steel)
cut("handle", 0.38, 0.028, z=(0, 0.72), edge=0.017, material=wood)"""
PROJECTED = """- SHAPE ONLY. Afterwards the reference picture itself is projected onto your model from the reference camera, so print, labels, rust, grain, seams, stains,
  small bumps and scratches appear by themselves. Never model them: a shape that only stands for a surface detail spoils the picture. What counts is the
  outline, the parts and their depth.
- One mat() per real material, in its plain average colour; it shows on the sides and the back, where the picture does not reach."""
PLAIN = """- Plain colours only, one material per visible colour, made with mat(). Node textures, images and UVs are lost. Small painted details (a label, a stripe,
  a logo) are thin separate shapes that stand 0.5 mm or more in front of the surface."""


def _rules(budget: int, measured: str) -> str:
    """A picture that can be measured is a cut-out, and only a cut-out is projected onto the model."""
    cut_out = bool(measured)
    return (RULES.replace("{budget}", str(budget)).replace("{surface}", CUT_RULE + PROJECTED if cut_out else PLAIN).replace("{cut}", CUT if cut_out else "")
            + (CUT_EXAMPLE if cut_out else ""))


def code_prompt(n_images: int, budget: int, measured: str = "", subject: str = "", error: str = "", previous: str = "") -> str:
    parts = [f"You get {n_images} reference picture(s) of ONE object. Write a Blender script that builds it.",
             "Look first: what it is, its real size, its parts, the silhouette of each part, which colour each part has. Then write the script.",
             _rules(budget, measured)]
    if measured:
        parts.append(f"MEASURED in the first picture (exact, use it):\n{measured}")
    if subject:
        parts.append(f"Its file is called \"{subject}\". That is a hint; trust the picture.")
    if error:
        parts.append(f"Your previous script failed. Fix the cause and answer with the whole script again.\nERROR:\n{error}\nPREVIOUS SCRIPT:\n{previous}")
    return "\n\n".join(parts)


def review_prompt(n_refs: int, n_renders: int, budget: int, code: str, facts: str, measured: str = "", comparison: str = "") -> str:
    return "\n\n".join([
        f"The first {n_refs} picture(s) are the REFERENCE. The next {n_renders} are RENDERS of the model that your script built: "
        "from the camera of the reference, three-quarter, back.",
        "Compare them like a strict art director. First the silhouette and the proportions of the first render against the reference, then missing or "
        "floating parts and depth." + (" The renders are still in plain colours: ignore every difference that is only on the surface." if measured
                                       else " Then colours and small details."),
        "Answer with: score = 0 to 10 (10: the same object; 7: recognisable at once, with visible differences; below 5: wrong shape or parts missing); "
        "issues = the concrete differences, worst first; code = the WHOLE corrected script. Change what the issues name and keep what is right."
        + (" When the outline overlap is 90% or more, the shape is right from this side: then correct only depth, edge and materials, and add no parts."
           if comparison and "cut(" in code else ""),
        _rules(budget, measured), *([f"MEASURED in the reference:\n{measured}"] if measured else []),
        *([f"MEASURED in the first render:\n{comparison}"] if comparison else []), f"The model: {facts}", f"CURRENT SCRIPT:\n{code}"])


# ------------------------------------------------------------------------------------------------ measuring pictures
BACKDROP = (226, 226, 226)


def _mask(image: Image.Image) -> np.ndarray | None:
    """The object of a cut-out picture, cropped to it. None when the picture has a background: then nothing exact can be measured."""
    if "A" not in image.getbands():
        return None
    solid = np.asarray(image.getchannel("A")) > 127
    if not 0.005 < solid.mean() < 0.98:
        return None
    rows, columns = np.flatnonzero(solid.any(1)), np.flatnonzero(solid.any(0))
    return solid[rows[0]:rows[-1] + 1, columns[0]:columns[-1] + 1]


def measure(data: bytes, rows: int = 24) -> str:
    """Outline and main colours of a cut-out picture, in the units a script can use. Empty when the picture has a background."""
    with Image.open(io.BytesIO(data)) as opened:
        image = opened.convert("RGBA") if opened.mode in ("RGBA", "LA", "P") else opened.convert("RGB")
    mask = _mask(image)
    if mask is None:
        return ""
    height, width = mask.shape
    lines = [f"width : height = {width / height:.3f} : 1. Outline by height, as x ranges (x = 0 is the middle, z = 0 the bottom, height = 1):"]
    for i in range(rows):
        z = 1 - (i + 0.5) / rows
        line = np.concatenate(([False], mask[min(height - 1, int((i + 0.5) / rows * height))], [False])).astype(np.int8)
        edges = np.flatnonzero(np.diff(line))
        spans = [(a, b) for a, b in zip(edges[::2], edges[1::2], strict=True) if b - a > width * 0.01]
        lines.append(f"z {z:.2f}: " + ", ".join(f"{(a - width / 2) / height:+.3f}..{(b - width / 2) / height:+.3f}" for a, b in spans))
    pixels = np.asarray(image.convert("RGB"))[np.asarray(image.getchannel("A")) > 200]
    if len(pixels):
        sample = Image.fromarray(pixels[:: max(1, len(pixels) // 40_000)][None])
        palette = sample.quantize(7)
        colours = palette.getpalette() or []
        counts = sorted(palette.getcolors() or [], reverse=True)
        total = sum(n for n, _ in counts)
        lines.append("Main colours, with the light of the photo in them: "
                     + ", ".join("#{:02x}{:02x}{:02x} {}%".format(*colours[c * 3:c * 3 + 3], round(100 * n / total)) for n, c in counts))
    return "\n".join(lines)


def outline_grid(data: bytes, rows: int = 72) -> np.ndarray | None:
    """The outline as a small grid with one empty point around it: how much of each point is inside. For the helper cut()."""
    with Image.open(io.BytesIO(data)) as image:
        mask = _mask(image)
    if mask is None:
        return None
    wide = mask.shape[1] / mask.shape[0]
    rows = max(8, round(rows * min(1.0, 4 / wide)))  # coarser in both directions for a very wide thing
    small = Image.fromarray(mask.astype(np.uint8) * 255).resize((max(2, round(wide * (rows - 1)) + 1), rows), Image.Resampling.BOX)
    grid = np.pad(np.asarray(small, np.float32) / 255, 1)
    solid = np.pad(grid > 0.5, 1)
    near = np.any([np.roll(solid, (y, x), (0, 1)) for y in (-1, 0, 1) for x in (-1, 0, 1)], axis=0)[1:-1, 1:-1]
    return np.where((grid > 0.1) & ~near, 0.7, grid)  # a wire or a rim thinner than a step would disappear


def _blur(layer: np.ndarray, radius: int) -> np.ndarray:
    """Mean of the square around each pixel; outside the picture counts as 0."""
    for axis in (0, 1):
        sums = np.cumsum(np.pad(layer, [(radius + 1, radius) if a == axis else (0, 0) for a in (0, 1)]), axis=axis, dtype=np.float64)
        ends = [slice(None)] * 2
        starts = [slice(None)] * 2
        ends[axis], starts[axis] = slice(2 * radius + 1, None), slice(None, -2 * radius - 1)
        layer = (sums[tuple(ends)] - sums[tuple(starts)]) / (2 * radius + 1)
    return layer


def projection(data: bytes, side: int = 1024) -> Image.Image | None:
    """The object cropped to its outline, with its colours continued past the edge so that no background shows at a seam. None without a cut-out."""
    with Image.open(io.BytesIO(data)) as opened:
        image = opened.convert("RGBA") if "A" in opened.getbands() else opened.convert("RGB")
    if _mask(image) is None:
        return None
    image = image.crop(image.getchannel("A").point(lambda a: 255 if a > 127 else 0).getbbox())
    image.thumbnail((side, side))
    alpha = np.asarray(image.getchannel("A"), np.float32)[..., None] / 255
    solid = 0.9 if (alpha >= 0.9).any() else 0.5  # the soft edge still has background in it
    weight = (alpha >= solid).astype(np.float32)
    out = np.array(image.convert("RGB"), np.float32)
    colour, known = out * weight, weight[..., 0] > 0
    for radius in (1, 2, 4, 8, 16, 32, 64, 128):
        spread = _blur(weight[..., 0], radius)
        fill = ~known & (spread > 0.01)
        for channel in range(3):
            out[..., channel][fill] = (_blur(colour[..., channel], radius) / np.maximum(spread, 1e-6))[fill]
        known |= fill
    out[~known] = colour[weight[..., 0] > 0].mean(0)
    return Image.fromarray(out.clip(0, 255).astype(np.uint8))


def outline_match(reference: bytes, render: bytes) -> float | None:
    """How much two cut-out silhouettes overlap when both fill the same height (1 = the same outline)."""
    shapes = []
    for data in (reference, render):
        with Image.open(io.BytesIO(data)) as image:
            mask = _mask(image)
        if mask is None:
            return None
        shapes.append(mask)
    height = 256 * min(1.0, 4 / max(s.shape[1] / s.shape[0] for s in shapes))  # the same scale for both, and at most 1024 wide
    shapes = [np.asarray(Image.fromarray(s).resize((max(1, round(s.shape[1] / s.shape[0] * height)), max(1, round(height))))) for s in shapes]
    wide = max(s.shape[1] for s in shapes)
    a, b = (np.pad(s, ((0, 0), ((wide - s.shape[1]) // 2, wide - s.shape[1] - (wide - s.shape[1]) // 2))) for s in shapes)
    return float((a & b).sum() / max(1, (a | b).sum()))


def flatten(data: bytes, side: int = 1024) -> bytes:
    """A JPEG on the same plain backdrop, so that the reference and the renders look alike to the model."""
    with Image.open(io.BytesIO(data)) as opened:
        image = opened.convert("RGBA")
    image.thumbnail((side, side))
    flat = Image.new("RGB", image.size, BACKDROP)
    flat.paste(image, mask=image.getchannel("A"))
    out = io.BytesIO()
    flat.save(out, "JPEG", quality=90)
    return out.getvalue()


ALLOWED_IMPORTS = {"bpy", "bmesh", "math", "mathutils", "random", "numpy", "colorsys", "itertools", "functools", "collections"}
FORBIDDEN_NAMES = {"open", "exec", "eval", "compile", "__import__", "input", "breakpoint", "globals", "vars"}


def check_code(code: str) -> str:
    """Why this script will not be run, or an empty string."""
    if len(code) > MAX_CODE:
        return f"the script is longer than {MAX_CODE} characters"
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        return f"SyntaxError: {exc}"
    for node in ast.walk(tree):
        names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                 else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
        if bad := next((n for n in names if n.split(".")[0] not in ALLOWED_IMPORTS), None):
            return f"line {node.lineno}: import of {bad!r} is not allowed"
        if isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            return f"line {node.lineno}: {node.id} is not allowed"
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            return f"line {node.lineno}: {node.attr} is not allowed"
    return ""
