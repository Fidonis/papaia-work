"""Debug of one's own conversations (`work_bff.trace_debug`): who switches it on, for what and until
when. The clock is set by hand."""

from __future__ import annotations

import asyncio
import itertools
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from papaia_kit.halt import HaltGuard
from sqlalchemy import func, select

import test_traces
from conftest import FakeLiteLLM, audit_rows
from test_mcp import _new_conversation, _say, sign_in
from test_trace_modes import switch
from test_traces import (
    ANSWERS,
    DELETES,
    MARKER,
    SEARCHES,
    URL,
    Receiver,
    _decide,
    _started,
    assert_one_trace,
    flush,
)
from work_bff import trace_debug, tracing
from work_bff.db import TraceDebugOwn
from work_bff.erasure.person import erase_person
from work_bff.trace_debug import NOTICE_HEADER

issuer, qdrant, router = test_traces.issuer, test_traces.qdrant, test_traces.router
services_file, mcp_client = test_traces.services_file, test_traces.mcp_client
receiver, papaia_chat = test_traces.receiver, test_traces.papaia_chat
traced = test_traces.traced

ALL = "/api/v1/me/debug"
DAY = 24 * 3600
NEVER = {
    "available": True,
    "active": False,
    "notice": None,
    "expires_at": None,
    "seconds_left": None,
    "number": None,
    "ended": None,
}


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000

    def __call__(self) -> int:
        return self.now


@pytest.fixture(autouse=True)
def _notice(monkeypatch: pytest.MonkeyPatch) -> None:
    """As once the workplace has the switch and the notice."""
    monkeypatch.setattr(trace_debug, "NOTICE_SHOWN", True)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    found = Clock()
    monkeypatch.setattr(tracing, "clock", found)
    return found


def one(cid: str) -> str:
    return f"/api/v1/conversations/{cid}/debug"


def on(client: TestClient, path: str) -> dict[str, Any]:
    response = client.put(path)
    assert response.status_code == 200, response.text
    assert response.json()["active"] is True
    found: dict[str, Any] = response.json()
    return found


def off(client: TestClient, path: str) -> dict[str, Any]:
    response = client.delete(path)
    assert response.status_code == 200, response.text
    assert response.json()["active"] is False
    found: dict[str, Any] = response.json()
    return found


def debug_fields(span: dict[str, Any]) -> dict[str, Any]:
    """Without the time of a release of one's own, which `Receiver.spans` has checked."""
    found = {k: v for k, v in span["attributes"].items() if "debug" in k or k == "papaia.mode"}
    if found.get("papaia.debug.scope") == "own":
        del found["papaia.debug.expires_at"]
    return found


def sent(client: TestClient, receiver: Receiver) -> list[dict[str, Any]]:
    """The mode and the release of each span that arrived since the last call."""
    flush(client)
    spans = receiver.spans()
    receiver.requests.clear()
    return [debug_fields(s) for s in spans]


def released(number: str) -> dict[str, Any]:
    return {
        "papaia.mode": "debug",
        "papaia.debug.scope": "own",
        "papaia.debug.max_class": "personal",
        "papaia.debug.number": number,
    }


QUALITY = {"papaia.mode": "quality"}


def end_of(state: dict[str, Any]) -> int:
    """The end the person is shown."""
    return int(datetime.fromisoformat(state["expires_at"]).timestamp())


def halt_platform(client: TestClient, folder: Path) -> None:
    client.app.state.work.halt = HaltGuard(  # type: ignore[attr-defined]
        folder / "not-there", audit=lambda _row: None, writer="papaia-work"
    )


def tidy(client: TestClient) -> None:
    client.portal.call(trace_debug.tidy, client.app.state.work)  # type: ignore[attr-defined,union-attr]


