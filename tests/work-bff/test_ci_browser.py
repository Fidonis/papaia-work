"""The kit's browser checks in CI: the job `browser` of ci.yml, scripts/browser-tools.sh and
scripts/browser-check.sh run pk-conform and pk-audit with exactly the tools the kit pins."""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import tarfile
import tomllib
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
SCRIPTS = sorted((ROOT / "scripts").glob("*.sh"))
BROWSER = ROOT / "scripts" / "browser"
IMAGE = re.compile(r"mcr\.microsoft\.com/playwright[^\s\"']*")
PINNED = re.compile(r"mcr\.microsoft\.com/playwright:v(\d+\.\d+\.\d+)-noble@sha256:[0-9a-f]{64}")


def _tools() -> dict[str, str]:
    """`tools` of contract/specimen.yaml in the installed wheel."""
    spec = files("papaia_kit") / "_data" / "contract" / "specimen.yaml"
    tools: dict[str, str] = yaml.safe_load(spec.read_text(encoding="utf-8"))["tools"]
    return tools


def _job() -> dict[str, Any]:
    job: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["browser"]
    return job


def test_the_playwright_image_is_pinned_by_digest_and_the_same_everywhere() -> None:
    image = _job()["container"]["image"]
    found = PINNED.fullmatch(image)
    assert found is not None
    assert found.group(1) == _tools()["playwright"]
    seen = {
        path.name: set(IMAGE.findall(path.read_text(encoding="utf-8")))
        for path in [WORKFLOW, *SCRIPTS]
    }
    assert seen[WORKFLOW.name] == {image}
    assert seen["browser-check.sh"] == {image}
    assert {name: refs for name, refs in seen.items() if refs - {image}} == {}


def test_the_browser_tools_are_the_versions_the_kit_pins() -> None:
    tools = _tools()
    wanted = {"playwright-core": tools["playwright"], "axe-core": tools["axe_core"]}
    package = json.loads((BROWSER / "package.json").read_text(encoding="utf-8"))
    assert package["devDependencies"] == wanted
    assert "dependencies" not in package
    lock = json.loads((BROWSER / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["lockfileVersion"] == 3
    assert lock["packages"][""]["devDependencies"] == wanted
    installed = {
        key.removeprefix("node_modules/"): entry["version"]
        for key, entry in lock["packages"].items()
        if key
    }
    assert installed == wanted
    # The kit's npm package names the same versions as its peers.
    kit = tomllib.loads((ROOT / "kit.lock").read_text(encoding="utf-8"))
    (tgz,) = [e for e in kit["files"] if e["path"].endswith(".tgz")]
    with tarfile.open(fileobj=io.BytesIO((ROOT / tgz["path"]).read_bytes())) as archive:
        member = archive.extractfile("package/package.json")
        assert member is not None
        assert json.load(member)["peerDependencies"] == wanted


def test_the_job_runs_both_scripts_without_secrets() -> None:
    job = _job()
    assert job["runs-on"] == "ubuntu-latest"
    text = yaml.safe_dump(job)
    assert "secrets." not in text
    assert "GITHUB_TOKEN" not in text
    assert "permissions" not in job  # the workflow's contents: read applies
    assert "env" not in job
    assert all("env" not in step for step in job["steps"])
    runs = [step.get("run") for step in job["steps"]]
    assert "scripts/browser-tools.sh" in runs
    assert "scripts/browser-check.sh 8411 browser-reports" in runs
    # The reference images come from kit.lock in CI, never from a local override.
    assert "PK_REFIMG" not in text
    assert "PK_CONTAINER" not in text
    setup = next(s for s in job["steps"] if s.get("uses", "").startswith("astral-sh/setup-uv@"))
    assert setup["with"] == {"version": "0.11.28", "python-version": "3.12"}
    upload = job["steps"][-1]
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == "browser-reports/"


def test_the_check_runs_the_module_work_with_images_and_the_known_list() -> None:
    script = (ROOT / "scripts" / "browser-check.sh").read_text(encoding="utf-8")
    assert "--module work --images compare" in script
    assert "--known ui/a11y-known.yaml" in script
    assert script.count("--themes light,dark") == 2
    assert "trap stop EXIT" in script


def test_the_known_list_has_only_entries_the_kit_accepts() -> None:
    entries = yaml.safe_load((ROOT / "ui" / "a11y-known.yaml").read_text(encoding="utf-8")) or []
    for entry in entries:
        assert set(entry) == {"rule", "page", "ticket", "reason"}
        assert re.fullmatch(r"Fidonis/papaia-work#[0-9]{1,7}", entry["ticket"])
        assert 10 <= len(entry["reason"]) <= 500


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
def test_the_scripts_pass_shellcheck() -> None:
    result = subprocess.run(  # noqa: S603
        ["shellcheck", "--severity=style", *(p.relative_to(ROOT).as_posix() for p in SCRIPTS)],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
