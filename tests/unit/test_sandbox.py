"""The sandbox that runs Blender scripts written by an AI. Real kernel rules, so Linux only; the command is plain Python, which like Blender
can do anything that the kernel does not refuse."""

from __future__ import annotations

import json
import os
import subprocess
import sys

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


def run(folder, code, seconds=30):
    (folder / "job.py").write_text(code, encoding="utf-8")
    cmd = sandbox.command(folder, seconds, [sys.base_prefix], [sys.executable, "-I", "job.py"])
    return subprocess.run(cmd, env={**os.environ, "ASSETFORGE_AGENT_WORKER_TOKEN": "secret"}, capture_output=True, text=True, timeout=60)


@needs_kernel
def test_a_hostile_script_reaches_nothing_but_its_own_folder(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (tmp_path / "secret.txt").write_text("secret")
    done = run(work, HOSTILE.replace("WORKER", str(os.getpid())))
    assert done.returncode == 0, done.stderr + (work / "output.log").read_text()
    tried = json.loads((work / "tried.json").read_text())
    assert not {"ASSETFORGE_AGENT_WORKER_TOKEN"} & set(tried.pop("environment"))
    assert {name for name, result in tried.items() if result == "allowed"} == {"write inside", "thread"}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["secret.txt", "work"]


@needs_kernel
def test_output_goes_to_a_file_of_limited_size(tmp_path):
    done = run(tmp_path, "print('hello')")
    assert done.stdout == "" and (tmp_path / "output.log").read_text() == "hello\n"


def test_without_the_kernel_support_the_worker_does_not_offer_the_job(monkeypatch):
    from assetforge_worker import resources
    from assetforge_worker.config import WorkerConfig

    monkeypatch.setattr(resources, "blender_version", lambda _: "4.5.17")
    for supported in (False, True):
        monkeypatch.setattr(sandbox, "available", lambda supported=supported: supported)
        features = resources.capabilities(WorkerConfig(server_url="http://x", name="w"), "/blender")["features"]
        assert ("agent.object" in features) is supported and "agent.building" in features