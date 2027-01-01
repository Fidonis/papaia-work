"""The notices of debug (`GET /api/v1/debug`) and what an answer needs of them: debug begins only
for an answer that was asked for from a page that showed its notice."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

import test_trace_debug_central
import test_trace_debug_own
import test_traces
from conftest import FakeLiteLLM
from test_mcp import _new_conversation, _say
from test_trace_debug_central import ADMIN, CONFIRM, DAY, REASON, WEEK, as_, four_eyes, switch
from test_trace_debug_central import PATH as CENTRAL
from test_trace_debug_own import ALL, Clock, halt_platform, off, on, one, released, sent
from test_traces import ANSWERS, DELETES, MARKER, Receiver, _decide, _started
from work_bff import trace_central, trace_debug
from work_bff.db import WebSession, utcnow
from work_bff.trace_debug import NOTICE_HEADER

issuer, qdrant, router = test_traces.issuer, test_traces.qdrant, test_traces.router
services_file, mcp_client = test_traces.services_file, test_traces.mcp_client
receiver, papaia_chat = test_traces.receiver, test_traces.papaia_chat
traced, clock = test_traces.traced, test_trace_debug_own.clock
ready = test_trace_debug_central.ready

NOTICES = "/api/v1/debug"
NONE = {
    "central": None,
    "own": None,
    # The classes of the tests: text `internal`, files and mail the highest.
    "own_readable": {
        "written": True,
        "personal": True,
        "files": False,
        "projects_with_files": False,
        "tables": False,
        "mail": False,
    },
    "can_exclude": False,
    "waiting": False,
}
Factory = Callable[..., TestClient]


def notices(client: TestClient) -> dict[str, Any]:
    response = client.get(NOTICES)
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def ask(client: TestClient) -> None:
    assert client.post(CENTRAL, json={"reason": REASON}).status_code == 200


def say(client: TestClient, cid: str, shown: str) -> None:
    """A message from a page that shows the notices `shown`."""
    path = f"/api/v1/conversations/{cid}/messages"
    response = client.post(path, json={"content": MARKER}, headers={NOTICE_HEADER: shown})
    assert "turn.finished" in response.text


def modes(client: TestClient, receiver: Receiver) -> list[str]:
    return [
        f"{s['papaia.mode']} {s.get('papaia.debug.scope', '')}".strip()
        for s in sent(client, receiver)
    ]


# --- the notice comes before the first content ------------------------------------------------


@pytest.mark.parametrize("way", ["messages", "regenerate", "edit"])
def test_tel_16_debug_of_all_begins_only_where_the_notice_was_shown(
    ready: Factory, receiver: Receiver, way: str
) -> None:
    client = ready("off")
    as_(client, "anna", ("work-user",))
    cid = _new_conversation(client)
    _say(client, cid)
    assert notices(client) == NONE
    as_(client, "erika")
    ask(client)
    sent(client, receiver)

    as_(client, "anna", ("work-user",))
    shown = notices(client)["central"]["id"]
    path = f"/api/v1/conversations/{cid}"

    def answered(value: str) -> list[str]:
        body: dict[str, Any] = {"locale": "de"}
        where = f"{path}/{way}"
        if way == "messages":
            body["content"] = MARKER
        elif way == "edit":
            messages = client.get(path).json()["messages"]
            where = f"{path}/messages/{messages[0]['id']}/edit"
            body |= {"content": MARKER, "last_message_id": messages[-1]["id"]}
        response = client.post(where, json=body, headers={NOTICE_HEADER: value})
        assert "turn.finished" in response.text
        return modes(client, receiver)

    # A page from before the release, one with the notice of another release, and one that shows it.
    assert answered("") == ["quality"] * 2
    assert answered("another-release") == ["quality"] * 2
    assert answered(f"another-release, {shown}") == ["debug central"] * 2


def test_tel_16_tel_19_debug_of_ones_own_begins_only_where_its_notice_was_shown(
    traced: Factory, fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    """Also in another window of the same person."""
    client = traced()
    fake_llm.answer = ANSWERS
    cid = _new_conversation(client)
    state = on(client, one(cid))
    say(client, cid, "")
    assert modes(client, receiver) == ["quality"] * 2
    say(client, cid, state["notice"])
    assert sent(client, receiver) == [released(state["number"])] * 2


def test_tel_16_tel_19_all_own_conversations_come_up_with_the_notice_alone(
    traced: Factory, fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = traced()
    fake_llm.answer = ANSWERS
    cid = _new_conversation(client)
    every = on(client, ALL)["notice"]
    assert notices(client)["own"]["id"] == every
    say(client, cid, "")
    assert modes(client, receiver) == ["quality"] * 2
    # The conversation has not used up its one turn under "all".
    state = client.get(one(cid)).json()
    assert (state["active"], state["number"], state["notice"]) == (True, None, every)
    say(client, cid, every)
    state = client.get(one(cid)).json()
    assert sent(client, receiver) == [released(state["number"])] * 2
    # From now on it has a notice of its own; that of "all" still counts on a page not read again.
    assert state["notice"] not in (every, None)
    for shown in (every, state["notice"]):
        say(client, cid, shown)
        assert sent(client, receiver) == [released(state["number"])] * 2


def test_tel_16_where_only_one_of_two_notices_was_shown_that_one_counts(
    ready: Factory, receiver: Receiver
) -> None:
    client = ready("off")
    ask(client)
    cid = _new_conversation(client)
    own = on(client, one(cid))["notice"]
    central = notices(client)["central"]["id"]
    for shown, mode in (
        (central, "debug central"),
        (own, "debug own"),
        (f"{central},{own}", "debug own"),
    ):
        say(client, cid, shown)
        assert modes(client, receiver) == [mode] * 2


def test_tel_16_an_answer_goes_on_after_a_decision_as_it_began(
    ready: Factory, fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = ready("off")
    ask(client)
    cid = _started(client)
    fake_llm.queue = [DELETES, ANSWERS]
    _decide(client, cid, _say(client, cid), "confirm")
    assert set(modes(client, receiver)) == {"debug central"}


# --- what the notice says, and when it goes ---------------------------------------------------


def test_tel_16_everybody_gets_the_notice_until_debug_ends(ready: Factory, clock: Clock) -> None:
    client = ready("off")
    ask(client)
    for person, roles in (("anna", ("work-user",)), ("erika", ADMIN), ("dora", CONFIRM)):
        as_(client, person, roles)
        found = notices(client)["central"]
        assert found["seconds_left"] == WEEK
        # What is recorded is readable up to this class, and taking a conversation out is not
        # possible yet.
        assert (found["max_class"], found["can_exclude"]) == ("internal", False)
    clock.now += WEEK - 5
    assert notices(client)["central"]["seconds_left"] == 5
    clock.now += 5
    assert notices(client) == NONE


@pytest.mark.parametrize("way", ["hand", "mode", "four_eyes"])
def test_tel_16_the_notice_goes_with_the_end(ready: Factory, way: str) -> None:
    client = ready("off")
    ask(client)
    assert notices(client)["central"] is not None
    if way == "hand":
        assert client.delete(CENTRAL).status_code == 200
    elif way == "mode":
        switch(client, "off")
    else:
        four_eyes(client, "on")
    assert notices(client) == NONE


def test_tel_16_the_notice_stays_while_the_platform_is_halted(
    ready: Factory, tmp_path: Any
) -> None:
    client = ready("off")
    ask(client)
    halt_platform(client, tmp_path)
    assert notices(client)["central"] is not None


def test_tel_16_a_release_kept_back_shows_no_notice_and_has_no_effect(
    ready: Factory, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = ready("off")
    assert client.get("/api/v1/me").json()["debug"] is True
    monkeypatch.setattr(trace_central, "NOTICE_SHOWN", False)
    monkeypatch.setattr(trace_debug, "NOTICE_SHOWN", False)
    assert client.get("/api/v1/me").json()["debug"] is False
    assert client.get(NOTICES).status_code == 404


def test_tel_16_without_a_receiver_there_are_no_notices(mcp_client: Factory) -> None:
    client = mcp_client()
    as_(client, "anna", ("work-user",))
    assert client.get("/api/v1/me").json()["debug"] is False
    assert client.get(NOTICES).status_code == 404


def test_tel_19_the_notice_of_all_own_conversations_is_the_persons_alone(ready: Factory) -> None:
    client = ready("off")
    on(client, ALL)
    assert notices(client)["own"]["seconds_left"] == DAY
    as_(client, "anna", ("work-user",))
    assert notices(client) == NONE
    as_(client, "erika")
    off(client, ALL)
    assert notices(client) == NONE


# --- the second person ------------------------------------------------------------------------


def test_tel_15_the_second_person_is_told_of_a_request(ready: Factory) -> None:
    client = ready("on")
    ask(client)
    for person, roles, waits in (
        ("erika", ADMIN, False),
        ("erika", (*CONFIRM, "work-admin"), False),  # never one's own
        ("anna", ("work-user",), False),
        ("dora", CONFIRM, True),
    ):
        as_(client, person, roles)
        assert notices(client) == {**NONE, "waiting": waits}
    # The way there: the page opens for that person, as the notice links it.
    assert client.get("/api/v1/me").json()["telemetry"] is True
    assert client.get("/admin/telemetry").status_code == 200
    request = client.get(CENTRAL).json()["latest"]["id"]
    assert client.post(f"{CENTRAL}/{request}/approve").status_code == 200
    assert notices(client)["waiting"] is False
    assert notices(client)["central"]["id"] == request


# --- reading them again and again ---------------------------------------------------------------


def test_reading_the_notices_does_not_keep_a_session_alive(ready: Factory) -> None:
    client = ready("off")
    sessions = client.app.state.work.db.sessionmaker  # type: ignore[attr-defined]
    before = utcnow() - timedelta(minutes=30)

    async def seen(set_to: Any = None) -> Any:
        async with sessions() as db, db.begin():
            if set_to is not None:
                await db.execute(update(WebSession).values(last_seen_at=set_to))
            return await db.scalar(select(WebSession.last_seen_at).limit(1))

    start = client.portal.call(seen, before)  # type: ignore[union-attr]
    notices(client)
    assert client.portal.call(seen) == start  # type: ignore[union-attr]
    client.cookies.clear()
    assert client.get(NOTICES).status_code == 401
