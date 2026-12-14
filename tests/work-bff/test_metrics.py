"""`/metrics`: the gauges the core's `doctor` reads, without sign-in and never a document."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from work_bff.api.meta import METRICS_MEDIA_TYPE

# The line `doctor` takes the gauge's value from (papaia `tools/lib/module_health.py`, PROBE).
GAUGE = re.compile(
    r"^revocations_age_seconds(?:\{[^}]{0,512}\})?"
    r"[ \t]+([0-9.eE+-]{1,32})(?:[ \t]+-?[0-9]{1,20})?$"
)


def _samples(body: str) -> list[str]:
    return [line for line in body.splitlines() if GAUGE.match(line)]


def test_metrics_answer_without_a_session(client: TestClient) -> None:
    response = client.get("/metrics", follow_redirects=False)
    assert response.status_code == 200
    assert "location" not in response.headers
    assert response.headers["content-type"] == METRICS_MEDIA_TYPE
    assert response.headers["cache-control"] == "no-store"
    lines = response.text.splitlines()
    assert "# TYPE revocations_age_seconds gauge" in lines
    assert any(line.startswith("# HELP revocations_age_seconds ") for line in lines)


def test_no_age_is_reported_while_no_revocation_list_is_applied(client: TestClient) -> None:
    # work-bff applies no revocation list yet: `doctor` reads "does not report" instead of an age.
    assert _samples(client.get("/metrics").text) == []


def test_metrics_answer_the_same_with_a_session(signed_in: TestClient) -> None:
    response = signed_in.get("/metrics", follow_redirects=False)
    assert response.status_code == 200
    assert response.headers["content-type"] == METRICS_MEDIA_TYPE
    assert 'id="work-root"' not in response.text
