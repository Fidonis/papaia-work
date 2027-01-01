"""Deletions of traces at the receiver (`work_bff.trace_deletions`), and conversations taken out of
debug of all. The receiver keeps what it gets, as the add-on does, and deletes on request."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import test_trace_debug_central
import test_trace_debug_own
import test_traces
import tracecontract
from conftest import FakeLiteLLM, audit_rows, delta
from test_mcp import _new_conversation, _say
from test_ratings import rate
from test_trace_content import Gate, _database
from test_trace_debug_central import PATH as CENTRAL
from test_trace_debug_central import REASON, as_, switch
from test_trace_debug_own import ALL, Clock, halt_platform, off, on, one
from test_traces import (
    ANSWERS,
    DELETES,
    MARKER,
    URL,
    USAGE,
    _decide,
    _started,
    _stored,
    flush,
    prepared,
    streamed,
)
from work_bff import trace_deletions, tracing
from work_bff.db import Conversation, ConversationTrace, Database
from work_bff.erasure.person import erase_person
from work_bff.trace_deletions import SECOND_AFTER, DeletionSender
from work_bff.tracing import Tracer

issuer, qdrant, router = test_traces.issuer, test_traces.qdrant, test_traces.router
services_file, mcp_client = test_traces.services_file, test_traces.mcp_client
papaia_chat, traced = test_traces.papaia_chat, test_traces.traced
db, tracer = test_traces.db, test_traces.tracer
ready, clock = test_trace_debug_central.ready, test_trace_debug_own.clock

SETTING = "/api/v1/admin/telemetry/exclusion"
TELEMETRY = "/api/v1/admin/telemetry"
TELLS = [delta(f"Die Kennung ist {MARKER}."), USAGE, "[DONE]"]
Factory = Callable[..., TestClient]


class Receiver(test_traces.Receiver):
    """What the add-on holds, by trace id, and the messages it got."""

    def __init__(self) -> None:
        super().__init__()
        self.held: dict[str, str] = {}
        self.deletions: list[list[str]] = []
        self.rated: list[str] = []
        self.secrets: set[str] = set()
        self.status = 200
        # Traces it cannot delete.
        self.stuck: set[str] = set()
        self.stuck_answer: int | str = 500

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.status == 0:
            raise httpx.ConnectError("away")
        if request.url.path == "/v1/ratings":
            self.rated.append(json.loads(request.content)["trace_id"])
            return httpx.Response(202)
        if request.url.path == "/v1/deletions":
            body = json.loads(request.content)
            assert tracecontract.violations("deletion", body) == []
            assert str(request.url) == f"{URL}/v1/deletions"
            self.secrets.add(request.headers["authorization"])
            ids = body["trace_ids"]
            self.deletions.append(ids)
            if self.status != 200:
                return httpx.Response(self.status)
            if self.stuck & set(ids):
                if self.stuck_answer == "slow":
                    raise httpx.ReadTimeout("slow")
                if self.stuck_answer == "breaks off":
                    raise httpx.RemoteProtocolError("breaks off")
                return httpx.Response(int(self.stuck_answer))
            for trace_id in ids:
                self.held.pop(trace_id, None)
            return httpx.Response(200, json={})
        for span in tracecontract.spans(tracecontract.flatten(json.loads(request.content))):
            text = self.held.get(span["traceId"], "") + json.dumps(span, ensure_ascii=False)
            self.held[span["traceId"]] = text
        return super().handler(request)

    def knows(self, word: str) -> bool:
        return word in "".join(self.held.values())


@pytest.fixture
def receiver() -> Receiver:
    return Receiver()


@pytest.fixture
def deleting(
    ready: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: FakeLiteLLM
) -> Factory:
    """Debug of all runs; the tests send the deletions themselves."""
    monkeypatch.setattr(DeletionSender, "start", lambda _: None)
    monkeypatch.setattr(tracing, "GATHER_SECONDS", 3600)
    secrets = {}
    for name in ("ratings", "deletions"):
        file = tmp_path / f"{name}-secret"
        file.write_text(f"{name}-" + "s" * 32, encoding="ascii")
        secrets[f"{name}_secret_file"] = str(file)

    def factory(*, debug: bool = True, **overrides: Any) -> TestClient:
        client = ready("off", **{**secrets, **overrides})
        if debug and client.get(CENTRAL).json()["latest"] is None:
            assert client.post(CENTRAL, json={"reason": REASON}).status_code == 200
        fake_llm.answer = TELLS
        return client

    return factory


def work(client: TestClient) -> bool:
    """One look of the background task."""
    done: bool = client.portal.call(client.app.state.work.deletions.flush)  # type: ignore[attr-defined,union-attr]
    return done


def rows(client: TestClient) -> dict[str, tuple[bool, int]]:
    """The traces of work-db: whether each is to be deleted, and its step."""

    async def read() -> dict[str, tuple[bool, int]]:
        async with client.app.state.work.db.sessionmaker() as db:  # type: ignore[attr-defined]
            found = await db.scalars(select(ConversationTrace))
            return {r.trace_id: (r.conversation_id is None, r.step) for r in found}

    return client.portal.call(read)  # type: ignore[union-attr,no-any-return]


def exclude(client: TestClient, cid: str) -> httpx.Response:
    return client.post(f"{one(cid)}/exclusion")


# --- taken out of debug of all ----------------------------------------------------------------


def test_tel_21_of_a_conversation_taken_out_no_content_is_found_any_more(
    deleting: Factory, receiver: Receiver, fake_llm: FakeLiteLLM, clock: Clock
) -> None:
    client = deleting()
    other, cid = _new_conversation(client), _new_conversation(client)
    _say(client, other, "Bleibt")
    _say(client, cid, MARKER)
    _say(client, cid, MARKER)
    flush(client)
    # Also of an answer that was made again since: work-db has no message of it any more.
    client.post(f"/api/v1/conversations/{cid}/regenerate", json={"locale": "de"})
    flush(client)
    assert receiver.knows(MARKER)
    assert len(receiver.held) == 4
    assert client.get("/api/v1/debug").json()["central"]["can_exclude"] is True
    kept = next(t for t, text in receiver.held.items() if "Bleibt" in text)

    state = exclude(client, cid)
    assert (state.status_code, state.json()["excluded"]) == (200, True)
    # A second time there is nothing to do: one audit row.
    assert exclude(client, cid).status_code == 200
    assert work(client)
    assert list(receiver.held) == [kept]
    receiver.held.clear()

    # From then on the conversation shows replaced, with its measurements.
    receiver.requests.clear()
    _say(client, cid, MARKER)
    flush(client)
    spans = receiver.spans()
    assert not receiver.knows(MARKER)
    (call,) = [s["attributes"] for s in spans if s["name"] == "chat"]
    assert call["papaia.mode"] == "debug"
    assert call["papaia.redaction.reason"] == "excluded"
    assert call["gen_ai.usage.input_tokens"] == 321
    # Others are recorded as before, and the page says it of this one alone.
    _say(client, other, MARKER)
    flush(client)
    assert receiver.knows(MARKER)
    assert client.get(one(other)).json()["excluded"] is False
    (row,) = [r for r in audit_rows(client) if r["operation"] == "exclude_from_debug"]
    assert row["object_ref"] == {"type": "conversation", "id": cid}


def test_tel_21_an_answer_that_waits_does_not_show_content_after_it(
    deleting: Factory, receiver: Receiver, fake_llm: FakeLiteLLM
) -> None:
    """Neither one that waited at that time, nor one that begins and waits afterwards."""
    client = deleting()
    cid = _started(client)
    fake_llm.queue = [DELETES, TELLS]
    events = _say(client, cid, MARKER)
    flush(client)
    exclude(client, cid)
    work(client)
    assert receiver.held == {}
    _decide(client, cid, events, "confirm")
    flush(client)
    assert receiver.held == {}
    fake_llm.queue = [DELETES, TELLS]
    _decide(client, cid, _say(client, cid, MARKER), "confirm")
    flush(client)
    assert receiver.held and not receiver.knows(MARKER)


def test_tel_21_what_waits_in_the_queue_does_not_leave(
    deleting: Factory, receiver: Receiver
) -> None:
    client = deleting()
    cid = _new_conversation(client)
    _say(client, cid, MARKER)
    assert receiver.requests == []
    exclude(client, cid)
    flush(client)
    assert receiver.held == {}


def test_tel_21_the_administration_decides_whether_people_may(
    deleting: Factory, tmp_path: Path
) -> None:
    database = f"sqlite+aiosqlite:///{tmp_path / 'exclusion.db'}"
    client = deleting(database_url=database)
    before, cid = _new_conversation(client), _new_conversation(client)
    exclude(client, before)
    period = client.app.state.work.tracer.period  # type: ignore[attr-defined]
    assert client.put(SETTING, json={"allowed": False}).json()["exclusion"] is False
    assert client.app.state.work.tracer.period == period  # type: ignore[attr-defined]
    client = deleting(database_url=database)
    # The notice says so, and what was taken out stays out.
    central = client.get("/api/v1/debug").json()["central"]
    assert central["can_exclude"] is False
    assert exclude(client, cid).status_code == 409
    assert client.get(one(cid)).json()["excluded"] is False
    assert client.get(one(before)).json()["excluded"] is True
    # A change of the mode leaves the setting as it is, also in work-db.
    switch(client, "off")
    switch(client, "quality")
    assert client.get(TELEMETRY).json()["exclusion"] is False
    client = deleting(database_url=database)
    assert client.get(TELEMETRY).json()["exclusion"] is False
    client.put(SETTING, json={"allowed": True})
    operations = [r["operation"] for r in audit_rows(client) if "exclusion" in r["operation"]]
    assert operations == ["set_debug_exclusion_off", "set_debug_exclusion_on"]
    as_(client, "anna", ("work-user",))
    assert client.put(SETTING, json={"allowed": False}).status_code == 403


def test_tel_21_only_ones_own_conversation_also_while_the_platform_is_halted(
    deleting: Factory, tmp_path: Path
) -> None:
    client = deleting()
    cid = _new_conversation(client)
    as_(client, "anna", ("work-user",))
    assert exclude(client, cid).status_code == 404
    as_(client, "erika")
    halt_platform(client, tmp_path)
    assert exclude(client, cid).json()["excluded"] is True


@pytest.mark.parametrize("scope", ["one", "all", "all, later"])
def test_tel_21_debug_of_ones_own_ends_with_it(
    deleting: Factory, receiver: Receiver, scope: str
) -> None:
    client = deleting()
    cid, other = _new_conversation(client), _new_conversation(client)
    if scope != "all, later":
        on(client, ALL if scope == "all" else one(cid))
    _say(client, cid, MARKER)
    flush(client)
    assert receiver.knows(MARKER)
    exclude(client, cid)
    work(client)
    assert receiver.held == {}
    if scope == "all, later":
        on(client, ALL)
    state = client.get(one(cid)).json()
    assert (state["active"], state["excluded"]) == (False, True)
    _say(client, cid, MARKER)
    flush(client)
    assert receiver.held and not receiver.knows(MARKER)
    # The others stay under "all".
    assert client.get(one(other)).json()["active"] is (scope != "one")


def test_tel_21_taken_out_it_is_recorded_again_only_on_purpose(
    deleting: Factory, receiver: Receiver, fake_llm: FakeLiteLLM
) -> None:
    """And nothing from before shows then, neither from before the exclusion nor after it."""
    client = deleting()
    fake_llm.answer = ANSWERS
    cid = _new_conversation(client)
    on(client, one(cid))
    _say(client, cid, f"{MARKER} davor")
    exclude(client, cid)
    _say(client, cid, f"{MARKER} danach")
    work(client)
    flush(client)
    receiver.held.clear()
    state = on(client, one(cid))
    assert state["excluded"] is True
    _say(client, cid, "Wieder")
    flush(client)
    assert receiver.knows("Wieder") and receiver.knows("no_release")
    assert not receiver.knows(MARKER)


@pytest.mark.parametrize("by_hand", [False, True])
def test_tel_21_taken_out_a_second_time_after_debug_of_ones_own(
    deleting: Factory, receiver: Receiver, by_hand: bool
) -> None:
    client = deleting()
    cid = _new_conversation(client)
    exclude(client, cid)
    on(client, one(cid))
    _say(client, cid, MARKER)
    flush(client)
    assert receiver.knows(MARKER)
    if by_hand:
        off(client, one(cid))
        # Also after debug of all has ended.
        assert client.delete(CENTRAL).status_code == 200
        assert client.get("/api/v1/debug").json()["can_exclude"] is True
    assert client.get(one(cid)).json()["recorded_since"] is True
    state = exclude(client, cid).json()
    assert (state["active"], state["excluded"]) == (False, True)
    assert state["recorded_since"] is False
    work(client)
    assert receiver.held == {}
    # A third time there is nothing to end or delete: no further audit row.
    exclude(client, cid)
    taken = [r for r in audit_rows(client) if r["operation"] == "exclude_from_debug"]
    assert len(taken) == 2


def test_tel_21_nobody_is_promised_a_deletion_while_the_secret_is_unusable(
    deleting: Factory, receiver: Receiver, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    client = deleting()
    before, cid = _new_conversation(client), _new_conversation(client)
    _say(client, before, MARKER)
    flush(client)
    exclude(client, before)
    file = tmp_path / "deletions-secret"
    secret = file.read_text(encoding="ascii")
    file.write_text("short", encoding="ascii")
    assert client.get("/api/v1/debug").json()["central"]["can_exclude"] is False
    assert exclude(client, cid).status_code == 409
    # What was taken out before stays to be deleted, and the log says why it is not.
    assert not work(client)
    assert receiver.knows(MARKER)
    assert "WORK_DELETIONS_SECRET_FILE cannot be used" in caplog.text
    file.write_text(secret, encoding="ascii")
    assert work(client)
    assert receiver.held == {}


def test_tel_21_taken_out_debug_of_ones_own_stays_off_over_a_restart(
    deleting: Factory, receiver: Receiver, tmp_path: Path
) -> None:
    database = f"sqlite+aiosqlite:///{tmp_path / 'own.db'}"
    client = deleting(database_url=database)
    cid = _new_conversation(client)
    on(client, ALL)
    on(client, one(cid))
    exclude(client, cid)
    client = deleting(database_url=database)
    state = client.get(one(cid)).json()
    assert (state["active"], state["excluded"]) == (False, True)
    _say(client, cid, MARKER)
    flush(client)
    assert receiver.held and not receiver.knows(MARKER)


def test_tel_21_a_request_under_way_is_cut_off(
    deleting: Factory, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = Gate(receiver)  # type: ignore[arg-type]
    client = deleting(traces_transport=httpx.MockTransport(gate.handler))
    monkeypatch.setattr(tracing, "GATHER_SECONDS", 0)
    cid = _new_conversation(client)
    _say(client, cid, MARKER)
    client.portal.call(gate.reached.wait)  # type: ignore[union-attr]
    exclude(client, cid)
    gate.open.set()
    flush(client)
    assert receiver.held == {}


def test_tel_21_answers_from_before_cannot_be_rated_any_more(
    deleting: Factory, receiver: Receiver
) -> None:
    client = deleting()
    cid = _new_conversation(client)
    _say(client, cid)
    (answer,) = _stored(client)
    receiver.status = 0
    assert rate(client, cid, answer.id, "up") == 200
    exclude(client, cid)
    receiver.status = 200
    (shown,) = [
        m
        for m in client.get(f"/api/v1/conversations/{cid}").json()["messages"]
        if m["role"] == "assistant"
    ]
    assert (shown["rateable"], shown["rating"]) == (False, None)
    assert rate(client, cid, answer.id, "down") == 404
    client.portal.call(client.app.state.work.ratings.flush)  # type: ignore[attr-defined,union-attr]
    assert receiver.rated == []


# --- deleted in the workplace -------------------------------------------------------------------


def _one(client: TestClient, cid: str) -> None:
    assert client.delete(f"/api/v1/conversations/{cid}").status_code == 204


def _every(client: TestClient, cid: str) -> None:
    assert client.delete("/api/v1/conversations").status_code == 200


def _person(client: TestClient, cid: str) -> None:
    state = client.app.state.work  # type: ignore[attr-defined]

    async def erase() -> None:
        async with state.db.sessionmaker() as db, db.begin():
            await erase_person(db, "erika")

    client.portal.call(erase)  # type: ignore[union-attr]


def _beside(client: TestClient, cid: str) -> None:
    """A command of the core, in a process of its own."""
    _database(client, Conversation.__table__.delete().where(Conversation.id == cid))


@pytest.mark.parametrize("way", [_one, _every, _person, _beside])
@pytest.mark.parametrize("waits", [False, True])
def test_tel_21_with_a_conversation_its_traces_are_deleted(
    deleting: Factory,
    receiver: Receiver,
    fake_llm: FakeLiteLLM,
    way: Callable[[TestClient, str], None],
    waits: bool,
) -> None:
    client = deleting()
    cid = _started(client)
    _say(client, cid, MARKER)
    flush(client)
    client.post(f"/api/v1/conversations/{cid}/regenerate", json={"locale": "de"})
    if waits:
        fake_llm.queue = [DELETES]
        _say(client, cid, MARKER)
    flush(client)
    assert len(receiver.held) == 2 + waits
    way(client, cid)
    assert work(client)
    assert receiver.held == {}


@pytest.mark.parametrize("way", ["regenerate", "edit"])
def test_tel_21_answers_that_are_replaced_go_at_the_receiver_too(
    deleting: Factory, receiver: Receiver, fake_llm: FakeLiteLLM, way: str
) -> None:
    """And with them the old text of an edited message: no answer before it ever saw that text."""
    client = deleting()
    fake_llm.answer = ANSWERS
    cid = _new_conversation(client)
    _say(client, cid, "Zuvor")
    _say(client, cid, MARKER)
    _say(client, cid, "Danach")
    flush(client)
    first = str(_stored(client)[0].trace_id)
    path = f"/api/v1/conversations/{cid}"
    messages = client.get(path).json()["messages"]
    if way == "edit":
        body = {"content": "Anders", "last_message_id": messages[-1]["id"], "locale": "de"}
        client.post(f"{path}/messages/{messages[2]['id']}/edit", json=body)
    else:
        client.post(f"{path}/regenerate", json={"locale": "de"})
    work(client)
    flush(client)
    assert first in receiver.held
    assert len(receiver.held) == (2 if way == "edit" else 3)
    assert receiver.knows(MARKER) is (way == "regenerate")
    assert [open_ for open_, _ in rows(client).values()].count(True) == (2 if way == "edit" else 1)


@pytest.mark.parametrize("way", ["regenerate", "edit"])
@pytest.mark.parametrize("ends", ["deleted", "person", "taken out"])
def test_tel_21_without_debug_a_replaced_answer_keeps_its_trace_and_rating(
    deleting: Factory, receiver: Receiver, way: str, ends: str
) -> None:
    """Its trace holds measurements alone. It is still known, and goes with the conversation."""
    client = deleting(debug=False)
    cid = _new_conversation(client)
    _say(client, cid, MARKER)
    (answer,) = _stored(client)
    flush(client)
    receiver.status = 0
    assert rate(client, cid, answer.id, "down") == 200
    path = f"/api/v1/conversations/{cid}"
    question = client.get(path).json()["messages"][0]["id"]
    if way == "edit":
        body = {"content": "Anders", "last_message_id": answer.id, "locale": "de"}
        client.post(f"{path}/messages/{question}/edit", json=body)
    else:
        client.post(f"{path}/regenerate", json={"locale": "de"})
    receiver.status = 200
    assert [a.id for a in _stored(client)] != [answer.id]
    # The rating that waited still goes out: it says why the answer was replaced.
    client.portal.call(client.app.state.work.ratings.flush)  # type: ignore[attr-defined,union-attr]
    assert receiver.rated == [answer.trace_id]
    work(client)
    flush(client)
    assert answer.trace_id in receiver.held and len(receiver.held) == 2
    assert not receiver.knows(MARKER)

    if ends == "taken out":
        assert exclude(client, cid).status_code == 200
    else:
        (_person if ends == "person" else _one)(client, cid)
    work(client)
    assert receiver.held == {}


@pytest.mark.parametrize("change", ["ends", "begins"])
def test_tel_21_debug_that_changes_during_an_answer_counts_from_its_start(
    deleting: Factory, receiver: Receiver, fake_llm: FakeLiteLLM, change: str
) -> None:
    """An answer that waits for a decision while debug of all ends or begins."""
    client = deleting(debug=change == "ends")
    cid = _started(client)
    fake_llm.queue = [DELETES, TELLS]
    events = _say(client, cid, MARKER)
    if change == "ends":
        assert client.delete(CENTRAL).status_code == 200
    else:
        assert client.post(CENTRAL, json={"reason": REASON}).status_code == 200
    _decide(client, cid, events, "confirm")
    trace = str(_stored(client)[0].trace_id)
    flush(client)
    # Begun without debug it never holds content; otherwise nobody can rule that out.
    if change == "begins":
        assert not receiver.knows(MARKER)
    client.post(f"/api/v1/conversations/{cid}/regenerate", json={"locale": "de"})
    assert rows(client)[trace][0] is (change == "ends")


async def test_tel_21_while_work_db_cannot_be_asked_no_span_leaves(
    db: Database, tracer: Tracer, receiver: Receiver, caplog: pytest.LogCaptureFixture
) -> None:
    async def away(_: Any) -> set[str]:
        raise OSError("work-db")

    assert tracer.sender is not None
    tracer.sender.wanted = away
    for _ in range(3):
        trace = tracer.start()
        trace.release()
        trace.end(tracing.OK)
        await tracer.sender.flush()
    assert receiver.requests == []
    # Once per outage, not with every request.
    messages = [r.getMessage() for r in caplog.records if r.name == "work_bff.tracing"]
    assert messages == ["spans are dropped, unchecked: OSError"]


async def test_tel_21_nothing_of_an_answer_under_way_follows_the_deletion(
    db: Database, tracer: Tracer, receiver: Receiver
) -> None:
    async def wanted(ids: Any) -> set[str]:
        return await trace_deletions.wanted(db.sessionmaker, ids)

    assert tracer.sender is not None
    tracer.sender.wanted = wanted
    events = streamed(db, await prepared(db, tracer), test_traces.Hanging())
    while b"text.delta" not in await anext(events):
        pass
    async with db.sessionmaker() as session, session.begin():
        await session.execute(Conversation.__table__.delete())
    await events.aclose()  # type: ignore[attr-defined]
    await tracer.sender.flush()
    assert receiver.held == {}
    async with db.sessionmaker() as session:
        (row,) = await session.scalars(select(ConversationTrace))
        assert row.conversation_id is None


# --- twice, until it is done, over a restart ------------------------------------------------------


def test_tel_21_every_deletion_is_sent_twice_and_then_forgotten(
    deleting: Factory, receiver: Receiver, clock: Clock, tmp_path: Path
) -> None:
    database = f"sqlite+aiosqlite:///{tmp_path / 'deletions.db'}"
    client = deleting(database_url=database)
    cid = _new_conversation(client)
    _say(client, cid)
    trace = str(_stored(client)[0].trace_id)
    flush(client)
    receiver.status = 503
    _one(client, cid)
    assert work(client)
    assert rows(client) == {trace: (True, 1)}
    receiver.status = 200
    # Each time a restart lies between.
    client = deleting(database_url=database, debug=False)
    clock.now += 60
    work(client)
    assert rows(client) == {trace: (True, 2)}
    assert receiver.held == {}
    # A batch that was on its way is stored after all.
    receiver.held[trace] = MARKER
    client = deleting(database_url=database, debug=False)
    clock.now += SECOND_AFTER - 1
    work(client)
    assert receiver.deletions == [[trace]] * 2
    clock.now += 1
    receiver.status = 503
    work(client)
    assert rows(client) == {trace: (True, 2)}
    receiver.status = 200
    clock.now += 60
    work(client)
    assert (receiver.held, rows(client)) == ({}, {})
    assert receiver.deletions == [[trace]] * 4


@pytest.mark.parametrize("status", [0, 201, 400, 401, 404, 413, 500, 503])
def test_tel_21_deleting_in_the_workplace_never_depends_on_the_receiver(
    deleting: Factory,
    receiver: Receiver,
    clock: Clock,
    status: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = deleting()
    cid = _new_conversation(client)
    _say(client, cid)
    flush(client)
    trace = str(_stored(client)[0].trace_id)
    receiver.status = status
    _one(client, cid)
    for _ in range(20):
        work(client)
        clock.now += 301
    # Never forgotten, and the log says it once, never which trace.
    assert rows(client) == {trace: (True, 1)}
    messages = [r.getMessage() for r in caplog.records if r.name == "work_bff.trace_deletions"]
    expected = "1 traces cannot be deleted at the receiver; they are tried on"
    if status in (0, 401, 404):  # the receiver as a whole
        problem = f"status {status}" if status else "ConnectError"
        expected = f"traces are not deleted at the receiver: {problem}"
    assert messages == [expected]
    assert trace not in caplog.text
    receiver.status = 200
    work(client)
    assert receiver.held == {}


@pytest.mark.parametrize("answer", [400, 413, 500, 503, "slow", "breaks off"])
def test_tel_21_one_trace_that_cannot_be_deleted_does_not_hold_up_the_others(
    deleting: Factory,
    receiver: Receiver,
    clock: Clock,
    answer: int | str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    receiver.stuck_answer = answer
    client = deleting()
    for _ in range(3):
        _say(client, _new_conversation(client))
    flush(client)
    stuck = str(_stored(client)[1].trace_id)
    receiver.stuck = {stuck}
    _every(client, "")
    for _ in range(16):
        work(client)
        clock.now += 301
    assert list(receiver.held) == [stuck]
    assert rows(client) == {stuck: (True, 1)}
    counted = "1 traces cannot be deleted at the receiver; they are tried on"
    assert [r.getMessage() for r in caplog.records].count(counted) == 1
    # A new one does not wait behind it.
    cid = _new_conversation(client)
    _say(client, cid)
    flush(client)
    _one(client, cid)
    work(client)
    assert list(receiver.held) == [stuck]


def test_tel_21_the_mode_off_does_not_stop_deletions(deleting: Factory, receiver: Receiver) -> None:
    client = deleting()
    cid = _new_conversation(client)
    _say(client, cid)
    flush(client)
    switch(client, "off")
    _one(client, cid)
    work(client)
    assert receiver.held == {}


def test_tel_21_a_rating_that_waits_does_not_follow_its_conversation(
    deleting: Factory, receiver: Receiver
) -> None:
    client = deleting()
    gone, kept = _new_conversation(client), _new_conversation(client)
    _say(client, gone)
    _say(client, kept)
    first, second = _stored(client)
    receiver.status = 0
    assert rate(client, gone, first.id, "down") == rate(client, kept, second.id, "up") == 200
    _one(client, gone)
    receiver.status = 200
    client.portal.call(client.app.state.work.ratings.flush)  # type: ignore[attr-defined,union-attr]
    assert receiver.rated == [second.trace_id]


# --- without a receiver, or without the secret --------------------------------------------------


def test_tel_21_without_a_receiver_nothing_is_kept(
    mcp_client: Factory, fake_llm: FakeLiteLLM
) -> None:
    client = mcp_client()
    as_(client, "erika")
    cid = _new_conversation(client)
    fake_llm.answer = ANSWERS
    _say(client, cid)
    assert rows(client) == {}
    assert client.app.state.work.deletions is None  # type: ignore[attr-defined]
    assert exclude(client, cid).status_code == 404


@pytest.mark.parametrize("gone", ["traces_url", "deletions_secret_file"])
def test_tel_21_open_deletions_wait_for_a_receiver_that_was_removed(
    deleting: Factory,
    receiver: Receiver,
    tmp_path: Path,
    gone: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    database = f"sqlite+aiosqlite:///{tmp_path / 'removed.db'}"
    client = deleting(database_url=database)
    cid, later = _new_conversation(client), _new_conversation(client)
    _say(client, cid)
    _say(client, later)
    flush(client)
    _one(client, cid)
    caplog.clear()
    client = deleting(database_url=database, debug=False, **{gone: ""})
    # Said at the start, and what is deleted meanwhile waits too.
    assert "1 traces are still to be deleted at the receiver" in caplog.text
    _one(client, later)
    assert [open_ for open_, _ in rows(client).values()] == [True, True]
    if gone != "traces_url":
        found = client.get(TELEMETRY).json()
        assert (found["deletions_open"], found["deletions_resting"]) == (2, True)
        # Without the secret nobody is promised that what was recorded is deleted.
        assert client.get("/api/v1/debug").json()["central"]["can_exclude"] is False
    client = deleting(database_url=database, debug=False)
    work(client)
    assert receiver.held == {}


def test_tel_21_the_sign_in_is_its_own_and_never_logged(
    deleting: Factory, receiver: Receiver, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    client = deleting()
    cid = _new_conversation(client)
    _say(client, cid)
    _one(client, cid)
    file = tmp_path / "deletions-secret"
    secret = file.read_text(encoding="ascii")
    file.write_text("short", encoding="ascii")
    assert not work(client)
    assert client.get(TELEMETRY).json()["deletions_resting"] is True
    file.write_text(secret, encoding="ascii")
    assert work(client)
    token = httpx.BasicAuth("work", secret)._auth_header
    assert receiver.secrets == {token}
    assert secret not in caplog.text and token not in caplog.text
    assert "deletions_resting" not in client.get(TELEMETRY).json()


async def test_tel_21_the_background_task_looks_by_itself(
    db: Database,
    tracer: Tracer,
    receiver: Receiver,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(trace_deletions, "LOOK_SECONDS", 0.01)
    monkeypatch.setattr(trace_deletions, "FIRST_PAUSE", 0.01)
    monkeypatch.setattr(trace_deletions, "SECOND_AFTER", 0)
    await prepared(db, tracer)
    file = tmp_path / "secret"
    file.write_text("s" * 32, encoding="ascii")
    sender = DeletionSender(
        db.sessionmaker, URL, str(file), transport=httpx.MockTransport(receiver.handler)
    )
    receiver.status = 500
    sender.start()
    async with db.sessionmaker() as session, session.begin():
        await session.execute(Conversation.__table__.delete())
    for _ in range(500):
        if receiver.deletions:
            receiver.status = 200
        if not await trace_deletions.count_open(db.sessionmaker):
            break
        await asyncio.sleep(0.01)
    await sender.aclose()
    assert await trace_deletions.count_open(db.sessionmaker) == 0
    assert tracing.MAX_BATCH <= trace_deletions.MAX_IDS
