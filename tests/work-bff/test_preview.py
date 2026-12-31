"""The document the HTML preview runs in (docs/adr/0002-html-preview.md): its policy lets a page
have its inline styles and `data:` pictures and nothing else, and runs no script but its own.
And the rule that tells the model how to write such a page."""

from __future__ import annotations

import base64
import hashlib
import re

from fastapi.testclient import TestClient

from conftest import FakeLiteLLM, read_events


def test_the_frame_has_a_policy_of_its_own(client: TestClient) -> None:
    answer = client.get("/api/v1/preview/frame")

    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("text/html")
    policy = dict(
        (part.split()[0], part.split()[1:])
        for part in answer.headers["content-security-policy"].split("; ")
    )
    assert policy["sandbox"] == ["allow-scripts"]
    assert policy["default-src"] == ["'none'"]
    assert policy["style-src"] == ["'unsafe-inline'"]
    assert policy["img-src"] == policy["media-src"] == policy["font-src"] == ["data:"]
    assert policy["form-action"] == policy["base-uri"] == ["'none'"]
    assert policy["frame-ancestors"] == ["'self'"]
    # Nothing is allowed to connect anywhere: no directive beside `default-src` says otherwise.
    assert "connect-src" not in policy and "frame-src" not in policy
    # The one script of the document is the one the policy names, byte for byte.
    [script] = re.findall(rb"<script>(.*?)</script>", answer.content, re.DOTALL)
    digest = base64.b64encode(hashlib.sha256(script).digest()).decode()
    assert policy["script-src"] == [f"'sha256-{digest}'"]
    assert b"</script" not in script
    assert answer.headers["x-dns-prefetch-control"] == "off"
    assert answer.headers["referrer-policy"] == "no-referrer"


def test_a_conversation_learns_how_to_write_a_page(
    signed_in: TestClient, fake_llm: FakeLiteLLM
) -> None:
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]

    answer = signed_in.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Hallo"})

    assert read_events(answer)[-1][0] == "turn.finished"
    system = fake_llm.requests[-1]["messages"][0]["content"]
    assert "führt dabei keine Skripte aus" in system
