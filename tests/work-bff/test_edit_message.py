"""Editing an own message and sending it again: the later messages go, from the context of the
model, the exports and the title; the class stays, a waiting write expires, and nothing is
removed by a request that is refused."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from papaia_kit.audit import validate_event
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from conftest import (
    FakeLiteLLM,
    assert_envelope,
    audit_rows,
    delta,
    kit_catalogue,
    read_events,
)
from mcpfakes import FakeMcpServer, tool_call
from mefakes import EXPORT_SCHEMA_FILE
from test_mcp import _conversation_with_qdrant
from test_tool_audit import _confirm, _event, _halt, _pending_write, make_mcp, qdrant
from work_bff.db import (
    Conversation,
    ConversationClass,
    Database,
    Message,
    MessageTool,
    PendingAction,
    utcnow,
)
from work_bff.engine import turns
from work_bff.engine.llm import Chunk
from work_bff.state import AppState

__all__ = ["make_mcp", "qdrant"]


def _state(client: TestClient) -> AppState:
    state: AppState = client.app.state.work  # type: ignore[attr-defined]
    return state


def _new(client: TestClient) -> str:
    return str(client.post("/api/v1/conversations", json={}).json()["id"])


def _ask(client: TestClient, cid: str, content: str) -> None:
    response = client.post(f"/api/v1/conversations/{cid}/messages", json={"content": content})
    assert response.status_code == 200, response.text
    assert [name for name, _ in read_events(response)][-1] == "turn.finished"


def _conversation(client: TestClient, cid: str) -> dict[str, Any]:
    body: dict[str, Any] = client.get(f"/api/v1/conversations/{cid}").json()
    return body


def _contents(client: TestClient, cid: str) -> list[str]:
    return [m["content"] for m in _conversation(client, cid)["messages"] if m["role"] == "user"]


def _edit(client: TestClient, cid: str, message: int, content: str, **body: Any) -> httpx.Response:
    """Edit the person's `message`-th message (0: the first), as the page sends it."""
    messages = _conversation(client, cid)["messages"]
    own = [m for m in messages if m["role"] == "user"]
    body = {"content": content, "last_message_id": messages[-1]["id"], **body}
    return client.post(f"/api/v1/conversations/{cid}/messages/{own[message]['id']}/edit", json=body)


def _rows(client: TestClient, model: Any) -> list[Any]:
    async def rows() -> list[Any]:
        async with _state(client).db.sessionmaker() as db:
            return list(await db.scalars(select(model)))

    found: list[Any] = client.portal.call(rows)  # type: ignore[union-attr]
    return found


def _sent(fake_llm: FakeLiteLLM) -> str:
    """Everything of the last model request but the instructions."""
    return json.dumps(fake_llm.requests[-1]["messages"][1:], ensure_ascii=False)


