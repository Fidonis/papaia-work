"""The browser checks in CI: the job `browser` of ci.yml, scripts/browser-tools.sh and
scripts/browser-check.sh run pk-conform, pk-audit, the CSP check (scripts/browser/csp-check.mjs)
and the design review with exactly the tools the kit pins."""

from __future__ import annotations

import io
import json
import re
import shlex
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
CHECK = ROOT / "scripts" / "browser-check.sh"
BROWSER = ROOT / "scripts" / "browser"
CSP_CHECK = BROWSER / "csp-check.mjs"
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
    # The design review is a gate by default (browser-check.sh); the job switches nothing off.
    assert "PK_DESIGN_GATE" not in text
    setup = next(s for s in job["steps"] if s.get("uses", "").startswith("astral-sh/setup-uv@"))
    assert setup["with"] == {"version": "0.11.28", "python-version": "3.12"}
    upload = job["steps"][-1]
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == "browser-reports/"


def _command(script: str, start: str, status: str) -> list[str]:
    """The words of the command line from `start` to `|| <status>=$?`, continuations joined."""
    found = re.search(rf"^({re.escape(start)}.*?) \|\| {status}=\$\?$", script, re.M | re.S)
    assert found is not None, start
    return shlex.split(found.group(1).replace("\\\n", " "))


def test_the_check_runs_the_module_work_with_images_and_the_known_list() -> None:
    script = CHECK.read_text(encoding="utf-8")
    assert "--module work --images compare" in script
    # Once for the reference person, once more for the pages of the administration.
    assert script.count("--known ui/a11y-known.yaml") == 4
    assert script.count("--themes light,dark") == 7
    assert "trap stop EXIT" in script
    # Every report in REPORT_DIR, which CI uploads; none left over from an earlier run.
    cleared = script.split("\nrm -f ", 1)[1].split("\n\n", 1)[0]
    for report in (
        "pk-conform.json",
        "pk-audit.json",
        "csp.json",
        "pk-design.json",
        "pk-audit-admin.json",
        "csp-admin.json",
        "pk-design-admin.json",
    ):
        assert f'--report "$reports/{report}"' in script, report
        assert f'"$reports/{report}"' in cleared, report


def test_the_csp_check_follows_pk_audit_on_the_same_pages() -> None:
    script = CHECK.read_text(encoding="utf-8")
    audit = _command(script, "node .pk/package/bin/pk-audit.ts", "audit")
    csp = _command(script, "node scripts/browser/csp-check.mjs", "csp")
    assert script.index("node .pk/package/bin/pk-audit.ts") < script.index(
        "node scripts/browser/csp-check.mjs"
    )
    assert csp == [
        "node",
        "scripts/browser/csp-check.mjs",
        "--base-url",
        "$base",
        "${audit_pages[@]}",
        "--themes",
        "light,dark",
        "--storage-state",
        "$state",
        "--report",
        "$reports/csp.json",
    ]
    assert audit[audit.index("--base-url") : audit.index("--known")] == csp[2:5]
    assert "csp-check exit ${csp}" in script


def test_the_design_review_runs_on_the_audited_pages() -> None:
    script = CHECK.read_text(encoding="utf-8")
    design = _command(script, "node .pk/package/bin/pk-conform.ts --design", "design")
    # contract/design-review.md: --page, --known, --themes, --storage-state, --kit-dir, --report;
    # the widths are the kit's (1440 x 900, 390 x 844, reflow at 320 x 640).
    assert design == [
        "node",
        ".pk/package/bin/pk-conform.ts",
        "--design",
        "--base-url",
        "$base",
        "${audit_pages[@]}",
        "--known",
        "ui/a11y-known.yaml",
        "--kit-dir",
        ".pk/kit",
        "--themes",
        "light,dark",
        "--storage-state",
        "$state",
        "--report",
        "$reports/pk-design.json",
    ]
    assert script.index("node scripts/browser/csp-check.mjs") < script.index(
        "node .pk/package/bin/pk-conform.ts --design"
    )
    # On by default, refused unless 0 or 1, and passed on into the container.
    assert 'design_gate="${PK_DESIGN_GATE:-1}"' in script
    assert '--env "PK_DESIGN_GATE=${design_gate}"' in script


