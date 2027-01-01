"""What follows a restore of work-db (`trace_mode.after_restore`): the traces are off, every
debug has ended, and the conversations of the backup are out of debug of all. Nothing where the
add-on was never used."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

import test_traces
from test_mcp import _new_conversation
from test_trace_debug_own import ALL, on, one
from test_trace_modes import PATH, switch
from work_bff import trace_debug, trace_mode
from work_bff.db import (
    Conversation,
    Database,
    ErasureState,
    TraceSetting,
    WebSession,
    utcnow,
)
from work_bff.tracing import Tracer

issuer, qdrant, router = test_traces.issuer, test_traces.qdrant, test_traces.router
services_file, mcp_client = test_traces.services_file, test_traces.mcp_client
receiver, papaia_chat = test_traces.receiver, test_traces.papaia_chat
traced = test_traces.traced


def _state(client: TestClient) -> Any:
    return client.app.state.work  # type: ignore[attr-defined]


def _run(client: TestClient, work: Any) -> Any:
    assert client.portal is not None
    return client.portal.call(work)


def _restored(client: TestClient) -> None:
    """As the core does it under a running process."""
    state = _state(client)

    async def work() -> None:
        await trace_mode.after_restore(state.db.sessionmaker, True)
        await trace_mode.stop(state)

    _run(client, work)


def test_every_debug_ends_and_the_mode_is_off(traced: Callable[..., TestClient]) -> None:
    with traced() as client:
        first, second = _new_conversation(client), _new_conversation(client)
        on(client, one(first))
        on(client, ALL)
        _restored(client)
        found = client.get(PATH).json()
        assert found["mode"] == "off"
        since = found["restored_at"]
        assert since
        for path in (one(first), one(second), ALL):
            assert client.get(path).json()["active"] is False
        assert all(client.get(one(cid)).json()["excluded"] for cid in (first, second))

        # The reason stays when another setting changes, and goes with the choice of a mode.
        answer = client.put(f"{PATH}/exclusion", json={"allowed": False}).json()
        assert (answer["mode"], answer["restored_at"]) == ("off", since)
        client.put(f"{PATH}/exclusion", json={"allowed": True})
        switch(client, "quality")
        # No debug of the backup comes back with the mode; a new conversation is not left out.
        assert client.get(one(first)).json()["active"] is False
        assert client.get(ALL).json()["active"] is False
        assert client.get(one(_new_conversation(client))).json()["excluded"] is False
        assert on(client, one(first))["active"] is True


@pytest.fixture
def path(tmp_path: Path) -> str:
    return f"sqlite+aiosqlite:///{tmp_path / 'restored.db'}"


async def _filled(path: str) -> Database:
    db = Database(path)
    await db.migrate()
    async with db.sessionmaker() as session, session.begin():
        session.add(Conversation(owner="anna"))
        session.add(WebSession(id_hash="h", sub="anna", csrf_token="t", expires_at=utcnow()))
    return db


async def _all(db: Database, query: Any) -> list[Any]:
    async with db.sessionmaker() as session:
        return list(await session.scalars(query))


def test_nothing_happens_where_the_add_on_was_never_used(path: str) -> None:
    async def work() -> None:
        db = await _filled(path)
        await trace_mode.after_restore(db.sessionmaker, False)
        assert await _all(db, select(Conversation.debug_excluded)) == [False]
        assert await _all(db, select(TraceSetting)) == []
        assert await _all(db, select(ErasureState)) == []
        assert await trace_mode.restored_at(db.sessionmaker) is None
        await db.dispose()

    asyncio.run(work())


def test_what_the_backup_holds_counts_as_used_without_a_receiver(path: str) -> None:
    async def work() -> None:
        db = await _filled(path)
        async with db.sessionmaker() as session, session.begin():
            session.add(TraceSetting(id=1, mode="quality", period=4, exclusion=False))
        await trace_mode.after_restore(db.sessionmaker, False)
        (row,) = await _all(db, select(TraceSetting))
        assert (row.mode, row.period, row.exclusion) == ("off_restored", 5, False)
        assert await _all(db, select(Conversation.debug_excluded)) == [True]
        await db.dispose()

    asyncio.run(work())


def test_a_failure_ends_the_sessions_and_keeps_the_workplace_from_starting(path: str) -> None:
    pytest.importorskip("fcntl")
    from work_bff.erasure.journal import post_restore

    async def work() -> None:
        db = await _filled(path)
        async with db.sessionmaker() as session, session.begin():
            await session.execute(
                text(
                    "CREATE TRIGGER broken BEFORE UPDATE ON conversations "
                    "BEGIN SELECT RAISE(ABORT, 'broken'); END"
                )
            )
        with pytest.raises(Exception, match="broken"):
            await post_restore(db.sessionmaker, receiver=True)
        assert await _all(db, select(WebSession)) == []
        tracer = Tracer()
        with pytest.raises(Exception, match="broken"):
            await trace_mode.restore(db.sessionmaker, tracer)

        # Once it can be done, the start does it itself.
        async with db.sessionmaker() as session, session.begin():
            await session.execute(text("DROP TRIGGER broken"))
        await trace_mode.restore(db.sessionmaker, tracer)
        await trace_debug.restore(db.sessionmaker, tracer)
        assert (tracer.mode, tracer.period) == ("off", 2)
        assert await _all(db, select(Conversation.debug_excluded)) == [True]
        assert await _all(db, select(ErasureState)) == []
        await db.dispose()

    asyncio.run(work())