def _export(client: TestClient) -> dict[str, Any]:
    document: dict[str, Any] = client.get("/api/v1/me/export").json()
    schema = json.loads(EXPORT_SCHEMA_FILE.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(document)
    return document


def test_editing_the_last_message_answers_the_new_text(
    signed_in: TestClient, fake_llm: FakeLiteLLM
) -> None:
    cid = _new(signed_in)
    _ask(signed_in, cid, "Wie lange gilt die Gewährleistng?")
    before = _conversation(signed_in, cid)["messages"]
    assert _export(signed_in)["conversations"][0]["messages"][0]["edited_at"] is None

    fake_llm.answer = [delta("Zwei Jahre."), "[DONE]"]
    response = _edit(signed_in, cid, 0, "Wie lange gilt die Gewährleistung?")

    events = read_events(response)
    assert [name for name, _ in events] == [
        "turn.started",
        "conversation.updated",
        "text.delta",
        "text.done",
        "turn.finished",
    ]
    question = events[0][1]["user_message"]
    assert (question["id"], question["content"]) == (
        before[0]["id"],
        "Wie lange gilt die Gewährleistung?",
    )
    after = _conversation(signed_in, cid)
    assert [(m["role"], m["content"]) for m in after["messages"]] == [
        ("user", "Wie lange gilt die Gewährleistung?"),
        ("assistant", "Zwei Jahre."),
    ]
    assert after["messages"][1]["id"] != before[1]["id"]
    # Neither the context, the title nor an export holds what was removed.
    assert after["title"] == "Wie lange gilt die Gewährleistung?"
    assert "Gewährleistng" not in _sent(fake_llm)
    assert "Hallo, wie kann ich helfen?" not in _sent(fake_llm)
    text = signed_in.get(f"/api/v1/conversations/{cid}/export").text
    assert "Gewährleistng" not in text and "Hallo, wie" not in text
    document = _export(signed_in)
    assert "Gewährleistng" not in json.dumps(document, ensure_ascii=False)
    edited, answer = document["conversations"][0]["messages"]
    assert edited["edited_at"] and answer["edited_at"] is None


def test_editing_an_earlier_message_removes_every_later_one(
    signed_in: TestClient, fake_llm: FakeLiteLLM
) -> None:
    cid = _new(signed_in)
    for question in ("Erste Frage", "Zweite Frage", "Dritte Frage"):
        _ask(signed_in, cid, question)

    response = _edit(signed_in, cid, 1, "Zweite Frage, genauer")

    # The title came from the first message, which stays.
    assert [name for name, _ in read_events(response)][1] == "text.delta"
    assert _contents(signed_in, cid) == ["Erste Frage", "Zweite Frage, genauer"]
    assert len(_conversation(signed_in, cid)["messages"]) == 4
    assert _conversation(signed_in, cid)["title"] == "Erste Frage"
    assert [m["content"] for m in fake_llm.requests[-1]["messages"][1:]] == [
        "Erste Frage",
        "Hallo, wie kann ich helfen?",
        "Zweite Frage, genauer",
    ]
    assert "Dritte" not in json.dumps(_export(signed_in), ensure_ascii=False)


def test_a_title_the_person_chose_stays(signed_in: TestClient) -> None:
    cid = _new(signed_in)
    _ask(signed_in, cid, "Erste Frage")
    signed_in.patch(f"/api/v1/conversations/{cid}", json={"title": "Angebot"})

    read_events(_edit(signed_in, cid, 0, "Andere Frage"))

    assert _conversation(signed_in, cid)["title"] == "Angebot"


def test_the_class_stays_when_the_result_that_raised_it_is_removed(
    make_mcp: Callable[[], TestClient], qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = make_mcp()
    cid = _conversation_with_qdrant(client)
    _ask(client, cid, "Hallo")
    qdrant.result_class = "confidential"
    fake_llm.queue = [
        [tool_call("qdrant__search", {"q": "Vertrag"}), "[DONE]"],
        [delta("Gefunden."), "[DONE]"],
    ]
    _ask(client, cid, "Suche den Vertrag")
    assert _conversation(client, cid)["data_class"] == "confidential"

    response = _edit(client, cid, 0, "Nur Hallo")

    assert read_events(response)[0][1]["data_class"] == "confidential"
    assert fake_llm.classes[-1] == "confidential"
    assert _conversation(client, cid)["data_class"] == "confidential"
    assert _rows(client, MessageTool) == []
    assert "Vertrag" not in _sent(fake_llm)


def test_a_waiting_write_expires_with_the_edit(
    make_mcp: Callable[[], TestClient], qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = make_mcp()
    cid = _conversation_with_qdrant(client)
    action = _pending_write(client, cid, fake_llm)

    response = _edit(client, cid, 0, "Lösche nichts, zeige nur")

    assert [name for name, _ in read_events(response)][-1] == "turn.finished"
    assert _rows(client, PendingAction) == []
    assert _rows(client, MessageTool) == []
    assert_envelope(_confirm(client, cid, action), "WORK-CHAT-006", 409)
    assert qdrant.calls == []


def test_a_write_that_ran_stays_done_and_its_line_goes(
    make_mcp: Callable[[], TestClient], qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = make_mcp()
    cid = _conversation_with_qdrant(client)
    action = _pending_write(client, cid, fake_llm)
    fake_llm.queue = [[delta("Erledigt."), "[DONE]"]]
    _event(read_events(_confirm(client, cid, action)), "tool.finished")
    ran = [r for r in audit_rows(client) if r["operation"] == "delete_collection"]
    # What the page reads to name the write before it asks.
    lines = [t for m in _conversation(client, cid)["messages"] for t in m["tools"]]
    assert [(t["access"], t["status"]) for t in lines] == [("write", "done")]

    read_events(_edit(client, cid, 0, "Zeige die alten Sammlungen"))

    assert qdrant.calls == [("delete_collection", {"q": "alt"})]
    assert _rows(client, MessageTool) == []
    assert _export(client)["tool_calls"] == []
    assert "Erledigt." not in _sent(fake_llm)
    # The row that says the write ran is kept.
    assert [r for r in audit_rows(client) if r["operation"] == "delete_collection"] == ran


def test_an_edit_is_audited_as_a_deletion(signed_in: TestClient) -> None:
    cid = _new(signed_in)
    _ask(signed_in, cid, "Erste Frage")
    _ask(signed_in, cid, "Zweite Frage")

    read_events(_edit(signed_in, cid, 0, "Andere Frage"))

    (row,) = audit_rows(signed_in)
    validate_event(row)
    assert (row["operation"], row["effect"], row["result"]) == ("edit_message", "delete", "allowed")
    assert row["object_ref"] == {"type": "conversation", "id": cid}
    # The first answer, the second question and its answer.
    assert row["detail"] == {"count": 3}
    assert "Frage" not in json.dumps(row)


def test_the_platform_halt_refuses_an_edit(
    make_client: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "state"
    _halt(folder, active=False)
    monkeypatch.setenv("PAPAIA_HALT_DIR", str(folder))
    client = make_client()
    client.get("/auth/login")
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    cid = _new(client)
    _ask(client, cid, "Erste Frage")
    _halt(folder, active=True)

    assert_envelope(_edit(client, cid, 0, "Andere Frage"), "PK-HALT-001", 503)

    assert _contents(client, cid) == ["Erste Frage"]
    (row,) = audit_rows(client)
    assert (row["operation"], row["result"]) == ("edit_message", "denied")


def test_no_edit_while_an_answer_is_written(signed_in: TestClient, fake_llm: FakeLiteLLM) -> None:
    cid = _new(signed_in)
    _ask(signed_in, cid, "Erste Frage")
    locks = _state(signed_in).turn_locks
    assert locks.try_acquire(cid)
    calls = len(fake_llm.requests)

    assert_envelope(_edit(signed_in, cid, 0, "Andere Frage"), "WORK-CHAT-004", 409)

    assert _contents(signed_in, cid) == ["Erste Frage"]
    assert len(fake_llm.requests) == calls
    locks.release(cid)
    read_events(_edit(signed_in, cid, 0, "Andere Frage"))
    # The step released the conversation again.
    assert locks.try_acquire(cid)


def test_a_long_answer_keeps_the_conversation_busy(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _new(signed_in)
    state = _state(signed_in)
    now = [0.0]
    monkeypatch.setattr(turns, "time", SimpleNamespace(monotonic=lambda: now[0]))
    taken: list[bool] = []

    async def slow(**_: Any) -> AsyncIterator[Chunk]:
        # Longer in total than the age at which a lock counts as left behind.
        for _ in range(3):
            now[0] += state.settings.llm_timeout - 1
            yield Chunk(content="x")
        taken.append(state.turn_locks.try_acquire(cid))

    monkeypatch.setattr(state.llm, "stream_chat", slow)
    _ask(signed_in, cid, "Erste Frage")

    assert taken == [False]


async def test_a_delete_meanwhile_waits_for_the_edit(
    postgres_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The edit holds the conversation's row on PostgreSQL. A deletion that arrives while it runs
    waits, so the edit does not fail once its line is in the erasure journal."""
    db = Database(postgres_url)
    try:
        await db.migrate()
        async with db.sessionmaker() as session, session.begin():
            conversation = Conversation(owner="anna")
            session.add(conversation)
            await session.flush()
            session.add(ConversationClass(conversation_id=conversation.id, data_class="internal"))
            question, answer = (
                Message(conversation_id=conversation.id, position=i, role=role, content=text)
                for i, (role, text) in enumerate([("user", "Alt"), ("assistant", "Antwort")])
            )
            session.add_all([question, answer])

        async def delete_it() -> None:
            async with db.sessionmaker() as session, session.begin():
                await session.execute(
                    delete(Conversation).where(Conversation.id == conversation.id)
                )

        read = turns._messages
        meanwhile: list[asyncio.Task[None]] = []
        finished_early: list[bool] = []

        async def read_then_delete(session: AsyncSession, conversation_id: str) -> list[Message]:
            rows = await read(session, conversation_id)
            meanwhile.append(asyncio.create_task(delete_it()))
            done, _ = await asyncio.wait(meanwhile, timeout=1)
            finished_early.append(bool(done))
            return rows

        monkeypatch.setattr(turns, "_messages", read_then_delete)
        await turns.prepare_turn(
            db.sessionmaker,
            conversation_id=conversation.id,
            owner="anna",
            model="m",
            content="Neu",
            system=lambda **_: "s",
            char_budget=100,
            result_budget=100,
            send_results=True,
            data_class="internal",
            edit=turns.Edit(question.id, answer.id, utcnow()),
        )
        await asyncio.wait_for(meanwhile[0], timeout=30)
        assert finished_early == [False]
    finally:
        await db.dispose()


def test_a_conversation_that_changed_since_is_left_alone(signed_in: TestClient) -> None:
    cid = _new(signed_in)
    _ask(signed_in, cid, "Erste Frage")
    seen = _conversation(signed_in, cid)["messages"][-1]["id"]
    _ask(signed_in, cid, "Zweite Frage")

    response = _edit(signed_in, cid, 0, "Andere Frage", last_message_id=seen)

    assert_envelope(response, "PK-CONFLICT-001", 409)
    assert _contents(signed_in, cid) == ["Erste Frage", "Zweite Frage"]
    assert audit_rows(signed_in) == []
    # The refused request holds no lock.
    assert _state(signed_in).turn_locks.try_acquire(cid)


def test_only_an_own_message_of_an_own_conversation(signed_in: TestClient) -> None:
    cid, other = _new(signed_in), _new(signed_in)
    _ask(signed_in, cid, "Erste Frage")
    _ask(signed_in, other, "Andere Unterhaltung")
    question, answer = _conversation(signed_in, cid)["messages"]
    foreign = _conversation(signed_in, other)["messages"][0]["id"]
    body = {"content": "Neu", "last_message_id": answer["id"]}
    for message_id in (answer["id"], foreign, "unknown"):
        url = f"/api/v1/conversations/{cid}/messages/{message_id}/edit"
        assert_envelope(signed_in.post(url, json=body), "PK-ACCESS-001", 404)

    state = _state(signed_in)
    create = partial(
        state.sessions.create,
        sub="someone-else",
        name="x",
        email="",
        roles=["work-user"],
        tokens=None,
    )
    own_cookie = signed_in.cookies["work_session"]
    own_token = signed_in.headers["X-CSRF-Token"]
    signed_in.cookies.set("work_session", signed_in.portal.call(create))  # type: ignore[union-attr]
    signed_in.headers["X-CSRF-Token"] = signed_in.get("/api/v1/me").json()["csrf_token"]
    url = f"/api/v1/conversations/{cid}/messages/{question['id']}/edit"
    assert_envelope(signed_in.post(url, json=body), "PK-ACCESS-001", 404)

    signed_in.cookies.set("work_session", own_cookie)
    signed_in.headers["X-CSRF-Token"] = own_token
    assert _contents(signed_in, cid) == ["Erste Frage"]
    assert _contents(signed_in, other) == ["Andere Unterhaltung"]
    assert audit_rows(signed_in) == []


def test_a_refused_edit_removes_nothing(
    make_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, tmp_path: Path
) -> None:
    # The core's alias: the catalogue names the classes of those routes only.
    fake_llm.model_info = [{"model_name": "papaia-chat", "model_info": {"mode": "chat"}}]
    services = kit_catalogue()
    services["models"] = [
        {"alias": "papaia-chat", "features": ["chat"], "context": 4096, "max_class": "internal"}
    ]
    path = tmp_path / "services.json"
    path.write_text(json.dumps(services), encoding="utf-8")
    client = make_client(mcp_directory_file=str(path), max_message_chars=40)
    client.get("/auth/login")
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    cid = _new(client)
    _ask(client, cid, "Erste Frage")

    assert_envelope(_edit(client, cid, 0, "  "), "PK-INPUT-001", 422)
    assert_envelope(_edit(client, cid, 0, "x" * 41), "WORK-CHAT-005", 422)
    assert_envelope(_edit(client, cid, 0, "Neu", model="gone"), "WORK-CHAT-001", 422)
    # The class of the input is now above the route of the model.
    _state(client).settings.text_data_class = "confidential"
    assert_envelope(_edit(client, cid, 0, "Neu"), "PK-CLASS-001", 403)

    assert _contents(client, cid) == ["Erste Frage"]
    assert len(_conversation(client, cid)["messages"]) == 2
    assert audit_rows(client) == []
