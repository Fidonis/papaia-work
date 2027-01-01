"""What follows a restore of work-db (`trace_mode.after_restore`): the traces are off, every
debug has ended, and the conversations of the backup are out of debug of all. Nothing where the
add-on was never used."""

from __future__ import annotations

import asyncio
import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

import test_trace_content
import test_traces
from test_mcp import _new_conversation, _say
from test_trace_content import release_all
from test_trace_debug_own import ALL, on, one
from test_trace_modes import PATH, switch
from test_traces import MARKER, Receiver, flush
from work_bff import trace_debug, trace_mode, tracing
from work_bff.config import Settings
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
traced, debugged = test_traces.traced, test_trace_content.debugged


def _state(client: TestClient) -> Any:
    return client.app.state.work  # type: ignore[attr-defined]


def _run(client: TestClient, work: Any) -> Any:
    assert client.portal is not None
    return client.portal.call(work)


def _restored(client: TestClient) -> None:
    """As the core does it under a running process."""
    state = _state(client)

    async def work() -> None:
        await trace_mode.after_restore(state.db.sessionmaker, state.settings)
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


def _settings(folder: Path, url: str = "") -> Settings:
    return Settings(
        secret_key=secrets.token_hex(32),
        auth_mode="dev",
        traces_url=url,
        erasure_local_dir=str(folder),
    )


async def _sql(db: Database, statement: str) -> None:
    async with db.sessionmaker() as session, session.begin():
        await session.execute(text(statement))


def _broken(event: str) -> str:
    return f"CREATE TRIGGER broken BEFORE {event} BEGIN SELECT RAISE(ABORT, 'broken'); END"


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


def test_nothing_happens_where_the_add_on_was_never_used(path: str, tmp_path: Path) -> None:
    async def work() -> None:
        db = await _filled(path)
        await trace_mode.after_restore(db.sessionmaker, _settings(tmp_path))
        assert await _all(db, select(Conversation.debug_excluded)) == [False]
        assert await _all(db, select(TraceSetting)) == []
        assert await _all(db, select(ErasureState)) == []
        assert await trace_mode.restored_at(db.sessionmaker) is None
        await db.dispose()

    asyncio.run(work())


def test_what_the_backup_holds_counts_as_used_without_a_receiver(path: str, tmp_path: Path) -> None:
    async def work() -> None:
        db = await _filled(path)
        async with db.sessionmaker() as session, session.begin():
            session.add(TraceSetting(id=1, mode="quality", period=4, exclusion=False))
        await trace_mode.after_restore(db.sessionmaker, _settings(tmp_path))
        (row,) = await _all(db, select(TraceSetting))
        assert (row.mode, row.period, row.exclusion) == ("off_restored", 5, False)
        assert await _all(db, select(Conversation.debug_excluded)) == [True]
        await db.dispose()

    asyncio.run(work())


@pytest.mark.parametrize(
    "event", ["UPDATE OF debug_excluded ON conversations", "INSERT ON erasure_state"]
)
def test_a_failure_stops_neither_the_core_nor_the_start(
    path: str, tmp_path: Path, event: str
) -> None:
    pytest.importorskip("fcntl")
    from work_bff.erasure.journal import post_restore

    async def work() -> None:
        settings = _settings(tmp_path, "https://traces.invalid")
        file = tmp_path / ".traces-after-restore"
        db = await _filled(path)
        await _sql(db, _broken(event))
        assert await post_restore(db.sessionmaker, settings) == {"sessions": 1}
        assert await _all(db, select(WebSession)) == []
        assert file.exists() is event.startswith("INSERT")

        # The workplace starts, with the traces held off; and it does so again.
        for tracer in (Tracer(), Tracer()):
            await trace_mode.restore(db.sessionmaker, tracer, settings)
            await trace_debug.restore(db.sessionmaker, tracer)
            assert (tracer.held, tracer.mode, tracer.releases) == (True, "off", {})

        # Once it can be done, the next try does it, and only once.
        await _sql(db, "DROP TRIGGER broken")
        await trace_mode.restore(db.sessionmaker, tracer, settings)
        assert (tracer.held, tracer.mode, tracer.period) == (False, "off", 2)
        assert await _all(db, select(Conversation.debug_excluded)) == [True]
        assert await _all(db, select(ErasureState)) == []
        assert not file.exists()
        await trace_mode.restore(db.sessionmaker, tracer, settings)
        assert tracer.period == 2
        await db.dispose()

    asyncio.run(work())


