"""Safe reading of uploaded archives (.zip, .tar, .tar.gz/.tgz, .tar.bz2, .tar.xz) and grouping of their images into assets.

Nothing is extracted to disk: members are streamed and validated in memory one at a time. Defences: path traversal / absolute paths / drive letters,
symlinks and special files, encrypted members, member count, declared and actually read sizes (a header can lie), nested archives are not opened.

Grouping rules (documented for the people preparing the shipments, see docs/SHIPMENTS.md):
  * a file name that ends in a view token (``van__front.jpg``, ``van_back.png``, ``front.png`` inside ``van/``) belongs to the asset named by the rest;
  * tokens: front|frente|frontal, right|direita, back|rear|tras|traseira|costas, three_quarter|threequarter|3q. ``left``/``esquerda`` are
    recognised but ignored (the engines have no left view);
  * a folder where at least one image has a token is ONE multi-view asset (a single untokenized image there is taken as the front);
  * a folder where NO image has a token gives one asset per image (the common "folder of 300 props" case);
  * root files without a token are one single-view asset each.
An optional ``manifest.csv`` at the archive root (columns ``asset,category,engine,name``) sets category/engine/display name per asset key.
"""

from __future__ import annotations

import csv
import io
import os
import re
import stat
import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Iterator

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
JUNK_NAMES = {"thumbs.db", ".ds_store", "desktop.ini"}
VIEWS = ("front", "right", "back", "three_quarter")
_VIEW_PATTERNS = [
    ("three_quarter", r"three_?quarter|3q"), ("front", r"front|frente|frontal"), ("right", r"right|direita"),
    ("back", r"back|rear|tras|traseira|costas"), ("left", r"left|esquerda"),
]
_TOKEN = re.compile(r"(?:^|_)(" + "|".join(f"(?P<{v}>{p})" for v, p in _VIEW_PATTERNS) + r")(?=_|$)")
MAX_NOTES = 30


class ArchiveError(ValueError):
    """The archive itself is unusable or breaks a safety limit (whole shipment refused)."""


@dataclass
class Limits:
    max_files: int
    max_uncompressed: int  # bytes, sum of declared member sizes
    max_member: int  # bytes per image


@dataclass
class Scan:
    """Result of the first, cheap pass over the archive."""

    kind: str
    images: list[str] = field(default_factory=list)  # safe member names (posix), in archive order
    manifest: dict[str, dict[str, str]] = field(default_factory=dict)
    members: int = 0
    ignored: int = 0
    rejected: list[tuple[str, str]] = field(default_factory=list)  # (name, reason)
    declared_bytes: int = 0


def detect_kind(path: Path) -> str:
    if path.is_dir():
        return "dir"  # a read-only folder (e.g. a NAS share mounted into the API), walked without following links
    with path.open("rb") as f:
        head = f.read(8)
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return "zip"
    if head[:2] == b"\x1f\x8b" or head[:3] == b"BZh" or head[:6] == b"\xfd7zXZ\x00":
        return "tar"
    if tarfile.is_tarfile(path):
        return "tar"
    if head[:6] == b"7z\xbc\xaf\x27\x1c":
        raise ArchiveError("formato .7z ainda não é suportado; envie .zip ou .tar.gz")
    if head[:4] == b"Rar!":
        raise ArchiveError("formato .rar não é suportado; envie .zip ou .tar.gz")
    raise ArchiveError("arquivo compactado não reconhecido; use .zip, .tar, .tar.gz, .tar.bz2 ou .tar.xz")


def safe_name(raw: str) -> str | None:
    """Normalised relative POSIX name, or None when it is unsafe. Callers record the rejection."""
    name = raw.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    if not name or name.startswith("/") or re.match(r"^[A-Za-z]:", name) or "\x00" in name:
        return None
    parts = name.split("/")
    if any(p in ("..",) for p in parts):
        return None
    return str(PurePosixPath(*[p for p in parts if p not in ("", ".")]))


def _is_junk(name: str) -> bool:
    parts = name.split("/")
    return parts[0] == "__MACOSX" or any(p.startswith(".") or p.lower() in JUNK_NAMES for p in parts)


def _classify(name: str, size: int, scan: Scan, limits: Limits) -> None:
    ext = PurePosixPath(name).suffix.lower()
    if name.lower() == "manifest.csv":
        scan.members += 1
        return
    if ext not in IMAGE_EXT:
        scan.members += 1
        scan.ignored += 1
        return
    if size > limits.max_member:
        scan.rejected.append((name, f"imagem maior que {limits.max_member // (1024 * 1024)} MB"))
        return
    scan.members += 1
    scan.images.append(name)


def _account(scan: Scan, size: int, limits: Limits) -> None:
    scan.declared_bytes += size
    if scan.members + len(scan.rejected) > limits.max_files:
        raise ArchiveError(f"arquivo compactado com mais de {limits.max_files} itens")
    if scan.declared_bytes > limits.max_uncompressed:
        raise ArchiveError(f"conteúdo descompactado maior que {limits.max_uncompressed // (1024 ** 3)} GB (proteção contra zip bomb)")


