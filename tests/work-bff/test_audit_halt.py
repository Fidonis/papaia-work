"""Audit rows of deletions and the platform halt (papaia-kit)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from papaia_kit.correlation import CORRELATION_HEADER

from conftest import FakeLiteLLM
from work_bff.config import Settings


def _rows(settings: Settings) -> list[dict[str, Any]]:
    path = settings.database_url.split("///", 1)[1]
    with sqlite3.connect(path) as conn:
        bodies = conn.execute("SELECT body FROM audit_outbox ORDER BY source_seq").fetchall()
    return [json.loads(body) for (body,) in bodies]


def _sign_in(client: TestClient) -> TestClient:
    assert client.get("/auth/login", follow_redirects=False).status_code == 303
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    return client


def _halt(folder: Path, *, active: bool) -> None:
    folder.mkdir(exist_ok=True)
    document = {"active": active, "by": "host:ops", "reason": "test", "since": 1790000000}
    (folder / "halt.json").write_text(json.dumps(document), encoding="utf-8")


def test_deleting_a_conversation_writes_one_row(signed_in: TestClient, settings: Settings) -> None:
    cid = signed_in.post("/api/v1/conversations", json={}).json()["id"]
    response = signed_in.delete(
        f"/api/v1/conversations/{cid}", headers={CORRELATION_HEADER: "work-delete-0001"}
    )
    assert response.status_code == 204

    (row,) = _rows(settings)
    assert row["format"] == "papaia.audit/1"
    assert row["writer"] == "papaia-work"
    assert row["event"] == "operation"
    assert row["result"] == "allowed"
    assert row["role"] == "server"
    assert row["sub"] == settings.dev_user_sub
    assert row["identity_kind"] == "person"
    assert (row["catalog_id"], row["operation"], row["effect"]) == (
        "work",
        "delete_conversation",
        "delete",
    )
    assert row["object_ref"] == {"type": "conversation", "id": cid}
    assert row["correlation_id"] == "work-delete-0001"
    assert row["source_seq"] == 1


def test_a_missing_conversation_writes_no_row(signed_in: TestClient, settings: Settings) -> None:
    assert signed_in.delete("/api/v1/conversations/nope").status_code == 404
    assert _rows(settings) == []


def test_deleting_all_conversations_counts_them(signed_in: TestClient, settings: Settings) -> None:
    for _ in range(2):
        signed_in.post("/api/v1/conversations", json={})
    assert signed_in.delete("/api/v1/conversations").json() == {"deleted": 2}
    (row,) = _rows(settings)
    assert row["operation"] == "delete_all_conversations"
    assert row["detail"] == {"count": 2}


def test_halted_platform_refuses_a_message(
    make_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / "state"
    _halt(folder, active=True)
    monkeypatch.setenv("PAPAIA_HALT_DIR", str(folder))
    client = _sign_in(make_client())
    cid = client.post("/api/v1/conversations", json={}).json()["id"]

    response = client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Hallo"})

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "PK-HALT-001"
    assert body["correlation_id"] == response.headers[CORRELATION_HEADER]
    assert fake_llm.requests == []


def test_halted_platform_refuses_a_deletion_with_a_denied_row(
    make_client: Callable[..., TestClient],
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / "state"
    _halt(folder, active=False)
    monkeypatch.setenv("PAPAIA_HALT_DIR", str(folder))
    client = _sign_in(make_client())
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    _halt(folder, active=True)

    response = client.delete(f"/api/v1/conversations/{cid}")

    assert response.status_code == 503
    assert response.json()["code"] == "PK-HALT-001"
    assert client.get(f"/api/v1/conversations/{cid}").status_code == 200
    (row,) = _rows(settings)
    assert row["result"] == "denied"
    assert row["error_code"] == "PK-HALT-001"
    assert row["operation"] == "delete_conversation"


def test_an_unmounted_halt_folder_counts_as_halted(
    make_client: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PAPAIA_HALT_DIR", str(tmp_path / "missing"))
    client = _sign_in(make_client())
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    response = client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Hallo"})
    assert response.status_code == 503
