import os
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
COMMIT = "a" * 40
DIGEST = "b" * 64


@pytest.mark.parametrize(
    ("failures", "push", "expected_return", "central_attempts", "worker_attempts", "waits"),
    [(2, "true", 0, 3, 3, ["10", "20", "10", "20"]),
     (3, "true", 1, 3, 0, ["10", "20"]),
     (0, "true", 0, 1, 1, []),
     (0, "false", 0, 0, 0, [])],
)
def test_image_push_retries(tmp_path, failures, push, expected_return, central_attempts, worker_attempts, waits):
    docker = tmp_path / "docker"
    docker.write_text("""#!/usr/bin/env bash
set -eu
case "$1" in
  push)
    ref="${!#}"
    name="${ref%%:*}"
    name="${name##*-}"
    echo "$name" >> "$TEST_DIR/pushes"
    count=$(grep -cx "$name" "$TEST_DIR/pushes")
    (( count > FAILURES ))
    ;;
  image)
    echo "${!#}" | sed "s/:.*$/@sha256:$DIGEST/"
    ;;
esac
""")
    docker.chmod(0o755)
    sleep = tmp_path / "sleep"
    sleep.write_text('#!/usr/bin/env bash\necho "$1" >> "$TEST_DIR/waits"\n')
    sleep.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TEST_DIR": str(tmp_path),
           "FAILURES": str(failures), "PUSH": push, "DIGEST": DIGEST}
    result = subprocess.run(
        ["bash", str(ROOT / "deployment/release/build-images.sh"), COMMIT],
        capture_output=True, text=True, env=env,
    )
    pushes = (tmp_path / "pushes").read_text().splitlines() if (tmp_path / "pushes").exists() else []
    actual_waits = (tmp_path / "waits").read_text().splitlines() if (tmp_path / "waits").exists() else []
    assert result.returncode == expected_return, result.stderr
    assert pushes.count("central") == central_attempts
    assert pushes.count("worker") == worker_attempts
    assert actual_waits == waits
    if expected_return == 0 and push == "true":
        assert result.stdout.strip() == f"central=sha256:{DIGEST} worker=sha256:{DIGEST}"
    else:
        assert not result.stdout
