"""The image scan in CI: the workflow Image scan builds both images for both platforms and scans
them on pull requests that change them and every night, and its self-test shows that the scan
still fails for a seeded finding and without the vulnerability database."""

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
WORKFLOW = ROOT / ".github" / "workflows" / "image-scan.yml"
PLAN = ROOT / ".github" / "scripts" / "image-scan-plan.sh"
SELFTEST = ROOT / "scripts" / "image-scan-selftest.sh"
DOCKERFILES = sorted((ROOT / "docker").glob("*.Dockerfile"))
SCANNING = "steps.plan.outputs.scan == 'true'"

shell = pytest.mark.skipif(
    sys.platform == "win32" or not (shutil.which("bash") and shutil.which("git")),
    reason="runs the script with bash and git",
)


def _workflow() -> dict[Any, Any]:
    workflow: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return workflow


def _job() -> dict[str, Any]:
    jobs = _workflow()["jobs"]
    assert set(jobs) == {"scan"}
    job: dict[str, Any] = jobs["scan"]
    return job


def _step(name: str) -> dict[str, Any]:
    (step,) = [step for step in _job()["steps"] if step.get("name") == name]
    return step


def test_every_pull_request_and_every_night_report_the_check() -> None:
    # YAML 1.1 reads the key `on` as true.
    triggers = _workflow()[True]
    assert set(triggers) == {"pull_request", "schedule", "workflow_dispatch"}
    assert triggers["pull_request"] is None, "a filtered trigger leaves a required check pending"
    assert [set(entry) for entry in triggers["schedule"]] == [{"cron"}]
    job = _job()
    # A job that is skipped, or waits for one that failed, would count as passed.
    assert "if" not in job
    assert "needs" not in job
    assert "'Image scan'" in job["name"]
    assert """'["change"]'""" in job["strategy"]["matrix"]["target"]
    assert """'["default", "release"]'""" in job["strategy"]["matrix"]["target"]


def test_the_workflow_only_reads_and_pins_its_actions() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert _workflow()["permissions"] == {"contents": "read"}
    assert "permissions" not in _job()
    assert "secrets." not in text, "a pull request from a fork has none"
    assert "continue-on-error" not in text
    uses = [step["uses"] for step in _job()["steps"] if "uses" in step]
    assert uses
    for action in uses:
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action), action


def test_the_steps_scan_what_a_release_builds() -> None:
    names = [step["name"] for step in _job()["steps"]]
    assert names == [
        "Checkout",
        "Plan the scan",
        "Checkout the branch to scan",
        "Check the runner's sign-in to Docker Hub",
        "Set up QEMU",
        "Self-test of the scan",
        "Build",
        "Scan",
    ]
    assert all(step.get("if") == SCANNING for step in _job()["steps"][3:])
    assert _step("Checkout the branch to scan")["with"]["ref"] == "${{ steps.plan.outputs.ref }}"
    assert _step("Self-test of the scan")["run"] == "scripts/image-scan-selftest.sh"
    assert _step("Build")["run"] == "scripts/release-images.sh build"
    scan = _step("Scan")["run"]
    assert "for image in bff web" in scan
    assert "for arch in amd64 arm64" in scan
    assert 'scripts/image-scan.sh "${images[@]}"' in scan


def _inputs() -> re.Pattern[str]:
    found = re.search(r"^IMAGE_INPUTS='([^']+)'$", PLAN.read_text(encoding="utf-8"), re.MULTILINE)
    assert found
    return re.compile(found.group(1))


def _copied() -> set[str]:
    """A file below each source that the Dockerfiles copy from the build context."""
    files = set()
    for dockerfile in DOCKERFILES:
        for line in dockerfile.read_text(encoding="utf-8").splitlines():
            words = line.split()
            if words[:1] != ["COPY"] or any(word.startswith("--from=") for word in words):
                continue
            sources = [word for word in words[1:] if not word.startswith("--")][:-1]
            for source in sources:
                files.add(f"{source.rstrip('/')}/file" if (ROOT / source).is_dir() else source)
    return files


