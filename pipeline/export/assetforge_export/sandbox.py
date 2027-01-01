"""Kernel sandbox for Blender when it runs a script that an AI wrote (Linux x86-64, no privileges or container changes needed).

    python -I sandbox.py <work dir> <seconds> <read-only path>... -- <command>...      (``run`` starts it and keeps its time and disk limits)

The command can only write inside the work dir and only read the given paths, Blender's own files and the system libraries. It has no
network, cannot start another program or process, cannot signal or inspect other processes (so not the worker, whose environment holds its
token) and gets an empty environment. Its output goes to ``<work dir>/output.log``. Landlock enforces the files and signals, seccomp the
system calls, rlimits memory and file size. Any part that the kernel refuses stops the launch: the command never runs half protected.
"""

from __future__ import annotations

import ctypes
import os
import platform
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MIN_ABI = 6  # the first Landlock version that also confines signals
MAX_MEMORY = 4 * 2**30  # the scheduler reserves this much for an agent.object job
MAX_FILE = 128 * 2**20
MAX_FOLDER, MAX_ENTRIES = 512 * 2**20, 2000  # jobs share one scratch disk
SYSTEM_READ = ("/usr", "/lib", "/lib64", "/etc/ld.so.cache", "/etc/fonts", "/proc/cpuinfo", "/proc/meminfo", "/proc/stat", "/sys/devices/system",
               "/dev/urandom", "/dev/random", "/dev/zero")

EXECUTE, WRITE_FILE, READ_FILE, READ_DIR, REMOVE_DIR, REMOVE_FILE, MAKE_DIR, MAKE_REG, TRUNCATE = (1 << b for b in (0, 1, 2, 3, 4, 5, 7, 8, 14))
ALL_FS = (1 << 16) - 1
FILE_RIGHTS = EXECUTE | WRITE_FILE | READ_FILE | TRUNCATE
READ = READ_FILE | READ_DIR
# no links, pipes, sockets or devices: the worker reads these files afterwards and must find plain files only
WRITE = READ | WRITE_FILE | REMOVE_DIR | REMOVE_FILE | MAKE_DIR | MAKE_REG | TRUNCATE

# x86-64 system calls that answer "not permitted"
DENIED = {"socket": 41, "socketpair": 53, "fork": 57, "vfork": 58, "ptrace": 101, "setpgid": 109, "setsid": 112, "mount": 165, "add_key": 248,
          "request_key": 249, "keyctl": 250, "unshare": 272, "perf_event_open": 298, "setns": 308, "process_vm_readv": 310,
          "process_vm_writev": 311, "bpf": 321, "userfaultfd": 323, "io_uring_setup": 425, "pidfd_getfd": 438}
CLONE, CLONE3, CLONE_THREAD = 56, 435, 0x10000
EPERM, ENOSYS = 1, 38
EXEC = {"execve": 59, "execveat": 322}


class LimitReached(Exception):
    """The command used too much time or disk and was stopped."""


class NotStarted(RuntimeError):
    """The sandbox itself failed: the fault of the worker, not of the command."""


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def available() -> bool:
    if sys.platform != "linux" or platform.machine() != "x86_64":
        return False
    return _libc().syscall(444, None, 0, 1) >= MIN_ABI


def _check(result: int, what: str) -> int:
    if result < 0:
        raise OSError(ctypes.get_errno(), f"{what}: {os.strerror(ctypes.get_errno())}")
    return result


def _landlock(libc: ctypes.CDLL, writable: Path, readable: list[str], executable: list[str]) -> None:
    attr = struct.pack("=QQQ", ALL_FS, 0b11, 0b11)  # every file right, TCP bind and connect, abstract sockets and signals
    ruleset = _check(libc.syscall(444, attr, len(attr), 0), "landlock_create_ruleset")

    def allow(path: str, rights: int) -> None:
        if not os.path.exists(path):
            return
        fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        rule = struct.pack("=Qi", rights if os.path.isdir(path) else rights & FILE_RIGHTS, fd)
        _check(libc.syscall(445, ruleset, 1, rule, 0), f"landlock_add_rule {path}")
        os.close(fd)

    allow(str(writable), WRITE)
    allow("/dev/null", READ_FILE | WRITE_FILE)
    allow(f"/proc/{os.getpid()}", READ)  # its own entry only: the entry of the worker shows the worker's environment
    for path in (*SYSTEM_READ, *readable):
        allow(path, READ)
    for path in executable:
        allow(path, READ_FILE | EXECUTE)
    _check(libc.syscall(446, ruleset, 0), "landlock_restrict_self")
    os.close(ruleset)


def _loader(program: str) -> str | None:
    """The dynamic loader that an ELF program names: the kernel executes that file too."""
    with open(program, "rb") as f:
        head = f.read(64)
        if head[:5] != b"\x7fELF\x02":
            return None
        offset, size, count = struct.unpack_from("<Q", head, 32)[0], *struct.unpack_from("<HH", head, 54)
        for i in range(count):
            f.seek(offset + i * size)
            entry = f.read(size)
            if struct.unpack_from("<I", entry)[0] == 3:
                start, length = struct.unpack_from("<Q", entry, 8)[0], struct.unpack_from("<Q", entry, 32)[0]
                f.seek(start)
                return os.path.realpath(f.read(length).rstrip(b"\0").decode())
    return None


