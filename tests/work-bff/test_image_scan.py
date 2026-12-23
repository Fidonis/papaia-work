"""The image scan: pinned Trivy, secret scanning on, one narrow exception for the kit's vectors."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "security" / "trivy-secret.yaml"
SCRIPT = ROOT / "scripts" / "image-scan.sh"


def _rules() -> list[dict[str, str]]:
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    assert set(data) == {"allow-rules"}, "only allow rules, no rule changes or disabled rules"
    rules = data["allow-rules"]
    assert isinstance(rules, list)
    return rules


def test_exactly_one_allow_rule_bound_to_a_path() -> None:
    (rule,) = _rules()
    assert set(rule) == {"id", "description", "path"}, "bound to its path only, no value pattern"
    assert rule["id"] == "papaia-kit-test-vectors"


@pytest.mark.parametrize(
    "path",
    [
        "opt/venv/lib/python3.12/site-packages/papaia_kit/_data/vectors/audit.v1.json",
        "/opt/venv/lib/python3.12/site-packages/papaia_kit/_data/vectors/correlation-id.json",
    ],
)
def test_the_rule_covers_the_kit_vectors(path: str) -> None:
    (rule,) = _rules()
    assert re.search(rule["path"], path)


@pytest.mark.parametrize(
    "path",
    [
        "opt/venv/lib/python3.12/site-packages/papaia_kit/_data/vectors/sub/file.json",
        "opt/venv/lib/python3.12/site-packages/papaia_kit/_data/other/audit.v1.json",
        "opt/venv/lib/python3.12/site-packages/work_bff/config.py",
        "opt/venv/lib/python3.12/site-packages/papaia_kit/audit/writer.py",
        "usr/share/nginx/html/assets/index.js",
        "etc/ssl/private/key.pem",
        "x/opt/venv/lib/python3.12/site-packages/papaia_kit/_data/vectors/audit.v1.json",
    ],
)
def test_the_rule_covers_nothing_else(path: str) -> None:
    (rule,) = _rules()
    assert not re.search(rule["path"], path)


def test_the_scan_keeps_the_secret_scanner_and_pins_trivy() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    assert re.search(r"aquasec/trivy:[0-9.]+@sha256:[0-9a-f]{64}", script)
    assert "--scanners vuln,secret" in script
    assert "--secret-config /config/trivy-secret.yaml" in script
    assert "--exit-code 1" in script
    assert "--severity HIGH,CRITICAL" in script


def test_the_scan_loads_the_database_in_every_run() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    assert "--skip-db-update" not in script
    assert "/root/.cache" not in script, "no database kept from an earlier run"