def test_every_file_of_an_image_starts_the_scan() -> None:
    copied = _copied()
    assert {"package-lock.json", "kit.lock", "docker/reproducible_venv.py"} <= copied
    inputs = _inputs()
    assert [path for path in copied if not inputs.search(path)] == []


def _git(repo: Path, *args: str) -> None:
    command = ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=t@example.org"]
    # A throwaway repository: a signing setup of the machine does not apply to it.
    command += ["-c", "commit.gpgSign=false"]
    subprocess.run([*command, *args], check=True, capture_output=True)  # noqa: S603


def _write(repo: Path, path: str) -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(f"{path}\n", encoding="utf-8")


def _commit(repo: Path, message: str) -> None:
    _git(repo, "add", "--all")
    _git(repo, "commit", "--quiet", "--message", message)


def _base(tmp_path: Path) -> Path:
    repo = tmp_path / "base"
    repo.mkdir()
    _git(repo, "init", "--quiet", "--initial-branch=main")
    _write(repo, "src/work-bff/old.py")
    _write(repo, "README.md")
    _commit(repo, "base")
    return repo


def _merge(repo: Path) -> None:
    """Commits the working tree on a branch and merges it, as GitHub does for a pull request."""
    _git(repo, "switch", "--quiet", "--create", "change")
    _commit(repo, "change")
    _git(repo, "switch", "--quiet", "main")
    _git(repo, "merge", "--quiet", "--no-ff", "--message", "merge", "change")


def _plan(repo: Path, target: str, **variables: str) -> subprocess.CompletedProcess[str]:
    env = {key: value for key, value in os.environ.items() if key != "GITHUB_OUTPUT"}
    return subprocess.run(  # noqa: S603
        ["bash", str(PLAN)],  # noqa: S607
        cwd=repo,
        env={**env, **variables, "TARGET": target},
        capture_output=True,
        text=True,
        check=False,
    )


@shell
@pytest.mark.parametrize(
    ("path", "scan"),
    [
        ("docker/work-bff.Dockerfile", "true"),
        ("docker/nginx/healthcheck.sh", "true"),
        ("src/work-bff/uv.lock", "true"),
        ("src/work-web/src/main.tsx", "true"),
        ("vendor/papaia-kit/file", "true"),
        ("package-lock.json", "true"),
        (".dockerignore", "true"),
        ("security/trivy-secret.yaml", "true"),
        ("scripts/image-scan.sh", "true"),
        ("scripts/image-scan-selftest.sh", "true"),
        ("scripts/release-images.sh", "true"),
        (".github/scripts/image-scan-plan.sh", "true"),
        (".github/workflows/image-scan.yml", "true"),
        ("docs/release.md", "false"),
        ("tests/work-bff/test_images.py", "false"),
        ("scripts/browser-check.sh", "false"),
        (".github/workflows/ci.yml", "false"),
        ("docs/src/notes.md", "false"),
        # git quotes these names in its output.
        ('src/work-bff/a"b.py', "true"),
        ("src/work-web/a\\b.tsx", "true"),
        ("vendor/a\tb.txt", "true"),
        ('docs/a"b.md', "false"),
    ],
)
def test_a_pull_request_is_scanned_when_it_changes_an_image(
    tmp_path: Path, path: str, scan: str
) -> None:
    repo = _base(tmp_path)
    _write(repo, path)
    _merge(repo)
    result = _plan(repo, "change")
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"scan={scan}\nref=\n"


@shell
def test_a_file_moved_out_of_an_image_counts(tmp_path: Path) -> None:
    repo = _base(tmp_path)
    (repo / "docs").mkdir()
    (repo / "src" / "work-bff" / "old.py").rename(repo / "docs" / "old.py")
    _merge(repo)
    assert _plan(repo, "change").stdout == "scan=true\nref=\n"