def as_person(client: TestClient, sub: str) -> None:
    """Signs in somebody else, an ordinary person or an administrator."""
    state = client.app.state.work  # type: ignore[attr-defined]

    async def session() -> str:
        cookie: str = await state.sessions.create(
            sub=sub,
            name=sub,
            email=f"{sub}@example.org",
            roles=["work-user", "work-admin"],
            tokens=None,
        )
        return cookie

    client.cookies.clear()
    client.cookies.set(state.settings.session_cookie_name, client.portal.call(session))  # type: ignore[union-attr]
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]


# --- one conversation ------------------------------------------------------------------------


def test_tel_05_tel_19_only_the_chosen_conversation_from_the_switch_on(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    client = traced()
    fake_llm.answer = ANSWERS
    cid, other = _started(client), _new_conversation(client)
    assert client.get(one(cid)).json() == NEVER
    _say(client, cid)
    state = on(client, one(cid))
    assert re.fullmatch(r"[0-9]{8}", state["number"])
    assert end_of(state) == clock.now + DAY
    _say(client, cid)
    _say(client, other)
    want = released(state["number"])
    assert sent(client, receiver) == [QUALITY] * 2 + [want] * 2 + [QUALITY] * 2
    assert client.get(one(other)).json() == client.get(ALL).json() == NEVER


def test_tel_16_without_the_notice_there_is_no_debug_of_ones_own(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """No API, and no effect of what an earlier version switched on."""
    database = f"sqlite+aiosqlite:///{tmp_path / 'notice.db'}"
    client = traced(database_url=database)
    cid = _new_conversation(client)
    on(client, one(cid))
    on(client, ALL)
    monkeypatch.undo()
    assert trace_debug.NOTICE_SHOWN is False
    monkeypatch.setattr(tracing, "clock", clock)
    client = traced(database_url=database)
    fake_llm.answer = ANSWERS
    _say(client, cid, MARKER)
    assert sent(client, receiver) == [QUALITY] * 2
    for path in (ALL, one(cid)):
        for call in (client.get, client.put, client.delete):
            assert call(path).status_code == 404


def test_tel_06_tel_19_debug_names_no_person_and_no_conversation(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    client = traced()
    cid = _started(client)
    on(client, one(cid))
    fake_llm.queue = [SEARCHES, ANSWERS]
    _say(client, cid, f"{MARKER}?")
    flush(client)
    assert_one_trace(receiver.spans())
    assert len(receiver.spans()) == 4
    for word in (cid, "dev-user", "Dev User", "dev@example.org"):
        assert word.lower() not in receiver.text().lower()


def test_tel_05_debug_ends_after_24_hours_and_is_never_prolonged(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    client = traced()
    fake_llm.answer = ANSWERS
    cid = _new_conversation(client)
    state = on(client, one(cid))
    clock.now = end_of(state) - 1
    # Switching on again changes neither the end nor the number.
    assert on(client, one(cid)) == {**state, "seconds_left": 1}
    _say(client, cid)
    assert sent(client, receiver) == [released(state["number"])] * 2
    clock.now += 1
    _say(client, cid)
    assert sent(client, receiver) == [QUALITY] * 2
    # The number can still be passed on.
    assert client.get(one(cid)).json() == {
        **NEVER,
        "number": state["number"],
        "ended": "expired",
    }


def test_tel_05_tel_19_each_switch_on_draws_a_new_number(
    traced: Callable[..., TestClient],
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draws = itertools.chain([7, 7, 7, 123], itertools.repeat(99_999_999))
    monkeypatch.setattr(trace_debug.secrets, "randbelow", lambda _limit: next(draws))
    client = traced()
    cid, other = _new_conversation(client), _new_conversation(client)
    first = on(client, one(cid))["number"]
    assert off(client, one(cid)) == {**NEVER, "number": first, "ended": "off"}
    second = on(client, one(cid))["number"]
    # A number is never given twice.
    assert (first, second) == ("00000007", "00000123")
    assert on(client, one(other))["number"] == "99999999"


def test_tel_05_switching_off_counts_for_the_answer_under_way(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    """The model call was made in debug, the rest of the answer comes after its end."""
    client = traced()
    cid = _started(client)
    state = on(client, one(cid))
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    assert sent(client, receiver) == [released(state["number"])]
    off(client, one(cid))
    _decide(client, cid, events, "confirm")
    assert sent(client, receiver) == [QUALITY] * 3


@pytest.mark.parametrize("path", ["one", "all"])
def test_tel_05_an_answer_that_waited_at_the_switch_on_stays_without(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    clock: Clock,
    path: str,
) -> None:
    client = traced()
    cid = _started(client)
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    on(client, ALL if path == "all" else one(cid))
    _decide(client, cid, events, "confirm")
    assert sent(client, receiver) == [QUALITY] * 4


# --- all conversations -----------------------------------------------------------------------


def test_tel_05_tel_19_all_own_conversations_each_with_its_number(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    client = traced()
    fake_llm.answer = ANSWERS
    before = _new_conversation(client)
    every = on(client, ALL)
    assert every == {
        **NEVER,
        "active": True,
        "notice": every["notice"],
        "seconds_left": DAY,
        "expires_at": "2027-01-16T08:00:00Z",
    }
    last = clock.now + DAY
    clock.now += 60
    after = _new_conversation(client)
    # The number of a conversation is there before its first answer, if somebody asks for it.
    asked = on(client, one(after))
    _say(client, before)
    drawn = client.get(one(before)).json()
    _say(client, before)
    _say(client, after)
    assert drawn["number"] != asked["number"]
    assert sent(client, receiver) == [
        *[released(drawn["number"])] * 4,
        *[released(asked["number"])] * 2,
    ]
    assert end_of(drawn) == end_of(asked) == last
    off(client, ALL)
    _say(client, before)
    assert sent(client, receiver) == [QUALITY] * 2
    assert client.get(one(before)).json() == {
        **NEVER,
        "number": drawn["number"],
        "ended": "off",
    }


def test_tel_05_one_conversation_is_taken_out_of_all(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    client = traced()
    fake_llm.answer = ANSWERS
    first, second = _new_conversation(client), _new_conversation(client)
    on(client, ALL)
    _say(client, second)
    assert off(client, one(first)) == {**NEVER, "ended": "off"}
    off(client, one(second))
    sent(client, receiver)
    _say(client, first)
    _say(client, second)
    assert sent(client, receiver) == [QUALITY] * 4
    assert client.get(ALL).json()["active"] is True


def test_tel_06_tel_19_the_end_of_the_release_is_not_sent(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    """All conversations of a person share it, and it leads to the audit row of the switch."""
    client = traced()
    fake_llm.answer = ANSWERS
    end = end_of(on(client, ALL))
    for _ in range(2):
        _say(client, _new_conversation(client))
    flush(client)
    spans = receiver.spans()
    assert {s["attributes"]["papaia.debug.scope"] for s in spans} == {"own"}
    assert str(end) not in receiver.text()


@pytest.mark.parametrize(("ends", "shown"), [("14:20", "16:00"), ("14:00", "15:00")])
def test_tel_06_what_is_sent_comes_from_the_end_of_the_span(ends: str, shown: str) -> None:
    def at(time_of_day: str) -> int:
        return int(datetime.fromisoformat(f"2027-01-02T{time_of_day}:00+00:00").timestamp())

    release = tracing.Release("r", "own", at("14:30"), "personal", "00000001")
    assert release.fields(at(ends) * 10**9)["papaia.debug.expires_at"] == at(shown)
    later = release.fields(at("14:00") * 10**9 + 1)
    assert later["papaia.debug.expires_at"] == at("16:00")


@pytest.mark.parametrize("order", [("one", "all"), ("all", "one"), ("all",)])
def test_tel_05_switched_off_a_conversation_is_off(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    clock: Clock,
    order: tuple[str, ...],
) -> None:
    """Whatever it was switched on by, and in which order."""
    client = traced()
    fake_llm.answer = ANSWERS
    cid, other = _new_conversation(client), _new_conversation(client)
    for which in order:
        on(client, ALL if which == "all" else one(cid))
    off(client, one(cid))
    _say(client, cid)
    assert sent(client, receiver) == [QUALITY] * 2
    assert client.get(one(cid)).json()["active"] is False
    _say(client, other)
    assert {s["papaia.mode"] for s in sent(client, receiver)} == {"debug"}


def test_tel_05_it_ends_by_hand_also_while_the_platform_is_halted(
    traced: Callable[..., TestClient], clock: Clock, tmp_path: Path
) -> None:
    client = traced()
    cid = _new_conversation(client)
    on(client, one(cid))
    on(client, ALL)
    halt_platform(client, tmp_path)
    off(client, one(cid))
    off(client, ALL)
    for path in (ALL, one(cid)):
        assert client.put(path).json()["code"] == "PK-HALT-001"
    rows = [(r["operation"], r["result"]) for r in audit_rows(client) if "debug" in r["operation"]]
    assert rows[2:4] == [("set_own_debug_off", "allowed")] * 2


@pytest.mark.parametrize("path", ["/api/v1/conversations/{id}", "/api/v1/conversations"])
def test_tel_05_debug_goes_with_the_deleted_conversation(
    traced: Callable[..., TestClient], clock: Clock, path: str
) -> None:
    """At once, for an answer that is still being written."""
    client = traced()
    cid = _new_conversation(client)
    on(client, one(cid))
    releases = client.app.state.work.tracer.releases  # type: ignore[attr-defined]
    assert len(releases) == 1
    assert client.delete(path.format(id=cid)).is_success
    assert releases == {}


def test_tel_05_debug_of_a_conversation_deleted_beside_the_process_ends(
    traced: Callable[..., TestClient], clock: Clock
) -> None:
    client = traced()
    cid = _new_conversation(client)
    on(client, one(cid))
    on(client, ALL)

    async def erase() -> None:
        async with client.app.state.work.db.sessionmaker() as db, db.begin():  # type: ignore[attr-defined]
            await erase_person(db, "dev-user")

    client.portal.call(erase)  # type: ignore[union-attr]
    tidy(client)
    assert client.app.state.work.tracer.releases == {}  # type: ignore[attr-defined]


@pytest.mark.parametrize("restart", [False, True])
def test_tel_05_what_has_ended_does_not_come_back_with_the_clock(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    clock: Clock,
    tmp_path: Path,
    restart: bool,
) -> None:
    database = f"sqlite+aiosqlite:///{tmp_path / 'clock.db'}"
    client = traced(database_url=database)
    fake_llm.answer = ANSWERS
    cid = _new_conversation(client)
    on(client, one(cid))
    on(client, ALL)
    clock.now += DAY
    tidy(client)
    clock.now -= DAY
    if restart:
        client = traced(database_url=database)
    _say(client, cid)
    assert sent(client, receiver) == [QUALITY] * 2
    assert client.get(ALL).json()["active"] is client.get(one(cid)).json()["active"] is False


def test_tel_19_switching_all_off_ends_every_debug_of_the_person(
    traced: Callable[..., TestClient], clock: Clock
) -> None:
    client = traced()
    cid = _new_conversation(client)
    on(client, one(cid))
    off(client, ALL)
    assert client.get(one(cid)).json()["active"] is False


# --- whose ------------------------------------------------------------------------------------


def test_tel_19_nobody_else_can_switch_see_or_be_recorded(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    """Not even an administrator, and not over the API."""
    client = traced()
    fake_llm.answer = ANSWERS
    cid = _new_conversation(client)
    on(client, ALL)
    on(client, one(cid))

    as_person(client, "erika")
    for call in (client.get, client.put, client.delete):
        assert call(one(cid)).status_code == 404
    assert client.get(ALL).json() == NEVER
    off(client, ALL)
    _say(client, _new_conversation(client))
    assert sent(client, receiver) == [QUALITY] * 2

    sign_in(client)
    assert client.get(ALL).json()["active"] is client.get(one(cid)).json()["active"] is True
    # A body names nobody: it is not read.
    assert client.put(ALL, json={"owner": "erika", "expires_at": 1}).status_code == 200
    as_person(client, "erika")
    assert client.get(ALL).json() == NEVER
    del client.headers["X-CSRF-Token"]
    assert client.put(ALL).status_code == 409


# --- the mode of the installation ------------------------------------------------------------


def test_tel_05_off_goes_before_debug(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    client = traced()
    fake_llm.answer = ANSWERS
    cid = _new_conversation(client)
    on(client, one(cid))
    on(client, ALL)
    switch(client, "off")
    for path in (ALL, one(cid)):
        assert client.put(path).status_code == 409
        state = client.get(path).json()
        assert (state["available"], state["active"]) == (False, False)
    _say(client, cid)
    flush(client)
    assert receiver.requests == []
    # Nobody has switched it on again.
    switch(client, "quality")
    _say(client, cid)
    assert sent(client, receiver) == [QUALITY] * 2
    assert client.get(ALL).json() == {**NEVER, "ended": "off"}


def test_tel_05_without_a_receiver_there_is_no_debug(
    mcp_client: Callable[..., TestClient],
) -> None:
    client = mcp_client()
    sign_in(client)
    for path in (ALL, one(_new_conversation(client))):
        for call in (client.get, client.put, client.delete):
            assert call(path).status_code == 404


def test_tel_05_debug_outlives_a_restart_with_the_same_end(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    clock: Clock,
    tmp_path: Path,
) -> None:
    database = f"sqlite+aiosqlite:///{tmp_path / 'debug.db'}"
    client = traced(database_url=database)
    cid = _started(client)
    state = on(client, one(cid))
    want = released(state["number"])
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    sent(client, receiver)

    clock.now += 3600
    client = traced(database_url=database)
    assert client.get(one(cid)).json() == {**state, "seconds_left": DAY - 3600}
    _decide(client, cid, events, "confirm")
    assert sent(client, receiver) == [want] * 3
    clock.now += DAY
    client = traced(database_url=database)
    fake_llm.queue = [ANSWERS]
    _say(client, cid)
    assert sent(client, receiver) == [QUALITY] * 2


# --- traces of it in the workplace -----------------------------------------------------------


def _kept(client: TestClient) -> int:
    async def count() -> int:
        async with client.app.state.work.db.sessionmaker() as db:  # type: ignore[attr-defined]
            return int(await db.scalar(select(func.count()).select_from(TraceDebugOwn)) or 0)

    return client.portal.call(count)  # type: ignore[union-attr,no-any-return]


def test_tel_05_every_switch_is_one_audit_row_without_the_number(
    traced: Callable[..., TestClient], clock: Clock
) -> None:
    client = traced()
    cid = _new_conversation(client)
    number = on(client, one(cid))["number"]
    on(client, one(cid))
    off(client, one(cid))
    off(client, one(cid))
    on(client, ALL)
    off(client, ALL)
    rows = [r for r in audit_rows(client) if "own_debug" in r["operation"]]
    conversation = {"type": "conversation", "id": cid}
    setting = {"type": "setting", "id": "own_debug"}
    assert [(r["operation"], r["object_ref"]) for r in rows] == [
        ("set_own_debug_on", conversation),
        ("set_own_debug_off", conversation),
        ("set_own_debug_on", setting),
        ("set_own_debug_off", setting),
    ]
    assert number not in str(rows)


def test_tel_19_the_number_goes_with_the_conversation_the_person_and_time(
    traced: Callable[..., TestClient], clock: Clock
) -> None:
    client = traced()
    cid, other = _new_conversation(client), _new_conversation(client)
    on(client, one(cid))
    on(client, ALL)
    assert _kept(client) == 2
    client.delete(f"/api/v1/conversations/{cid}")
    assert _kept(client) == 1
    # As long as the receiver may keep content, and no longer.
    clock.now += DAY + trace_debug.KEPT_SECONDS
    tidy(client)
    assert _kept(client) == 1
    clock.now += 1
    tidy(client)
    assert _kept(client) == 0
    on(client, one(other))

    async def erase() -> None:
        async with client.app.state.work.db.sessionmaker() as db, db.begin():  # type: ignore[attr-defined]
            await erase_person(db, "dev-user")

    client.portal.call(erase)  # type: ignore[union-attr]
    assert _kept(client) == 0


def test_tel_05_two_requests_at_once_draw_one_number(
    traced: Callable[..., TestClient], clock: Clock
) -> None:
    client = traced()
    cid = _new_conversation(client)
    app = httpx.ASGITransport(client.app)

    async def five() -> list[str]:
        async with httpx.AsyncClient(
            transport=app, base_url=URL, cookies=client.cookies, headers=client.headers
        ) as http:
            answers = await asyncio.gather(*(http.put(one(cid)) for _ in range(5)))
        return [a.json()["number"] for a in answers]

    numbers = client.portal.call(five)  # type: ignore[union-attr]
    assert numbers == numbers[:1] * 5
    assert _kept(client) == 1


# --- it never holds up an answer --------------------------------------------------------------


@pytest.mark.parametrize("before", range(8))
def test_tel_07_the_last_second_of_all_does_not_stop_an_answer(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
    before: int,
) -> None:
    """It ends at any point between the looks at the clock."""
    client = traced()
    fake_llm.answer = ANSWERS
    cid = _new_conversation(client)
    on(client, ALL)
    last = clock.now + DAY
    looks = itertools.count()
    monkeypatch.setattr(tracing, "clock", lambda: last - 1 if next(looks) < before else last)
    assert _say(client, cid)[-1][0] == "turn.finished"
    flush(client)
    assert len(receiver.spans()) == 2


def test_tel_07_an_error_of_debug_does_not_stop_an_answer(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = traced()
    fake_llm.answer = ANSWERS
    cid = _new_conversation(client)
    # The page has shown the notice already.
    client.event_hooks["request"].clear()
    client.headers[NOTICE_HEADER] = on(client, one(cid))["notice"]

    async def broken(*_: Any) -> None:
        raise RuntimeError(MARKER)

    monkeypatch.setattr(trace_debug, "_find", broken)
    monkeypatch.setattr(trace_debug, "_drop_deleted", broken)
    assert _say(client, cid)[-1][0] == "turn.finished"
    assert sent(client, receiver) == [QUALITY] * 2
    assert client.delete(f"/api/v1/conversations/{cid}").status_code == 204
    assert "an answer goes without debug: RuntimeError" in caplog.text
    assert MARKER not in caplog.text


async def test_tel_05_an_outage_of_the_check_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO", "work_bff.tracing")
    rounds = iter([True, OSError(), OSError(), True, OSError(), False])

    async def once() -> bool:
        found = next(rounds)
        if isinstance(found, Exception):
            raise found
        return found

    await tracing.repeat(once, 0, "debug")
    fails, works = "debug: the check fails and is repeated: OSError", "debug: the check works again"
    assert [r.getMessage() for r in caplog.records] == [fails, works, fails, works]


def test_tel_05_without_a_receiver_the_check_ends_with_the_last_number(
    traced: Callable[..., TestClient],
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    database = f"sqlite+aiosqlite:///{tmp_path / 'gone.db'}"
    client = traced(database_url=database)
    on(client, one(_new_conversation(client)))
    client = traced(database_url=database, traces_url="")
    monkeypatch.setattr(trace_debug, "WATCH_SECONDS", 0)
    state = client.app.state.work  # type: ignore[attr-defined]

    async def goes_on_until_then() -> bool:
        watching = asyncio.create_task(trace_debug.watch(state))
        await asyncio.sleep(0.2)
        went_on = not watching.done()
        clock.now += DAY + trace_debug.KEPT_SECONDS + 1
        await asyncio.wait_for(watching, 10)
        return went_on

    assert _kept(client) == 1
    assert client.portal.call(goes_on_until_then) is True  # type: ignore[union-attr]
    assert _kept(client) == 0
