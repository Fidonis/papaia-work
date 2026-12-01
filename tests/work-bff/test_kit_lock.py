"""The vendored kit: kit.lock, the folder, SHA256SUMS, uv.lock and pyproject.toml agree."""

from __future__ import annotations

import hashlib
import io
import json
import re
import tarfile
import tomllib
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BFF = ROOT / "src" / "work-bff"


def _lock() -> dict:
    return tomllib.loads((ROOT / "kit.lock").read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_vendored_files_match_kit_lock_and_sha256sums() -> None:
    lock = _lock()
    version = lock["version"]
    folder = ROOT / "vendor" / "papaia-kit" / version
    assert [p.name for p in (ROOT / "vendor" / "papaia-kit").iterdir()] == [version]

    sums = {}
    for line in (folder / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        sums[name.lstrip("*")] = digest

    listed = sorted(entry["path"] for entry in lock["files"])
    present = sorted(
        p.relative_to(ROOT).as_posix() for p in folder.iterdir() if p.name != "SHA256SUMS"
    )
    assert listed == present
    for entry in lock["files"]:
        path = ROOT / entry["path"]
        assert entry["sha256"] == _sha256(path) == sums[path.name]


def test_uv_lock_and_pyproject_bind_the_vendored_wheel() -> None:
    lock = _lock()
    version = lock["version"]
    (wheel,) = [e for e in lock["files"] if e["path"].endswith(".whl")]
    source = f"../../{wheel['path']}"

    pyproject = tomllib.loads((BFF / "pyproject.toml").read_text(encoding="utf-8"))
    assert f"papaia-kit=={version}" in pyproject["project"]["dependencies"]
    assert pyproject["tool"]["uv"]["sources"]["papaia-kit"] == {"path": source}

    uv_lock = tomllib.loads((BFF / "uv.lock").read_text(encoding="utf-8"))
    (kit,) = [p for p in uv_lock["package"] if p["name"] == "papaia-kit"]
    assert kit["version"] == version
    assert kit["source"] == {"path": source}
    assert [w["hash"] for w in kit["wheels"]] == [f"sha256:{wheel['sha256']}"]

    assert metadata.version("papaia-kit") == version


def test_npm_package_has_the_same_version() -> None:
    lock = _lock()
    version = lock["version"]
    (tgz,) = [e for e in lock["files"] if e["path"].endswith(".tgz")]
    with tarfile.open(fileobj=io.BytesIO((ROOT / tgz["path"]).read_bytes())) as archive:
        package = json.load(archive.extractfile("package/package.json"))  # type: ignore[arg-type]
        index = archive.extractfile("package/src/index.ts").read().decode()  # type: ignore[union-attr]
    assert package["name"] == "@papaia/kit"
    assert package["version"] == version
    assert re.search(rf'export const KIT_VERSION = "{re.escape(version)}";', index)


def test_the_back_end_image_copies_the_vendored_kit() -> None:
    dockerfile = (ROOT / "docker" / "work-bff.Dockerfile").read_text(encoding="utf-8")
    assert "COPY vendor/papaia-kit/ /build/vendor/papaia-kit/" in dockerfile
    assert f'de.fidonis.platform-kit="{_lock()["version"]}"' in dockerfile