@shell
def test_a_failing_grep_is_not_nothing_to_scan(tmp_path: Path) -> None:
    repo = _base(tmp_path)
    _write(repo, "src/work-bff/new.py")
    _merge(repo)
    (tmp_path / "grep").write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
    (tmp_path / "grep").chmod(0o755)
    result = _plan(repo, "change", PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    assert result.returncode == 1
    assert "grep failed" in result.stderr
    assert "scan=" not in result.stdout


@shell
def test_without_the_merge_commit_the_plan_fails(tmp_path: Path) -> None:
    # The last commit of a branch alone would hide the changes before it.
    result = _plan(_base(tmp_path), "change")
    assert result.returncode == 1
    assert "not the merge commit" in result.stderr
    assert "scan=" not in result.stdout


@shell
def test_the_night_scans_the_default_and_the_newest_release_branch(tmp_path: Path) -> None:
    origin = _base(tmp_path)
    for branch in ("releases/0.9.0", "releases/0.10.0", "releases/0.11.0-rc", "releases/next"):
        _git(origin, "branch", branch)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "--quiet", str(origin), str(clone)], check=True)  # noqa: S603, S607
    assert _plan(clone, "default").stdout == "scan=true\nref=main\n"
    assert _plan(clone, "release").stdout == "scan=true\nref=releases/0.10.0\n"


@shell
def test_the_night_fails_without_a_release_branch(tmp_path: Path) -> None:
    origin = _base(tmp_path)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "--quiet", str(origin), str(clone)], check=True)  # noqa: S603, S607
    result = _plan(clone, "release")
    assert result.returncode == 1
    assert "no releases/<x.y.z> branch" in result.stderr


# A docker for the self-test. $SCAN says how its scanner behaves: "right" finds the seeded
# image and fails without a network; the others are scans that must not pass the self-test.
DOCKER = """#!/bin/sh
echo "$*" >> "$CALLS"
[ "$1" = import ] && { cat > /dev/null; exit 0; }
[ "$1" = run ] || exit 0
for image; do :; done
case "$*" in
  *"--network none"*)
    [ "$SCAN" = ignores-db ] && exit 0
    [ "$SCAN" = other-error ] && { echo "no such image"; exit 1; }
    echo "DB error: failed to download vulnerability DB"; exit 1 ;;
esac
case "$image" in
  *:finding)
    [ "$SCAN" = ignores-finding ] && exit 0
    [ "$SCAN" = no-pull ] && { echo "pull access denied"; exit 1; }
    echo "CVE-2019-11324 HIGH"; exit 1 ;;
esac
[ "$SCAN" = always-fails ] && exit 1
exit 0
"""


@shell
@pytest.mark.parametrize(
    ("scan", "message"),
    [
        ("right", "image-scan-selftest: passed"),
        ("always-fails", "fails an image without findings"),
        ("ignores-finding", "passes an image with CVE-2019-11324"),
        ("no-pull", "fails without naming CVE-2019-11324"),
        ("ignores-db", "passes without the vulnerability database"),
        ("other-error", "fails, but not on the database"),
    ],
)
def test_the_self_test_passes_only_a_scan_that_fails_where_it_has_to(
    tmp_path: Path, scan: str, message: str
) -> None:
    (tmp_path / "docker").write_text(DOCKER, encoding="utf-8")
    (tmp_path / "docker").chmod(0o755)
    calls = tmp_path / "calls"
    path = f"{tmp_path}{os.pathsep}{os.environ['PATH']}"
    result = subprocess.run(  # noqa: S603
        ["bash", str(SELFTEST)],  # noqa: S607
        env={**os.environ, "PATH": path, "SCAN": scan, "CALLS": str(calls)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode == 0) is (scan == "right"), result.stdout + result.stderr
    assert message in result.stdout + result.stderr
    assert calls.read_text(encoding="utf-8").splitlines()[-1].startswith("image rm --force ")
