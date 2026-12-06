"""scripts/release-images.sh and the workflow Docker: one pinned BuildKit, no attestations in the
index, and a release tag whose digests the build must match before anything is pushed."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "release-images.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "docker.yml"
BFF = "sha256:" + "a" * 64
WEB = "sha256:" + "b" * 64
TAG = "v9.9.9"

shell = pytest.mark.skipif(
    sys.platform == "win32" or not (shutil.which("bash") and shutil.which("git")),
    reason="runs the script with bash and git",
)


def _value(text: str, name: str) -> str:
    found = re.search(rf'^{name}="([^"]+)"$', text, re.MULTILINE)
    assert found, name
    return found.group(1)


def test_the_script_pins_buildkit_and_takes_the_trivy_of_the_scan() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    buildkit = _value(script, "BUILDKIT_IMAGE")
    assert re.fullmatch(r"moby/buildkit:v[0-9.]+@sha256:[0-9a-f]{64}", buildkit)
    assert buildkit.startswith(f"moby/buildkit:{_value(script, 'BUILDKIT_VERSION')}@")
    scan = (ROOT / "scripts" / "image-scan.sh").read_text(encoding="utf-8")
    assert _value(script, "TRIVY_IMAGE") == _value(scan, "TRIVY_IMAGE")
    assert "--provenance=false --sbom=false" in script
    assert script.count("rewrite-timestamp=true") == 3


def test_the_workflow_builds_through_the_script_only() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    steps = yaml.safe_load(text)["jobs"]["release"]["steps"]
    actions = {step["uses"].split("@", 1)[0] for step in steps if "uses" in step}
    assert actions.isdisjoint(
        {"docker/build-push-action", "docker/metadata-action", "docker/setup-buildx-action"}
    )
    assert "provenance" not in text
    runs = "\n".join(step.get("run", "") for step in steps)
    order = [
        "scripts/release-images.sh build",
        "scripts/image-scan.sh",
        'scripts/release-images.sh compare "${TAG}"',
        "scripts/release-images.sh push",
        "scripts/release-images.sh sbom",
    ]
    positions = [runs.index(part) for part in order]
    assert positions == sorted(positions), "scan and compare come before the push"


def _repo(tmp_path: Path, message: str | None) -> Path:
    """A repository with the script, the tag TAG (annotated with `message`, lightweight for
    None) and a build whose release-digests.txt names BFF and WEB."""
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts" / "release-images.sh")
    git = ["git", "-C", str(tmp_path), "-c", "user.name=Test", "-c", "user.email=t@example.org"]
    # A throwaway repository: a signing setup of the machine does not apply to it.
    git += ["-c", "commit.gpgSign=false", "-c", "tag.gpgSign=false"]
    subprocess.run([*git, "init", "--quiet"], check=True)  # noqa: S603
    subprocess.run([*git, "add", "--all"], check=True)  # noqa: S603
    subprocess.run([*git, "commit", "--quiet", "--message", "release"], check=True)  # noqa: S603
    if message is None:
        subprocess.run([*git, "tag", TAG], check=True)  # noqa: S603
    else:
        subprocess.run([*git, "tag", "--annotate", TAG, "--message", message], check=True)  # noqa: S603
    release = tmp_path / "dist" / "release"
    release.mkdir(parents=True)
    (release / "release-digests.txt").write_text(
        f"Image-Digest-bff: {BFF}\nImage-Digest-web: {WEB}\n", encoding="utf-8"
    )
    return tmp_path


def _compare(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["bash", str(repo / "scripts" / "release-images.sh"), "compare", TAG],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )


@shell
def test_the_build_matches_the_tag(tmp_path: Path) -> None:
    message = f"papaia-work 9.9.9\n\nImage-Digest-bff: {BFF}\nImage-Digest-web: {WEB}"
    result = _compare(_repo(tmp_path, message))
    assert result.returncode == 0, result.stderr
    assert f"work-bff: {BFF}, as tag {TAG} records" in result.stdout
    assert f"work-web: {WEB}, as tag {TAG} records" in result.stdout


@shell
def test_a_different_digest_stops_the_release(tmp_path: Path) -> None:
    other = "sha256:" + "c" * 64
    message = f"papaia-work 9.9.9\n\nImage-Digest-bff: {BFF}\nImage-Digest-web: {other}"
    result = _compare(_repo(tmp_path, message))
    assert result.returncode == 1
    assert f"work-web: built {WEB}, tag {TAG} records {other}" in result.stderr


@pytest.mark.parametrize(
    "lines",
    [
        f"Image-Digest-bff: {BFF}",
        f"Image-Digest-bff: {BFF}\nImage-Digest-web: {WEB}\nImage-Digest-web: {WEB}",
        f"Image-Digest-bff: {BFF}\nImage-Digest-web: {WEB.upper()}",
        f"Image-Digest-bff: {BFF}\nImage-Digest-web: {WEB} extra",
        f"Image-Digest-bff: {BFF}\nImage-Digest-web: sha256:{'b' * 63}",
    ],
    ids=["missing", "twice", "upper case", "trailing text", "short"],
)
@shell
def test_the_tag_needs_one_valid_line_per_image(tmp_path: Path, lines: str) -> None:
    result = _compare(_repo(tmp_path, f"papaia-work 9.9.9\n\n{lines}"))
    assert result.returncode == 1
    assert "needs exactly one line 'Image-Digest-web: sha256:<hex>'" in result.stderr


@shell
def test_a_lightweight_tag_records_nothing(tmp_path: Path) -> None:
    result = _compare(_repo(tmp_path, None))
    assert result.returncode == 1
    assert f"{TAG} is not an annotated tag" in result.stderr
