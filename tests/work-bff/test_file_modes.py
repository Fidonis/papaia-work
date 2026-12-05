"""File modes in the repository: only scripts that start with a shebang are executable."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _tracked_modes() -> list[tuple[str, str]]:
    git = shutil.which("git")
    if git is None or not (ROOT / ".git").exists():
        pytest.skip("needs a git checkout")
    listing = subprocess.run(  # noqa: S603 - fixed arguments, git from PATH
        [git, "ls-files", "--stage", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    modes = []
    for record in listing.split("\0"):
        if not record:
            continue
        meta, path = record.split("\t", 1)
        modes.append((meta.split(" ", 1)[0], path))
    return modes


def test_only_scripts_with_a_shebang_are_executable() -> None:
    wrong = [
        path
        for mode, path in _tracked_modes()
        if mode == "100755" and not (ROOT / path).read_bytes().startswith(b"#!")
    ]
    assert wrong == [], f"executable without a shebang: {wrong}"