TEXTURE_DIRS = {"textures", "texture", "materials", "material", "maps", "tex", "pbr"}
_TEXTURE = re.compile(r"(?:^|[_\-. ])(normal|nrm|nor|norm|rough(?:ness)?|metal(?:lic|ness)?|ao|occlusion|albedo|base_?colou?r|diffuse|diff|"
                      r"height|disp(?:lacement)?|bump|opacity|alpha|emissi(?:ve|on)|spec(?:ular)?|gloss(?:iness)?|orm|arm|mask|n|r|m|d)(?:[_\-. ]|$)", re.I)
_PREFERRED = ("front", "preview", "thumbnail", "thumb", "render", "reference", "ref", "icon", "photo")


def is_texture(name: str) -> bool:
    """A texture map (normal, roughness, albedo...) or anything under a textures/materials folder: not a picture of the object."""
    parts = name.split("/")
    return any(p.lower() in TEXTURE_DIRS for p in parts[:-1]) or bool(_TEXTURE.search(PurePosixPath(name).stem))


def group_items(names: list[str]) -> list[Group]:
    """Folder imports: EVERY picture is its own asset (texture maps never reach here: the scan leaves them out). A picture alone in
    its top-level folder is named after that folder; otherwise ``Folder/picture`` (the full path when two would clash)."""
    per_top: dict[str, int] = {}
    for n in names:
        top = n.split("/", 1)[0] if "/" in n else ""
        per_top[top] = per_top.get(top, 0) + 1
    groups, used = [], set()
    for n in sorted(names):
        top = n.split("/", 1)[0] if "/" in n else ""
        stem = PurePosixPath(n).stem
        key = top if top and per_top[top] == 1 else (f"{top}/{stem}" if top else stem)
        if key in used:
            key = str(PurePosixPath(n).with_suffix(""))
        used.add(key)
        g = Group(key)
        g.views["front"] = n
        groups.append(g)
    return sorted(groups, key=lambda g: g.key)


