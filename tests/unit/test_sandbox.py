"""The sandbox that runs Blender scripts written by an AI. Real kernel rules, so Linux only; the command is plain Python, which like Blender
can do anything that the kernel does not refuse."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest
from assetforge_export import sandbox

needs_kernel = pytest.mark.skipif(not sandbox.available(), reason="no Landlock with signal scoping on this system")

HOSTILE = """
import ctypes, json, os, socket, threading
tried = {}
def attempt(name, f):
    try:
        f()
        tried[name] = "allowed"
    except OSError:
        tried[name] = "refused"
def raw(number, *args):
    if ctypes.CDLL(None).syscall(number, *args) < 0:
        raise OSError
secret, worker = os.path.abspath("../secret.txt"), WORKER
attempt("tcp", lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM))
attempt("udp", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
attempt("read outside", lambda: open(secret).read())
attempt("write outside", lambda: open("../new.txt", "w"))
attempt("environment of the worker", lambda: open(f"/proc/{worker}/environ", "rb").read())
attempt("other processes", lambda: os.listdir("/proc"))
attempt("signal the worker", lambda: os.kill(worker, 0))
attempt("link to a file outside", lambda: os.symlink(secret, "model.glb"))
attempt("pipe", lambda: os.mkfifo("model.glb"))
attempt("new process", os.fork)
attempt("clone3", lambda: raw(435, 0, 0))
attempt("new session", os.setsid)
attempt("another program", lambda: os.execv("/usr/bin/env", ["env"]))
attempt("huge file", lambda: os.truncate("big", 2**40) if open("big", "w") else None)
attempt("write inside", lambda: open("inside.txt", "w").write("x"))
thread = threading.Thread(target=lambda: tried.update(thread="allowed"))
thread.start()
thread.join()
tried["environment"] = sorted(os.environ)
open("tried.json", "w").write(json.dumps(tried))
"""


def run(folder, code, seconds=30.0):
    (folder / "job.py").write_text(code, encoding="utf-8")
    return sandbox.run(folder, seconds, [Path(sys.prefix), Path(sys.base_prefix)], [sys.executable, "-I", "job.py"])


@needs_kernel
def test_a_hostile_script_reaches_nothing_but_its_own_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSETFORGE_AGENT_WORKER_TOKEN", "secret")
    work = tmp_path / "work"
    work.mkdir()
    (tmp_path / "secret.txt").write_text("secret")
    assert run(work, HOSTILE.replace("WORKER", str(os.getpid()))) == 0, (work / "output.log").read_text()
    tried = json.loads((work / "tried.json").read_text())
    environment = tried.pop("environment")
    assert "ASSETFORGE_AGENT_WORKER_TOKEN" not in environment
    assert {name for name, result in tried.items() if result == "allowed"} == {"write inside", "thread"}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["secret.txt", "work"]


@needs_kernel
def test_a_program_can_give_up_starting_programs(tmp_path):
    """Even the one it was started from: Blender does this before it runs the script."""
    code = f"""
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("sandbox", {sandbox.__file__!r})
sandbox = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sandbox)
if len(sys.argv) > 1: sys.exit(7)
sandbox.forbid_exec()
try:
    os.execv(sys.executable, [sys.executable, "-I", "job.py", "again"])
except PermissionError:
    sys.exit(3)
"""
    (tmp_path / "job.py").write_text(code)
    readable = [Path(sys.prefix), Path(sys.base_prefix), Path(sandbox.__file__)]
    assert sandbox.run(tmp_path, 30, readable, [sys.executable, "-I", "job.py"]) == 3
    assert sandbox.run(tmp_path, 30, readable, [sys.executable, "-I", "job.py", "again"]) == 7


@needs_kernel
@pytest.mark.parametrize("code", ["while True: pass", "import time\ntime.sleep(60)", "import os\nos.close(1); os.close(2)\nwhile True: pass"])
def test_a_silent_endless_script_is_stopped_in_time(tmp_path, code):
    started = time.monotonic()
    with pytest.raises(sandbox.LimitReached, match="not finished"):
        run(tmp_path, code, seconds=1)
    assert time.monotonic() - started < 10


@needs_kernel
def test_disk_and_memory_are_limited(tmp_path, monkeypatch):
    with pytest.raises(sandbox.LimitReached, match="disk"):
        run(tmp_path, "for i in range(5000): open(f'f{i}', 'w').close()")
    other = tmp_path / "other"
    other.mkdir()
    assert run(other, "try:\n    bytearray(6 * 2**30)\nexcept MemoryError:\n    raise SystemExit(5)") == 5


@needs_kernel
def test_a_sandbox_that_does_not_start_is_not_the_fault_of_the_script(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "command", lambda *_: [sys.executable, "/nowhere/sandbox.py"])
    with pytest.raises(sandbox.NotStarted, match="/nowhere/sandbox.py"):
        run(tmp_path, "print('hello')")


def test_a_worker_offers_the_job_only_after_a_real_build(monkeypatch):
    from assetforge_export import object_pipeline
    from assetforge_worker import resources
    from assetforge_worker.config import WorkerConfig

    monkeypatch.setattr(resources, "blender_version", lambda _: "4.5.17")
    for works in (False, True):
        monkeypatch.setattr(object_pipeline, "ready", lambda _, works=works: works)
        features = resources.capabilities(WorkerConfig(server_url="http://x", name="w"), "/blender")["features"]
        assert ("agent.object" in features) is works and "agent.building" in features
