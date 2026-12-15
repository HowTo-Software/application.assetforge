"""Documentation guards: generated references are current and both languages stay in step."""

import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _pythonpath() -> str:
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]
    paths = [str(ROOT / p) for p in cfg["pythonpath"]] + [str(ROOT / "tests")]
    return __import__("os").pathsep.join(paths)


def test_generated_references_are_current():
    env = {**__import__("os").environ, "PYTHONPATH": _pythonpath()}
    run = subprocess.run([sys.executable, str(ROOT / "scripts/docs/generate_reference.py"), "--check"], env=env, capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr


def test_both_languages_have_same_number_of_documents():
    en = sorted(p.name[:2] for p in (ROOT / "docs/en").glob("[0-9]*.md"))
    pt = sorted(p.name[:2] for p in (ROOT / "docs/pt-BR").glob("[0-9]*.md"))
    assert en == pt and len(en) == 14


def test_relative_links_resolve():
    broken = []
    for md in [*(ROOT / "docs/en").glob("*.md"), *(ROOT / "docs/pt-BR").glob("*.md"), ROOT / "README.md", ROOT / "README.pt-BR.md"]:
        for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", md.read_text(encoding="utf-8")):
            if target.startswith(("http", "mailto:")):
                continue
            if not (md.parent / target).exists():
                broken.append(f"{md.relative_to(ROOT)} -> {target}")
    assert not broken, broken