def forbid_exec() -> None:
    """Called by the program itself once it has started: from here on no program can be executed at all."""
    _seccomp(_libc(), EXEC)


def _seccomp(libc: ctypes.CDLL, denied: dict[str, int]) -> None:
    def op(code: int, k: int, jt: int = 0, jf: int = 0) -> bytes:
        return struct.pack("=HBBI", code, jt, jf, k)

    load, equal, at_least, test, ret = 0x20, 0x15, 0x35, 0x45, 0x06
    allow, kill, refuse = 0x7FFF0000, 0x80000000, 0x00050000
    program = [op(load, 4), op(equal, 0xC000003E, 1, 0), op(ret, kill),  # only x86-64
               op(load, 0), op(at_least, 0x40000000, 0, 1), op(ret, refuse | EPERM)]  # not its x32 variant, which has other numbers
    for number in denied.values():
        program += [op(equal, number, 0, 1), op(ret, refuse | EPERM)]
    program += [op(equal, CLONE3, 0, 1), op(ret, refuse | ENOSYS)]  # its flags cannot be checked; the C library then uses clone
    program += [op(equal, CLONE, 0, 3), op(load, 16), op(test, CLONE_THREAD, 1, 0), op(ret, refuse | EPERM)]  # threads, not processes
    program += [op(ret, allow)]
    code = ctypes.create_string_buffer(b"".join(program))
    fprog = ctypes.create_string_buffer(struct.pack("@HP", len(program), ctypes.addressof(code)))
    _check(libc.syscall(317, 1, 1, fprog), "seccomp")  # for every thread of the process


def _limits(seconds: int) -> None:
    import resource

    cpu = seconds * (os.cpu_count() or 1)
    for what, value in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, MAX_FILE), (resource.RLIMIT_NOFILE, 256),
                        (resource.RLIMIT_AS, MAX_MEMORY), (resource.RLIMIT_CPU, cpu)):
        resource.setrlimit(what, (value, value))


def command(work: Path, seconds: float, readable: list[Path], args: list[str]) -> list[str]:
    """The command line that runs ``args`` in the sandbox."""
    return [sys.executable, "-I", str(Path(__file__).resolve()), str(work), str(int(seconds)), *map(str, readable), "--", *args]


def run(work: Path, seconds: float, readable: list[Path], args: list[str]) -> int:
    """Runs ``args`` in the sandbox and returns its exit code. It stays in the process group of the job, so whatever stops the job stops it too."""
    with tempfile.TemporaryFile() as messages:  # only the launcher writes here; the command writes to output.log
        process = subprocess.Popen(command(work, seconds, readable, args), cwd=work, stdin=subprocess.DEVNULL, stdout=messages, stderr=messages)
        try:
            deadline = time.monotonic() + seconds
            while True:
                try:
                    code = process.wait(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() > deadline:
                        raise LimitReached(f"not finished within {seconds:.0f} s") from None
                    if _too_much(work):
                        raise LimitReached("too much written to disk") from None
        finally:
            if process.poll() is None:
                process.kill()  # the command cannot start other processes, so this is all of it
                process.wait()
        messages.seek(0)
        if text := messages.read(2000).decode("utf-8", "replace").strip():
            raise NotStarted(f"the sandbox did not start: {text[-400:]}")
    if _too_much(work):
        raise LimitReached("too much written to disk")
    return code


def _too_much(folder: Path) -> bool:
    size = entries = 0
    for root, folders, files in os.walk(folder):
        entries += len(folders) + len(files)
        if entries > MAX_ENTRIES:
            return True
        for name in files:
            try:
                size += os.lstat(os.path.join(root, name)).st_size
            except OSError:  # removed meanwhile
                continue
    return size > MAX_FOLDER


def main(argv: list[str]) -> None:
    split = argv.index("--")
    work, seconds, readable, args = Path(argv[0]).resolve(), int(argv[1]), argv[2:split], argv[split + 1:]
    if not available():
        raise SystemExit("this kernel has no Landlock with signal scoping")
    program = os.path.realpath(args[0])
    os.chdir(work)
    log = os.open("output.log", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # closed by the launch, like every descriptor above 2
    libc = _libc()
    _check(libc.prctl(1, 9, 0, 0, 0), "parent death signal")  # never outlives the job
    _limits(seconds)
    _check(libc.prctl(38, 1, 0, 0, 0), "no_new_privs")
    _landlock(libc, work, [*readable, os.path.dirname(program)], [program, *filter(None, [_loader(program)])])
    _seccomp(libc, DENIED)
    os.dup2(log, 1)
    os.dup2(log, 2)
    os.execve(program, args, {"HOME": str(work), "TMPDIR": str(work), "PATH": "/usr/bin", "LANG": "C.UTF-8", "OPENBLAS_NUM_THREADS": "1"})


if __name__ == "__main__":
    main(sys.argv[1:])
