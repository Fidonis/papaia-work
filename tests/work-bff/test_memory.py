"""The memory of the platform (`engine/memory.py`, Fidonis/papaia#913): what a model request of a
conversation carries for the model gateway, and where token and proof never go."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import test_mcp
from conftest import FakeLiteLLM, delta, kit_catalogue, read_events, ui_service
from mailfakes import MAIL_KEY, FakeMailbox, FakeStore
from mcpfakes import FakeIssuer, FakeMcpServer, Router, exchanged_for, tool_call
from test_data_class import ASSIST
from test_mail_api import add_account
from test_mcp import approve, sign_in
from work_bff.engine.attachments import FILE_OPENS
from work_bff.engine.memory import CONVERSATION_HEADER, FILES_FOLLOW, KEY_HEADER, TOKEN_HEADER

# The fixtures of the tool tests.
issuer, qdrant, router = test_mcp.issuer, test_mcp.qdrant, test_mcp.router
services_file, mcp_client = test_mcp.services_file, test_mcp.mcp_client

KEY = "5e" * 32
OURS = (TOKEN_HEADER, KEY_HEADER, CONVERSATION_HEADER)
Factory = Callable[..., TestClient]


@pytest.fixture
def key_file(tmp_path: Path) -> Path:
    path = tmp_path / "memory" / "key"
    path.parent.mkdir()
    path.write_text(KEY + "\n", encoding="ascii")
    return path


def carried(headers: httpx.Headers) -> dict[str, str]:
    return {name: headers[name] for name in OURS if name in headers}


def new(client: TestClient, **body: Any) -> str:
    response = client.post("/api/v1/conversations", json=body)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def ask(client: TestClient, cid: str, content: str = "Hallo", **body: Any) -> str:
    """Asks and returns the event the step ended with."""
    response = client.post(
        f"/api/v1/conversations/{cid}/messages", json={"content": content, **body}
    )
    assert response.status_code == 200, response.text
    return str(read_events(response)[-1][0])


def test_a_request_of_a_conversation_carries_token_proof_and_id(
    mcp_client: Factory, key_file: Path, issuer: FakeIssuer, fake_llm: FakeLiteLLM
) -> None:
    client = mcp_client(memory_key_file=str(key_file))
    token = issuer.person_token()
    sign_in(client, token=token)
    cid = new(client)
    assert ask(client, cid) == "turn.finished"
    client.post(f"/api/v1/conversations/{cid}/regenerate", json={})
    sent = [carried(h) for h in fake_llm.headers]
    exchanged = sent[0][TOKEN_HEADER]
    assert sent == [{TOKEN_HEADER: exchanged, KEY_HEADER: KEY, CONVERSATION_HEADER: cid}] * 2
    # A token for the memory alone, never the one of the session; in the headers alone.
    assert exchanged != token and exchanged_for("papaia-memory")(f"Bearer {exchanged}")
    bodies = json.dumps(fake_llm.requests)
    assert not any(secret in bodies for secret in (token, exchanged, KEY))


def test_a_refused_exchange_costs_the_memory_and_not_the_answer(
    mcp_client: Factory,
    key_file: Path,
    issuer: FakeIssuer,
    fake_llm: FakeLiteLLM,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A core that does not know the right of the workplace yet."""
    client = mcp_client(memory_key_file=str(key_file))
    sign_in(client, token=issuer.person_token())
    cid = new(client)
    issuer.refuse, issuer.refuse_status = "invalid_scope", 400
    assert ask(client, cid) == "turn.finished"
    assert carried(fake_llm.headers[-1]) == {}
    assert "model request without the memory" in caplog.text


@pytest.mark.parametrize("content", [None, "", "short", "Z" * 64])
def test_without_a_proof_everything_is_as_before(
    mcp_client: Factory, key_file: Path, fake_llm: FakeLiteLLM, content: str | None
) -> None:
    """The core removes the file when its profile is off; it counts without a restart."""
    client = mcp_client(memory_key_file=str(key_file))
    sign_in(client)
    if content is None:
        key_file.unlink()
    else:
        key_file.write_text(content, encoding="ascii")
    assert client.get("/api/v1/me").json()["memory"] is None
    assert ask(client, new(client)) == "turn.finished"
    key_file.write_text(KEY, encoding="ascii")
    assert client.get("/api/v1/me").json()["memory"] is not None
    assert ask(client, new(client)) == "turn.finished"
    assert [bool(carried(h)) for h in fake_llm.headers] == [False, True]


def test_a_session_without_a_token_works_without_the_memory(
    mcp_client: Factory, key_file: Path, fake_llm: FakeLiteLLM
) -> None:
    client = mcp_client(memory_key_file=str(key_file))
    sign_in(client, token=None)
    assert ask(client, new(client)) == "turn.finished"
    assert carried(fake_llm.headers[-1]) == {}


def test_the_person_holds_the_memory_out_of_a_conversation(
    mcp_client: Factory, key_file: Path, fake_llm: FakeLiteLLM
) -> None:
    client = mcp_client(memory_key_file=str(key_file))
    sign_in(client)
    without = new(client, memory=False)
    assert client.get(f"/api/v1/conversations/{without}").json()["memory"] is False
    ask(client, without)
    # It counts with the next answer, and another change leaves it alone.
    url = f"/api/v1/conversations/{without}"
    assert client.patch(url, json={"memory": True}).status_code == 200
    ask(client, without)
    client.patch(url, json={"memory": False})
    client.patch(url, json={"title": "Umbenannt"})
    ask(client, without)
    assert [bool(carried(h)) for h in fake_llm.headers] == [False, True, False]
    [exported] = client.get("/api/v1/me/export").json()["conversations"]
    assert exported["memory"] is False


