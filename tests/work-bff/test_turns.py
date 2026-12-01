from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from work_bff.db import Conversation, Database, Message
from work_bff.engine.llm import Chunk, LLMClient
from work_bff.engine.turns import (
    TurnLocks,
    _context,
    derive_title,
    prepare_turn,
    recover_interrupted,
    stream_turn,
)


class SlowLLM:
    """Yields one chunk, then waits until it is cancelled."""

    async def stream_chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        user: str,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> AsyncIterator[Chunk]:
        yield Chunk(content="Teil")
        await asyncio.sleep(3600)
        yield Chunk(content="nie")  # pragma: no cover


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'turns.db'}")
    await database.create_schema()
    yield database
    await database.dispose()


async def _conversation(db: Database) -> str:
    async with db.sessionmaker() as session, session.begin():
        conversation = Conversation(owner="me")
        session.add(conversation)
    return conversation.id


async def test_stopped_answer_keeps_the_partial_text(db: Database) -> None:
    cid = await _conversation(db)
    locks = TurnLocks(max_age=60)
    assert locks.try_acquire(cid)
    turn = await prepare_turn(
        db.sessionmaker,
        conversation_id=cid,
        owner="me",
        model="m",
        content="Frage",
        system="Sie sind papaia.",
        char_budget=1000,
    )
    events = stream_turn(
        turn,
        sessionmaker=db.sessionmaker,
        llm=SlowLLM(),  # type: ignore[arg-type]
        pseudonym="work-x",
        locks=locks,
    )
    seen = [await anext(events) for _ in range(3)]  # started, title, first delta
    assert b"text.delta" in seen[2]
    await events.aclose()  # the person pressed "stop": the connection closes

    async with db.sessionmaker() as session:
        answer = await session.get(Message, turn.assistant_id)
    assert answer is not None
    assert (answer.status, answer.content) == ("stopped", "Teil")
    assert locks.try_acquire(cid)


async def test_interrupted_answers_are_marked_on_start(db: Database) -> None:
    cid = await _conversation(db)
    async with db.sessionmaker() as session, session.begin():
        session.add(Message(conversation_id=cid, position=0, role="assistant", status="streaming"))
    assert await recover_interrupted(db.sessionmaker) == 1
    assert await recover_interrupted(db.sessionmaker) == 0


async def test_prepare_turn_refuses_foreign_conversation(db: Database) -> None:
    cid = await _conversation(db)
    with pytest.raises(Exception, match="not_found"):
        await prepare_turn(
            db.sessionmaker,
            conversation_id=cid,
            owner="someone-else",
            model="m",
            content="x",
            system="Sie sind papaia.",
            char_budget=1000,
        )


def test_context_keeps_the_newest_messages_within_budget() -> None:
    messages = [
        Message(role="user", content="a" * 50, status="complete"),
        Message(role="assistant", content="b" * 50, status="complete"),
        Message(role="user", content="c" * 50, status="complete"),
        Message(role="assistant", content="", status="failed"),
        Message(role="user", content="d" * 10, status="complete"),
    ]
    context = _context(messages, char_budget=70)
    assert [m["content"][0] for m in context] == ["c", "d"]


def test_context_always_has_the_last_message() -> None:
    messages = [Message(role="user", content="x" * 500, status="complete")]
    assert len(_context(messages, char_budget=10)) == 1


def test_context_starts_with_the_person() -> None:
    messages = [
        Message(role="user", content="a" * 40, status="complete"),
        Message(role="assistant", content="b" * 10, status="complete"),
        Message(role="user", content="c" * 10, status="complete"),
    ]
    assert [m["role"] for m in _context(messages, char_budget=30)] == ["user"]


def test_derive_title() -> None:
    assert derive_title("  Kurze   Frage\n") == "Kurze Frage"
    long = "Wie hat sich der Umsatz je Region im dritten Quartal gegenüber dem zweiten entwickelt?"
    title = derive_title(long)
    assert title.endswith("…") and len(title) <= 61


async def test_model_list_falls_back_to_v1_models() -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/model/info":
            return httpx.Response(403)
        return httpx.Response(200, json={"data": [{"id": "a"}, {"id": "b"}, {"id": "a"}]})

    llm = LLMClient(
        base_url="http://x",
        api_key="k",
        timeout=5,
        allowlist=[],
        default_model="b",
        cache_seconds=60,
        transport=httpx.MockTransport(handler),
    )
    assert await llm.models() == ["a", "b"]
    assert await llm.default_model() == "b"
    await llm.aclose()