def test_nothing_can_be_written_down(path: str, tmp_path: Path) -> None:
    async def work() -> None:
        db = await _filled(path)
        await _sql(db, _broken("INSERT ON erasure_state"))
        # Only the log says so; the core goes on.
        settings = _settings(tmp_path / "missing", "https://traces.invalid")
        await trace_mode.after_restore(db.sessionmaker, settings)
        await db.dispose()

    asyncio.run(work())


def test_held_traces_cannot_be_switched_on(
    traced: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(trace_mode, "RETRY_SECONDS", 0.05)
    with traced() as client:
        cid = _new_conversation(client)
        on(client, one(cid))
        state = _state(client)
        _run(client, lambda: _sql(state.db, _broken("UPDATE OF debug_excluded ON conversations")))
        _restored(client)
        found = client.get(PATH).json()
        assert (found["mode"], found["held"]) == ("off", True)
        for path, body in ((PATH, {"mode": "quality"}), (f"{PATH}/exclusion", {"allowed": False})):
            answer = client.put(path, json=body)
            assert answer.status_code == 409
        assert client.put(one(cid)).status_code == 409
        assert client.get(one(cid)).json()["active"] is False
        assert state.tracer.releases == {}

        _run(client, lambda: _sql(state.db, "DROP TRIGGER broken"))
        deadline = time.monotonic() + 10
        while client.get(PATH).json().get("held"):
            assert time.monotonic() < deadline
            time.sleep(0.05)
        assert client.get(PATH).json()["restored_at"]
        switch(client, "quality")
        assert client.get(one(cid)).json()["active"] is False


@pytest.mark.parametrize("whose", ["own", "all"])
@pytest.mark.parametrize("fails", [False, True])
def test_the_command_beside_a_running_process_ends_debug_there(
    debugged: Callable[..., TestClient],
    receiver: Receiver,
    monkeypatch: pytest.MonkeyPatch,
    whose: str,
    fails: bool,
) -> None:
    monkeypatch.setattr(tracing, "GATHER_SECONDS", 3600)
    client = debugged(text_data_class="internal")
    state = _state(client)
    cid = _new_conversation(client)
    if whose == "own":
        on(client, ALL)
    else:
        release_all(client)
    _say(client, cid, MARKER)
    flush(client)
    assert MARKER in receiver.text()
    receiver.requests.clear()

    _say(client, cid, MARKER)
    if fails:
        _run(client, lambda: _sql(state.db, _broken("UPDATE OF debug_excluded ON conversations")))
    # Without a word to the process: an answer waits to be sent, and others come.
    _run(client, lambda: trace_mode.after_restore(state.db.sessionmaker, state.settings))
    for conversation in (cid, _new_conversation(client)):
        _say(client, conversation, MARKER)
    flush(client)
    _say(client, _new_conversation(client), MARKER)
    flush(client)
    assert receiver.requests == []
    found = client.get(PATH).json()
    assert (found["mode"], found.get("held")) == ("off", True if fails else None)
    assert ("restored_at" in found) is not fails


def test_the_page_never_says_off_and_on_at_once(traced: Callable[..., TestClient]) -> None:
    with traced() as client:
        on(client, ALL)
        state = _state(client)
        _run(client, lambda: trace_mode.after_restore(state.db.sessionmaker, state.settings))
        found = client.get(PATH).json()
        assert found["mode"] == "off" and found["restored_at"]
        assert client.get(ALL).json()["active"] is False
        switch(client, "quality")
        assert "restored_at" not in client.get(PATH).json()
        assert client.get(ALL).json()["active"] is False
