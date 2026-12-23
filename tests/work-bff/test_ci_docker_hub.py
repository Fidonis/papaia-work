"""Every job that pulls from Docker Hub first checks the runner's sign-in there: the hosted runners
come signed in to Docker Hub, and while Docker Hub refuses that account, every pull fails."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
SCRIPT = ".github/scripts/check-docker-hub-sign-in.sh"
# Steps that pull from Docker Hub: the PostgreSQL of the migration tests, the nginx of
# test_work_web_address.py, QEMU, and BuildKit, the base images and the scanner of the release
# script and the image scan.
PULLS = re.compile(
    r"docker run|pytest -q|release-images\.sh|image-scan(-selftest)?\.sh|docker/setup-qemu-action@"
)
TOKEN = "https://auth.docker.io/token"


def _jobs() -> list[tuple[str, str, dict[str, Any]]]:
    found = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        jobs = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
        found += [(path.name, name, job) for name, job in jobs.items()]
    return found


def test_the_sign_in_is_checked_before_the_first_pull() -> None:
    pulling = set()
    for workflow, name, job in _jobs():
        assert "services" not in job, "the runner pulls a service before the first step"
        steps = [f"{step.get('uses', '')}\n{step.get('run', '')}" for step in job["steps"]]
        pulls = [i for i, text in enumerate(steps) if PULLS.search(text)]
        if not pulls:
            continue
        pulling.add((workflow, name))
        checks = [i for i, text in enumerate(steps) if SCRIPT in text]
        assert checks and checks[0] < pulls[0], (workflow, name)
    assert pulling == {("ci.yml", "test"), ("docker.yml", "release"), ("image-scan.yml", "scan")}


@pytest.mark.skipif(
    sys.platform == "win32" or not shutil.which("bash"), reason="runs the script with bash"
)
@pytest.mark.parametrize(
    ("answer", "signs_out"),
    [
        ("", False),
        (f"unexpected status from GET request to {TOKEN}: 401 Unauthorized", True),
        (f"unexpected status from POST request to {TOKEN}: 429 Too Many Requests", True),
        (f"unexpected status from GET request to {TOKEN}: 503 Service Unavailable", False),
        ("dial tcp: lookup registry-1.docker.io: i/o timeout", False),
    ],
)
def test_only_a_refused_sign_in_is_removed(tmp_path: Path, answer: str, signs_out: bool) -> None:
    stand_ins = {
        "docker": 'echo "$1" >> "$CALLS"\n'
        '[ "$1" = buildx ] || exit 0\n[ -z "$ANSWER" ] || { echo "ERROR: $ANSWER"; exit 1; }\n',
        "timeout": 'shift\nexec "$@"\n',
        "sleep": ":\n",
    }
    for name, body in stand_ins.items():
        (tmp_path / name).write_text(f"#!/bin/sh\n{body}", encoding="utf-8")
        (tmp_path / name).chmod(0o755)
    calls = tmp_path / "calls"
    path = f"{tmp_path}{os.pathsep}{os.environ['PATH']}"
    subprocess.run(  # noqa: S603
        ["bash", str(ROOT / SCRIPT)],  # noqa: S607
        env={**os.environ, "PATH": path, "ANSWER": answer, "CALLS": str(calls)},
        check=True,
        capture_output=True,
    )
    assert ("logout" in calls.read_text(encoding="utf-8").splitlines()) is signs_out