def _verdict(
    folder: Path,
    *,
    gate: int,
    design: int,
    report: bool = True,
    conform: int = 0,
    audit: int = 0,
    csp: int = 0,
    notice: int = 0,
) -> int:
    """The exit code of browser-check.sh's last lines for the steps' exit codes given."""
    script = CHECK.read_text(encoding="utf-8")
    tail = script[script.index("# Report only:") :]
    if report:
        (folder / "pk-design.json").write_text("{}\n", encoding="utf-8")
    values = {
        "conform": conform,
        "audit": audit,
        "csp": csp,
        "notice": notice,
        "design": design,
        "design_gate": gate,
        "reports": shlex.quote(str(folder)),
    }
    prelude = "set -euo pipefail\n" + "".join(f"{k}={v}\n" for k, v in values.items())
    result = subprocess.run(  # noqa: S603
        ["bash", "-c", prelude + tail],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    assert "browser-check: pk-conform exit" in result.stdout
    return result.returncode


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
@pytest.mark.parametrize(
    ("gate", "steps", "failed"),
    [
        (0, {"design": 0}, False),
        # Report only: findings do not fail the run, a broken design run does.
        (0, {"design": 1}, False),
        (0, {"design": 1, "report": False}, True),
        (0, {"design": 2}, True),
        (0, {"design": 0, "csp": 1}, True),
        (0, {"design": 0, "conform": 3}, True),
        (0, {"design": 0, "audit": 1}, True),
        (0, {"design": 0, "notice": 1}, True),
        # The gate: every finding fails.
        (1, {"design": 0}, False),
        (1, {"design": 1}, True),
        (1, {"design": 0, "csp": 1}, True),
        (1, {"design": 0, "notice": 1}, True),
    ],
)
def test_the_design_review_is_a_gate_unless_switched_to_report_only(
    tmp_path: Path, gate: int, steps: dict[str, Any], failed: bool
) -> None:
    assert (_verdict(tmp_path, gate=gate, **steps) != 0) is failed


def test_the_pages_of_the_administration_are_checked_in_its_persons_session() -> None:
    script = CHECK.read_text(encoding="utf-8")
    admin = script[script.index("admin_pages=()") : script.index("# Report only:")]
    for command in ("pk-audit.ts", "csp-check.mjs", "pk-conform.ts --design"):
        assert command in admin, command
    assert admin.count('--storage-state "$admin_state"') == 3
    assert admin.count('"${admin_pages[@]}"') == 3
    assert '--admin-storage-state "$admin_state" --admin-pages "$admin_list"' in script


def test_the_csp_check_is_an_es_module_on_the_installed_playwright() -> None:
    source = CSP_CHECK.read_text(encoding="utf-8")
    imports = re.findall(r'^import .* from "([^"]+)";$', source, re.M)
    assert imports and all(name.startswith("node:") for name in imports)
    # playwright-core as scripts/browser-tools.sh installs it to .pk/node_modules, no other
    # package (scripts/browser/package.json stays as the kit pins it).
    assert re.findall(r'require\("([^"]+)"\)', source) == ["playwright-core"]
    assert 'new URL("../../.pk/", import.meta.url)' in source
    # The pages run under the policy as served.
    assert "bypassCSP" not in source
    assert '"securitypolicyviolation"' in source
    assert "addInitScript(listen, STORE)" in source


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_browser_scripts_parse() -> None:
    for script in sorted(BROWSER.glob("*.mjs")):
        result = subprocess.run(  # noqa: S603
            ["node", "--check", script.relative_to(ROOT).as_posix()],  # noqa: S607
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr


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