def walk_dir(root: Path) -> Iterator[tuple[str, Path]]:
    """``(relative POSIX name, path)`` of every regular file under ``root``, sorted, never following a link out of it."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        base = Path(dirpath)
        for f in sorted(filenames):
            p = base / f
            if p.is_symlink() or not p.is_file():
                continue
            yield p.relative_to(root).as_posix(), p


def scan_archive(path: Path, limits: Limits) -> Scan:
    kind = detect_kind(path)
    scan = Scan(kind)
    if kind == "dir":  # a source folder the admin configured: no zip-bomb limits, and texture maps are not references
        for name, p in walk_dir(path):
            if _is_junk(name) or is_texture(name):
                scan.ignored += 1
                continue
            _classify(name, p.stat().st_size, scan, limits)
    elif kind == "zip":
        try:
            zf = zipfile.ZipFile(path)
        except zipfile.BadZipFile as exc:
            raise ArchiveError(f"zip corrompido: {exc}") from exc
        with zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = safe_name(info.filename)
                if name is None:
                    scan.rejected.append((info.filename, "caminho inseguro"))
                    continue
                if _is_junk(name):
                    scan.ignored += 1
                    continue
                if stat.S_ISLNK(info.external_attr >> 16):
                    scan.rejected.append((name, "link simbólico"))
                    continue
                if info.flag_bits & 0x1:
                    scan.rejected.append((name, "membro criptografado"))
                    continue
                _account(scan, info.file_size, limits)
                _classify(name, info.file_size, scan, limits)
    else:
        try:
            with tarfile.open(path, "r:*") as tf:
                for info in tf:
                    if info.isdir():
                        continue
                    name = safe_name(info.name)
                    if name is None:
                        scan.rejected.append((info.name, "caminho inseguro"))
                        continue
                    if _is_junk(name):
                        scan.ignored += 1
                        continue
                    if not info.isreg():
                        scan.rejected.append((name, "link ou arquivo especial"))
                        continue
                    _account(scan, info.size, limits)
                    _classify(name, info.size, scan, limits)
        except (tarfile.TarError, EOFError, OSError) as exc:
            raise ArchiveError(f"arquivo tar corrompido: {exc}") from exc
    scan.manifest = read_manifest(path, kind)
    if not scan.images and kind != "dir":  # a source folder may hold only meshes (they go to the Library)
        raise ArchiveError("nenhuma imagem (.png, .jpg, .jpeg, .webp) encontrada no arquivo")
    return scan


def read_manifest(path: Path, kind: str) -> dict[str, dict[str, str]]:
    raw = None
    try:
        if kind == "dir":
            m = path / "manifest.csv"
            if m.is_file() and m.stat().st_size < 5 * 1024 * 1024:
                raw = m.read_bytes()
        elif kind == "zip":
            with zipfile.ZipFile(path) as zf:
                for info in zf.infolist():
                    if (safe_name(info.filename) or "").lower() == "manifest.csv" and info.file_size < 5 * 1024 * 1024:
                        raw = zf.read(info)
                        break
        else:
            with tarfile.open(path, "r:*") as tf:
                for info in tf:
                    if info.isreg() and (safe_name(info.name) or "").lower() == "manifest.csv" and info.size < 5 * 1024 * 1024:
                        raw = tf.extractfile(info).read()  # type: ignore[union-attr]
                        break
    except (OSError, tarfile.TarError, zipfile.BadZipFile):
        return {}
    if raw is None:
        return {}
    rows: dict[str, dict[str, str]] = {}
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig", errors="replace"))):
        key = (row.get("asset") or "").strip()
        if key:
            rows[key] = {k: (row.get(k) or "").strip() for k in ("category", "engine", "name")}
    return rows


def iter_images(path: Path, kind: str, wanted: set[str], max_member: int) -> Iterator[tuple[str, bytes | None, str]]:
    """Yield ``(name, data, error)`` for every wanted image in archive order. ``data`` is None when the member could not be read safely."""
    if kind == "dir":
        for name, p in walk_dir(path):
            if name not in wanted:
                continue
            try:
                with p.open("rb") as f:
                    data = f.read(max_member + 1)
            except OSError as exc:
                yield name, None, f"leitura falhou: {type(exc).__name__}"
                continue
            yield (name, None, "imagem maior que o limite") if len(data) > max_member else (name, data, "")
    elif kind == "zip":
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                name = safe_name(info.filename)
                if name not in wanted:
                    continue
                try:
                    with zf.open(info) as f:
                        data = f.read(max_member + 1)  # a header can lie about the size: read at most one byte over the limit
                    if len(data) > max_member:
                        yield name, None, "imagem maior que o limite"
                    else:
                        yield name, data, ""
                except (zipfile.BadZipFile, RuntimeError, OSError, EOFError) as exc:
                    yield name, None, f"leitura falhou: {type(exc).__name__}"
    else:
        with tarfile.open(path, "r:*") as tf:
            for info in tf:
                name = safe_name(info.name)
                if name not in wanted or not info.isreg():
                    continue
                try:
                    f = tf.extractfile(info)
                    data = f.read(max_member + 1) if f else None
                except (tarfile.TarError, OSError, EOFError) as exc:
                    yield name, None, f"leitura falhou: {type(exc).__name__}"
                    continue
                if data is None or len(data) > max_member:
                    yield name, None, "imagem maior que o limite"
                else:
                    yield name, data, ""


# ----------------------------------------------------------------------------- grouping
def view_of(stem: str) -> tuple[str | None, str]:
    """(view, stem without the view token). ``view`` may be ``left`` (recognised, unsupported) or None."""
    s = re.sub(r"[\s\-.]+", "_", stem.lower())
    m = _TOKEN.search(s)
    if not m:
        return None, stem
    view = next(v for v, _ in _VIEW_PATTERNS if m.group(v) is not None)
    rest = (s[:m.start()] + "_" + s[m.end():]).strip("_")
    rest = re.sub(r"_+", "_", rest)
    return view, rest


@dataclass
class Group:
    key: str  # stable identifier (also the manifest ``asset`` column)
    views: dict[str, str] = field(default_factory=dict)  # view -> member name
    problems: list[tuple[str, str]] = field(default_factory=list)  # (member, reason)

    @property
    def members(self) -> list[str]:
        return [*self.views.values(), *[m for m, _ in self.problems]]


def group_images(names: list[str]) -> list[Group]:
    by_dir: dict[str, list[str]] = {}
    for n in sorted(names):
        by_dir.setdefault(str(PurePosixPath(n).parent) if "/" in n else "", []).append(n)
    groups: list[Group] = []
    for directory, files in by_dir.items():
        parsed = [(f, *view_of(PurePosixPath(f).stem)) for f in files]
        if directory == "":
            single: dict[str, Group] = {}
            for f, view, base in parsed:
                if view is None:
                    g = Group(PurePosixPath(f).stem)
                    g.views["front"] = f
                    groups.append(g)
                    continue
                g = single.setdefault(base or PurePosixPath(f).stem, Group(base or PurePosixPath(f).stem))
                _place(g, view, f)
            groups.extend(single.values())
            continue
        if not any(view for _, view, _ in parsed):  # no tokens anywhere: one asset per image
            for f, _, _ in parsed:
                g = Group(f"{directory}/{PurePosixPath(f).stem}")
                g.views["front"] = f
                groups.append(g)
            continue
        g = Group(directory)
        untokenized = [f for f, view, _ in parsed if view is None]
        for f, view, _ in parsed:
            if view is not None:
                _place(g, view, f)
        for f in untokenized:
            if "front" not in g.views and len(untokenized) == 1:
                g.views["front"] = f
            else:
                g.problems.append((f, "vista não identificada pelo nome (use front, right, back ou three_quarter)"))
        groups.append(g)
    for g in groups:
        if "front" not in g.views and g.views:
            g.problems.append((next(iter(g.views.values())), "falta a vista frontal"))
    return sorted(groups, key=lambda g: g.key)


def _place(g: Group, view: str, member: str) -> None:
    if view == "left":
        g.problems.append((member, "vista esquerda não é usada pelos motores"))
    elif view in g.views:
        g.problems.append((member, f"vista {view} repetida"))
    else:
        g.views[view] = member
