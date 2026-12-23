"""The PostgreSQL of the job `test` in CI. The tests that run against it are skipped without
`WORK_TEST_POSTGRES_URL`, so a job that lost the server or the variable would still pass."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
IMAGE = re.compile(r"(postgres:[^\s@]+)@sha256:[0-9a-f]{64}")


def test_the_job_starts_the_postgresql_of_the_compose_file_and_names_it() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    steps = yaml.safe_load(workflow)["jobs"]["test"]["steps"]
    compose = (ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    wanted = yaml.safe_load(compose)["services"]["work-db"]["image"]

    (start,) = [i for i, step in enumerate(steps) if "docker run" in step.get("run", "")]
    (found,) = IMAGE.findall(steps[start]["run"])
    assert found == wanted

    (tests,) = [i for i, step in enumerate(steps) if "pytest" in step.get("run", "")]
    assert start < tests
    url = steps[tests]["env"]["WORK_TEST_POSTGRES_URL"]
    assert url == "postgresql+asyncpg://work:work-test@localhost:5432/work"