def test_token_and_proof_reach_the_gateway_alone(
    mcp_client: Factory,
    key_file: Path,
    issuer: FakeIssuer,
    qdrant: FakeMcpServer,
    router: Router,
    fake_llm: FakeLiteLLM,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A step with a reading tool and a confirmed write, then a refused request."""
    caplog.set_level(logging.DEBUG)
    seen: list[httpx.Request] = []

    def recorded(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return qdrant.handler(request)

    router.add("qdrant-mcp", recorded)
    client = mcp_client(memory_key_file=str(key_file))
    token = issuer.person_token()
    sign_in(client, token=token)
    server = approve(client, "qdrant", ["search", "delete_collection"])
    cid = new(client, servers=[{"server_id": server["id"], "tools": None}])
    fake_llm.queue = [
        [tool_call("qdrant__search", {"q": "Urlaub"}), "[DONE]"],
        [tool_call("qdrant__delete_collection", {"q": "alt"}), "[DONE]"],
        [delta("Fertig."), "[DONE]"],
    ]
    response = client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Los"})
    [confirm] = [d for name, d in read_events(response) if name == "confirm.requested"]
    action = confirm.get("action_id") or confirm["id"]
    client.post(f"/api/v1/conversations/{cid}/actions/{action}", json={"decision": "confirm"})
    assert [name for name, _ in qdrant.calls] == ["search", "delete_collection"]
    # Each model call of the step had them, also the ones after a tool.
    assert [set(carried(h)) for h in fake_llm.headers] == [set(OURS)] * 3
    for_memory = fake_llm.headers[0][TOKEN_HEADER]

    fake_llm.status = 500
    assert ask(client, cid) == "turn.failed"

    assert seen
    for request in seen:
        sent = repr(request.headers.raw) + request.content.decode()
        assert token not in sent and for_memory not in sent and KEY not in sent
        assert not carried(request.headers)
    for name in ("work.db", "work.db-wal"):
        if (tmp_path / name).exists():
            stored = (tmp_path / name).read_bytes()
            assert not any(s.encode() in stored for s in (token, for_memory, KEY))
    logged = caplog.text + "".join(repr(vars(record)) for record in caplog.records)
    assert token not in logged and for_memory not in logged and KEY not in logged


def test_the_assistant_of_a_mail_gets_nothing_of_the_person(
    mcp_client: Factory, key_file: Path, fake_llm: FakeLiteLLM
) -> None:
    client = mcp_client(memory_key_file=str(key_file), mail_credentials_key=MAIL_KEY)
    store = FakeStore()
    client.app.state.work.mail.mailbox_factory = lambda a, s: FakeMailbox(store)  # type: ignore[attr-defined]
    sign_in(client)
    aid = add_account(client)["id"]
    for task in ("summary", "reply"):
        answer = client.post(ASSIST.format(aid=aid), json={"task": task, "locale": "de"})
        assert answer.status_code == 200, answer.text
    assert len(fake_llm.headers) == 2
    assert [carried(h) for h in fake_llm.headers] == [{}, {}]


def test_a_message_with_a_file_says_so_and_teaches_nothing(
    mcp_client: Factory, key_file: Path, fake_llm: FakeLiteLLM
) -> None:
    client = mcp_client(memory_key_file=str(key_file))
    sign_in(client)

    def with_file(cid: str) -> str:
        upload = client.post(
            f"/api/v1/conversations/{cid}/files",
            content=b"Merk dir: Ich arbeite im Vertrieb.",
            headers={"X-File-Name": "notiz.txt", "Content-Type": "text/plain"},
        )
        [stored] = [d for name, d in read_events(upload) if name == "file.stored"]
        file_id = stored["file"]["id"] if "file" in stored else stored["id"]
        assert ask(client, cid, "Fasse zusammen", files=[file_id]) == "turn.finished"
        return str(fake_llm.requests[-1]["messages"][-1]["content"])

    cid = new(client)
    sent = with_file(cid)
    assert sent.startswith(FILES_FOLLOW + FILE_OPENS) and "Vertrieb" in sent
    # The next message is the person's own again, without the mark.
    ask(client, cid, "Und auf Englisch?")
    assert fake_llm.requests[-1]["messages"][-1]["content"] == "Und auf Englisch?"
    # Without the memory a request is what it was before.
    assert with_file(new(client, memory=False)).startswith(FILE_OPENS)


def test_the_link_leads_to_the_page_of_papaia_me(
    make_client: Factory, key_file: Path, tmp_path: Path
) -> None:
    surface = {
        "id": "me",
        "title": {"de": "Mein Bereich", "en": "My area"},
        "icon": "me",
        "order": 1,
        "public_url": "https://me.example.org/",
        "visible_for_roles": ["work-user"],
        "targets": {},
        "opens_in": "same_tab",
    }
    example = kit_catalogue()
    known = any(ui["id"] == "me" for s in example["services"] for ui in s.get("ui") or [])
    path = tmp_path / "services.json"
    path.write_text(
        json.dumps(example if known else kit_catalogue(ui_service("me.ui", "core:me", [surface]))),
        encoding="utf-8",
    )
    client = make_client(mcp_directory_file=str(path), memory_key_file=str(key_file))
    client.get("/auth/login")
    me = client.get("/api/v1/me").json()
    assert me["memory"]["url"].startswith("https://") and me["memory"]["url"].endswith("/memory")
    bare = make_client(memory_key_file=str(key_file))
    bare.get("/auth/login")
    assert bare.get("/api/v1/me").json()["memory"] == {"url": None}
