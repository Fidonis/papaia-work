"""Licences of the runtime dependencies of work-bff and work-web.

    uv run --no-project scripts/licenses.py --check
        fails when a runtime dependency is under a copyleft licence only
    uv run --no-project scripts/licenses.py --write THIRD_PARTY_LICENSES.md
        writes the list of all runtime dependencies with their licences

Needs uv on the PATH and the npm workspace installed (npm ci at the repository root). The
Python list comes from a throw-away environment synced from src/work-bff's lock file without
the development group; the npm list covers the production dependencies, the code that is
bundled into the front end. Development tools are left out of both.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
COPYLEFT = re.compile(
    r"^(?:GNU )?(?:GPL|LGPL|AGPL|(?:Lesser |Library |Affero )?General Public Licen[cs]e|Affero|"
    r"OSL|Open Software License|EUPL|European Union Public Licen[cs]e|SSPL|"
    r"Server Side Public License)(?:[ -].*)?$",
    re.IGNORECASE,
)

Package = dict[str, str]


def python_packages() -> list[Package]:
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(Path(tmp) / "venv")}
        command = [
            "uv",
            "run",
            "--frozen",
            "--no-dev",
            "--quiet",
            "--with",
            "pip-licenses",
            "pip-licenses",
            "--format=json",
            "--with-urls",
            "--ignore-packages",
            "papaia-work-bff",
        ]
        output = subprocess.run(
            command,
            cwd=ROOT / "src" / "work-bff",
            env=env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    return sorted(
        (
            {
                "name": entry["Name"],
                "version": entry["Version"],
                "license": entry["License"],
                "url": entry.get("URL", ""),
            }
            for entry in json.loads(output)
        ),
        key=lambda p: p["name"].casefold(),
    )


def npm_packages() -> list[Package]:
    """The production packages of the npm workspace, read from the root package-lock.json.

    npm marks every package that only the development tools need with "dev" or "devOptional";
    all others end up in the front end's bundle. The licence comes from the lock file, the
    address of the source from the installed package's package.json.
    """
    lock = json.loads((ROOT / "package-lock.json").read_text(encoding="utf-8"))
    packages: dict[tuple[str, str], Package] = {}
    for path, entry in lock["packages"].items():
        if not path.startswith("node_modules/") or entry.get("link"):
            continue
        if entry.get("dev") or entry.get("devOptional"):
            continue
        manifest = json.loads((ROOT / path / "package.json").read_text(encoding="utf-8"))
        name = path.rpartition("node_modules/")[2]
        packages[(name, entry["version"])] = {
            "name": name,
            "version": entry["version"],
            "license": entry.get("license") or "UNKNOWN",
            "url": _source_url(manifest),
        }
    return sorted(packages.values(), key=lambda p: (p["name"].casefold(), p["version"]))


def _source_url(manifest: dict[str, Any]) -> str:
    """The package's repository as a web address (from git+https://…, git@…, owner/repo)."""
    repository = manifest.get("repository")
    url = repository.get("url", "") if isinstance(repository, dict) else repository
    if not isinstance(url, str):
        return ""
    shorthand = re.fullmatch(r"(?:github:)?([\w.-]+/[\w.-]+)", url)
    if shorthand:
        return f"https://github.com/{shorthand.group(1)}"
    url = re.sub(r"^git\+", "", url)
    url = re.sub(r"^(?:git|ssh)://(?:git@)?", "https://", url)
    url = re.sub(r"^git@([^:/]+):", r"https://\1/", url)
    return re.sub(r"\.git$", "", url)


def copyleft_only(licence: str) -> bool:
    """True when no alternative of the licence expression is free of copyleft."""
    for alternative in re.split(r"\s+OR\s+", licence.strip()):
        parts = [p.strip(" ()") for p in re.split(r"\s+AND\s+|;", alternative)]
        if not any(COPYLEFT.match(part) for part in parts if part):
            return False
    return bool(licence.strip())


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _table(packages: list[Package]) -> list[str]:
    lines = ["| Name | Version | License | URL |", "|---|---|---|---|"]
    for p in packages:
        cells = [p["name"], p["version"], p["license"], p["url"]]
        lines.append("| " + " | ".join(_cell(c) for c in cells) + " |")
    return lines


def write(path: Path, python: list[Package], npm: list[Package]) -> None:
    lines = [
        "# Third-party licenses",
        "",
        "This file is generated by [`scripts/licenses.py`](scripts/licenses.py), which the",
        "[`License check`](.github/workflows/license-check.yml) workflow runs on every push to",
        "`main`. Do not edit it by hand: the next run replaces manual changes.",
        "",
        "It lists the runtime dependencies only. Development tools (linters, type checkers,",
        "test runners, the build tool chain) are not part of the images and are left out.",
        "",
        "## work-bff (Python)",
        "",
        *_table(python),
        "",
        "## work-web (npm, bundled into the front end)",
        "",
        *_table(npm),
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail on copyleft-only licences")
    parser.add_argument("--write", type=Path, metavar="PATH", help="write the markdown list")
    args = parser.parse_args()
    if not args.check and not args.write:
        parser.error("give --check, --write PATH or both")

    python, npm = python_packages(), npm_packages()
    if args.write:
        write(args.write, python, npm)
    if args.check:
        offenders = [p for p in python + npm if copyleft_only(p["license"])]
        if offenders:
            print("Copyleft dependencies detected:", file=sys.stderr)
            for p in offenders:
                print(f"  - {p['name']} {p['version']}: {p['license']}", file=sys.stderr)
            return 1
        print(f"OK: {len(python)} Python and {len(npm)} npm packages, no copyleft-only licence.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
