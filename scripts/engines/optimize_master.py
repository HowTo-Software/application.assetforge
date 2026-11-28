#!/usr/bin/env python3
"""Write an optional GLB derivative with gltfpack and retain the original master."""

import argparse
import hashlib
import json
import struct
import subprocess
import tempfile
from pathlib import Path


def _dimensions(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        return struct.unpack_from(">II", data, 16)
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        kind = data[12:16]
        if kind == b"VP8X" and len(data) >= 30:
            return tuple(1 + int.from_bytes(data[start:start + 3], "little") for start in (24, 27))
        if kind == b"VP8L" and len(data) >= 25 and data[20] == 0x2f:
            packed = int.from_bytes(data[21:25], "little")
            return 1 + (packed & 0x3fff), 1 + ((packed >> 14) & 0x3fff)
        if kind == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
            return tuple(size & 0x3fff for size in struct.unpack_from("<HH", data, 26))
        return None
    if not data.startswith(b"\xff\xd8"):
        return None
    i = 2
    while i + 9 < len(data) and data[i] == 255:
        marker = data[i + 1]
        i += 2
        if marker == 255:
            i -= 1
            continue
        length = struct.unpack_from(">H", data, i)[0]
        if marker in (192, 193, 194, 195, 197, 198, 199, 201, 202, 203, 205, 206, 207) and length >= 7:
            height, width = struct.unpack_from(">HH", data, i + 3)
            return width, height
        if length < 2:
            break
        i += length
    return None


def rgba8_mip_bytes(width, height):
    total = 0
    while width >= 1 and height >= 1:
        total += 4 * width * height
        if width == height == 1:
            break
        width, height = max(1, width // 2), max(1, height // 2)
    return total


def inspect_glb(path: Path) -> dict:
    with path.open("rb") as file:
        magic, version, size = struct.unpack("<4sII", file.read(12))
        if (magic, version, size) != (b"glTF", 2, path.stat().st_size):
            raise ValueError(f"Invalid GLB header: {path}")
        length, kind = struct.unpack("<I4s", file.read(8))
        if kind != b"JSON":
            raise ValueError(f"Missing GLB JSON chunk: {path}")
        doc = json.loads(file.read(length))
        length, kind = struct.unpack("<I4s", file.read(8))
        if kind != b"BIN\0":
            raise ValueError(f"Missing GLB binary chunk: {path}")
        binary_offset = file.tell()
        image_hashes = set()
        decoded_bytes = 0
        unknown_images = 0
        for image in doc.get("images", []):
            view = doc["bufferViews"][image["bufferView"]]
            offset, size = view.get("byteOffset", 0), view["byteLength"]
            if view["buffer"] != 0 or offset < 0 or size < 1 or offset + size > length:
                raise ValueError(f"Invalid embedded image in {path}")
            file.seek(binary_offset + offset)
            payload = file.read(size)
            image_hashes.add(hashlib.sha256(payload).hexdigest())
            dimensions = _dimensions(payload)
            decoded_bytes += rgba8_mip_bytes(*dimensions) if dimensions else 0
            unknown_images += dimensions is None
    counts = []
    materials = set()
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            if primitive.get("mode", 4) != 4:
                raise ValueError(f"Only triangle primitives are supported: {path}")
            accessor = primitive.get("indices", primitive["attributes"]["POSITION"])
            counts.append(doc["accessors"][accessor]["count"] // 3)
            if "material" in primitive:
                materials.add(primitive["material"])
    return {"bytes": path.stat().st_size, "triangles": sum(counts), "primitives": len(counts),
            "image_sha256": sorted(image_hashes), "materials": len(materials),
            "textures": len(doc.get("images", [])), "unknown_texture_sizes": unknown_images,
            "texture_rgba8_mip_bytes": decoded_bytes, "skins": len(doc.get("skins", [])),
            "animations": [item.get("name", "") for item in doc.get("animations", [])]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("master", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ratio", type=float, required=True, help="Target fraction of source triangles")
    args = parser.parse_args()
    master, output = args.master.resolve(), args.output.resolve()
    if master == output or output.exists() or output.suffix.lower() != ".glb":
        parser.error("Output must be a new GLB path distinct from the master")
    if not 0 < args.ratio <= 1:
        parser.error("--ratio must be in (0, 1]")
    original = inspect_glb(master)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".optimize-", dir=output.parent) as temp:
        candidate = Path(temp) / output.name
        subprocess.run([
            "gltfpack", "-i", str(master), "-o", str(candidate),
            "-si", str(args.ratio), "-noq", "-kn", "-km", "-ke",
        ], check=True)
        optimized = inspect_glb(candidate)
        if optimized["image_sha256"] != original["image_sha256"]:
            raise RuntimeError("Optimization changed or dropped embedded textures")
        candidate.replace(output)
    print(json.dumps({"target_ratio": args.ratio, "master": original, "derivative": optimized}, indent=2))


if __name__ == "__main__":
    main()
