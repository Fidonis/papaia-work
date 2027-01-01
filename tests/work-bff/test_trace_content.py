"""The content of the traces of debug (`work_bff.trace_content`): which texts leave the workplace,
and which are replaced before they do. A marker stands in one text at a time and is looked for in
everything that is sent and in every log line down to DEBUG.

`Receiver.spans` checks each trace against the schema and the reference rule of the contract."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from papaia_kit.halt import HaltGuard
from sqlalchemy import delete, select, update

import test_traces
import tracecontract
from conftest import FakeLiteLLM, delta
from mailfakes import MAIL_KEY, FakeMailbox, FakeStore
from mcpfakes import FakeMcpServer, tool_call
from test_calculation_tools import CALCULATE
from test_mail_api import add_account
from test_mcp import _new_conversation, _say, approve, write_catalogue
from test_trace_debug_central import four_eyes, switch
from test_trace_debug_own import one
from test_traces import ANSWERS, DELETES, URL, USAGE, Receiver, _decide, _started, flush, transport
from test_turn_limits import ScriptedLLM
from work_bff import guard, trace_content, trace_debug, tracing
from work_bff.db import (
    Conversation,
    Database,
    Message,
    TraceDebugCentral,
    TraceDebugOwn,
)
from work_bff.engine.llm import Chunk
from work_bff.trace_content import (
    ARGUMENTS,
    INPUT,
    LIMIT,
    OUTPUT,
    RESULT,
    Content,
    ModelCall,
    Origin,
    Part,
    ToolCall,
    Transcript,
    notice,
    whole,
)
from work_bff.tracing import Outgoing, Release, Sender, Tracer

issuer, qdrant, router = test_traces.issuer, test_traces.qdrant, test_traces.router
services_file, mcp_client = test_traces.services_file, test_traces.mcp_client
receiver, papaia_chat = test_traces.receiver, test_traces.papaia_chat
traced, db = test_traces.traced, test_traces.db

MARKER = test_traces.MARKER
ALLOWED, TOO_HIGH, UNKNOWN = "personal", "confidential", "off-the-scale"
SEARCH = "qdrant__search"
Factory = Callable[..., TestClient]


@pytest.fixture(autouse=True)
def _any_route(monkeypatch: pytest.MonkeyPatch) -> None:
    """The route of the model takes every class; what nobody knows counts as the highest there."""
    monkeypatch.setattr(guard, "route_exceeded", lambda *_: None)


@pytest.fixture(autouse=True)
def logs(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


def logged(caplog: pytest.LogCaptureFixture) -> str:
    return caplog.text + "".join(repr(vars(record)) for record in caplog.records)


@pytest.fixture
def debugged(traced: Factory, fake_llm: FakeLiteLLM, qdrant: FakeMcpServer) -> Factory:
    """An installation whose logs say all they can say, and a tool server that names a class."""

    def factory(**overrides: Any) -> TestClient:
        fake_llm.answer = ANSWERS
        qdrant.result_class = qdrant.result_class or "internal"
        return traced(**{"log_level": "debug", "file_data_class": "internal", **overrides})

    return factory


def on(client: TestClient, cid: str) -> None:
    response = client.put(one(cid))
    assert response.status_code == 200, response.text


def calls(client: TestClient, receiver: Receiver) -> list[dict[str, Any]]:
    """The attributes of the calls that arrived since the last look, in order."""
    flush(client)
    spans = receiver.spans()
    receiver.requests.clear()
    return [s["attributes"] for s in spans if s["name"] != "work.turn"]


def texts(attributes: dict[str, Any], key: str) -> list[str]:
    """The texts of a field of messages, or its notice."""
    value = attributes[key]
    if value in tracecontract.DEFS["notice"]["enum"]:
        return [value]
    parts = [part for message in json.loads(value) for part in message["parts"]]
    return [p.get("content", p.get("response", p.get("arguments"))) for p in parts]


def _database(client: TestClient, statement: Any) -> None:
    async def write() -> None:
        async with client.app.state.work.db.sessionmaker() as db, db.begin():  # type: ignore[attr-defined]
            await db.execute(statement)

    client.portal.call(write)  # type: ignore[union-attr]


# --- every place a text can come from, with a class that shows, one too high and none ----------


def _question(client: TestClient, level: str, **_: Any) -> str:
    cid = _new_conversation(client)
    on(client, cid)
    _say(client, cid, f"Was ist {MARKER}?")
    return cid


def _notes(client: TestClient, level: str, **_: Any) -> str:
    """The person's own notes stand in the instructions of every step."""
    response = client.patch("/api/v1/me/settings", json={"about_me": MARKER})
    assert response.status_code == 200, response.text
    cid = _new_conversation(client)
    on(client, cid)
    _say(client, cid)
    return cid


def _project(client: TestClient, level: str, **_: Any) -> str:
    body = {"name": "Angebote", "instructions": f"Beachte {MARKER}."}
    project = client.post("/api/v1/projects", json=body).json()["id"]
    cid = str(client.post("/api/v1/conversations", json={"project": project}).json()["id"])
    on(client, cid)
    _say(client, cid)
    return cid


def _history(client: TestClient, level: str, **_: Any) -> str:
    cid = _question(client, level)
    _say(client, cid, "Und weiter?")
    return cid


def _upload(client: TestClient, cid: str) -> None:
    response = client.post(
        f"/api/v1/conversations/{cid}/files",
        content=f"Die Kennung lautet {MARKER}.".encode(),
        headers={"Content-Type": "application/octet-stream", "X-File-Name": "a.txt"},
    )
    file_id = json.loads(response.text.split("data: ")[1].split("\n")[0])["id"]
    body = {"content": "Was steht darin?", "files": [file_id], "locale": "de"}
    response = client.post(f"/api/v1/conversations/{cid}/messages", json=body)
    assert "turn.finished" in response.text, response.text


def _file(client: TestClient, level: str, **_: Any) -> str:
    cid = _new_conversation(client)
    on(client, cid)
    _upload(client, cid)
    return cid


def _file_search(client: TestClient, level: str, fake_llm: FakeLiteLLM, **_: Any) -> str:
    cid = _new_conversation(client)
    on(client, cid)
    fake_llm.queue = [[tool_call("files__search_files", {"query": "Kennung"}), "[DONE]"], ANSWERS]
    _upload(client, cid)
    assert MARKER in str(fake_llm.requests[-1]["messages"][-1])
    return cid


def _mail(client: TestClient, level: str, **_: Any) -> str:
    store = FakeStore()
    client.app.state.work.mail.mailbox_factory = lambda a, s: FakeMailbox(store)  # type: ignore[attr-defined]
    account = add_account(client, label=MARKER)["id"]
    path = f"/api/v1/mail/accounts/{account}/conversation"
    cid = str(client.post(path).json()["conversation_id"])
    on(client, cid)
    folder = base64.urlsafe_b64encode(b"INBOX").decode().rstrip("=")
    body = {"content": "Was ist neu?", "locale": "de", "mail": {"folder_id": folder}}
    response = client.post(f"/api/v1/conversations/{cid}/messages", json=body)
    assert response.status_code == 200, response.text
    return cid


def _argument(
    client: TestClient, level: str, fake_llm: FakeLiteLLM, qdrant: FakeMcpServer, **_: Any
) -> str:
    """The model writes it: it has the class of what the model saw."""
    cid = _started(client)
    on(client, cid)
    qdrant.result_class = level
    fake_llm.queue = [
        [tool_call(SEARCH, {"q": "x"}), USAGE, "[DONE]"],
        [tool_call(SEARCH, {"q": MARKER}, "call_2"), USAGE, "[DONE]"],
        ANSWERS,
    ]
    _say(client, cid)
    return cid


def _result(
    client: TestClient, level: str, fake_llm: FakeLiteLLM, qdrant: FakeMcpServer, **_: Any
) -> str:
    cid = _started(client)
    on(client, cid)
    qdrant.result_text, qdrant.result_class = MARKER, level
    fake_llm.queue = [[tool_call(SEARCH, {"q": "x"}), USAGE, "[DONE]"], ANSWERS]
    _say(client, cid)
    assert MARKER in str(fake_llm.requests[-1]["messages"][-1])
    return cid


def _tool_error(client: TestClient, level: str, qdrant: FakeMcpServer, **given: Any) -> str:
    qdrant.is_error = True
    return _result(client, level, qdrant=qdrant, **given)


SOURCES: dict[str, Callable[..., str]] = {
    "question": _question,
    "system prompt": _notes,
    "project": _project,
    "history": _history,
    "file": _file,
    "file search": _file_search,
    "mail": _mail,
    "tool argument": _argument,
    "tool result": _result,
    "tool error": _tool_error,
}


@pytest.mark.parametrize("level", [ALLOWED, TOO_HIGH, UNKNOWN])
@pytest.mark.parametrize("source", list(SOURCES))
def test_tel_05_tel_20_a_text_shows_up_to_the_class_of_the_release(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
    logs: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    level: str,
) -> None:
    files = source in ("file", "file search")
    settings: dict[str, Any] = {"file_search": "on"} if source == "file search" else {}
    if files:
        settings["file_data_class"] = level
    elif source == "mail":
        settings |= {"mail_data_class": level, "mail_credentials_key": MAIL_KEY}
    elif not source.startswith("tool"):
        settings["text_data_class"] = level
    client = debugged(**settings)
    SOURCES[source](client, level, fake_llm=fake_llm, qdrant=qdrant)
    flush(client)

    assert receiver.spans()
    assert MARKER in json.dumps(fake_llm.requests), "the model got it"
    text = receiver.text()
    assert (MARKER in text) == (level == ALLOWED)
    if level != ALLOWED:
        # The instructions of a step have its class, which is the highest where a part is unknown.
        hidden = [TOO_HIGH] if level == TOO_HIGH else [None, "professional_secret"]
        assert any(notice(h) in text for h in hidden)
        assert '"data_class"' in text
    assert MARKER not in logged(logs)


@pytest.mark.parametrize("level", [ALLOWED, TOO_HIGH, UNKNOWN])
@pytest.mark.parametrize("failure", ["refused", "in the stream", "of a tool server"])
def test_tel_05_the_words_of_an_error_go_nowhere(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
    logs: pytest.LogCaptureFixture,
    failure: str,
    level: str,
) -> None:
    """A service may repeat in them what it was sent."""
    client = debugged(text_data_class=level)
    cid = _started(client)
    on(client, cid)
    error = {"message": f"cannot read {MARKER}", "code": -32000}
    if failure == "refused":
        fake_llm.status = 500
        handler = fake_llm.handler

        def refuse(request: httpx.Request) -> httpx.Response:
            answer = handler(request)
            return httpx.Response(500, json={"error": error}) if answer.is_error else answer

        client.app.state.work.llm._http._transport = httpx.MockTransport(refuse)  # type: ignore[attr-defined]
    elif failure == "in the stream":
        fake_llm.answer = [{"error": error}]
    else:
        qdrant.call_error = error
        fake_llm.queue = [[tool_call(SEARCH, {"q": "x"}), "[DONE]"], ANSWERS]
    _say(client, cid)
    flush(client)
    assert receiver.spans()
    assert MARKER not in receiver.text()
    assert MARKER not in logged(logs)


@pytest.mark.parametrize("level", [ALLOWED, TOO_HIGH, UNKNOWN])
def test_tel_06_a_title_is_never_sent(
    debugged: Factory, receiver: Receiver, logs: pytest.LogCaptureFixture, level: str
) -> None:
    client = debugged(text_data_class=level)
    cid = _new_conversation(client)
    client.patch(f"/api/v1/conversations/{cid}", json={"title": MARKER})
    on(client, cid)
    _say(client, cid)
    flush(client)
    assert receiver.spans()
    assert MARKER not in receiver.text() + logged(logs)


@pytest.mark.parametrize("level", ["internal", TOO_HIGH])
def test_tel_18_an_answer_with_the_memory_is_unknown_and_stays_so(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
    logs: pytest.LogCaptureFixture,
    tmp_path: Path,
    level: str,
) -> None:
    """The gateway adds the entries and does not say so: only what the model repeats of them can be
    seen here, in its answer, in the arguments of a tool and in what the tool makes of them."""
    key = tmp_path / "memory-key"
    key.write_text("5e" * 32, encoding="ascii")
    client = debugged(text_data_class=level, memory_key_file=str(key))
    cid = _started(client)
    on(client, cid)
    repeats = [delta(f"Sie mögen {MARKER}."), USAGE, "[DONE]"]
    qdrant.result_text, qdrant.result_class = f"nothing for {MARKER}", "public"
    fake_llm.queue = [[tool_call(SEARCH, {"q": MARKER}), USAGE, "[DONE]"], repeats, repeats]
    _say(client, cid)
    assert "x-papaia-person-token" in fake_llm.headers[-1]
    first = calls(client, receiver)
    assert [a[ARGUMENTS] for a in first if ARGUMENTS in a] == [notice(None)]
    # Switched off afterwards, the earlier answer is still in the history.
    client.patch(f"/api/v1/conversations/{cid}", json={"memory": False})
    _say(client, cid, "Und weiter?")
    assert "x-papaia-person-token" not in fake_llm.headers[-1]
    second = calls(client, receiver)
    for attributes in (*first, *second):
        assert MARKER not in json.dumps(attributes)
        if OUTPUT in attributes:
            assert attributes[OUTPUT] == notice(None)
    assert MARKER not in logged(logs)

    # Without the memory from the start, the class is known and the answer shows.
    cid = _new_conversation(client)
    client.patch(f"/api/v1/conversations/{cid}", json={"memory": False})
    on(client, cid)
    fake_llm.queue = [[delta("Guten Tag."), "[DONE]"]]
    _say(client, cid)
    (only,) = calls(client, receiver)
    assert ("Guten Tag." in only[OUTPUT]) == (level == "internal")


# --- what the model repeats --------------------------------------------------------------------


@pytest.mark.parametrize(("level", "named"), [(TOO_HIGH, TOO_HIGH), (UNKNOWN, None)])
def test_tel_20_the_model_repeats_a_result_that_is_hidden(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
    logs: pytest.LogCaptureFixture,
    level: str,
    named: str | None,
) -> None:
    """In the same answer, in the arguments of its next tool, and in the next answer."""
    client = debugged()
    cid = _started(client)
    on(client, cid)
    qdrant.result_text, qdrant.result_class = f"Gehalt {MARKER}", level
    repeats = [delta(f"Es sind {MARKER}."), USAGE, "[DONE]"]
    again = [tool_call(SEARCH, {"q": MARKER}, "call_2"), USAGE, "[DONE]"]
    fake_llm.queue = [
        [tool_call(SEARCH, {"q": "Gehalt"}), USAGE, "[DONE]"],
        *([] if level == TOO_HIGH else [again]),
        repeats,
    ]
    _say(client, cid, "Wie hoch ist das Gehalt?")
    first = calls(client, receiver)
    qdrant.result_text, qdrant.result_class = MARKER, "public"
    fake_llm.queue = [repeats]
    _say(client, cid, "Noch einmal bitte")
    second = calls(client, receiver)
    for attributes in (*first, *second):
        assert MARKER not in json.dumps(attributes)
    assert MARKER not in logged(logs)

    # The first call saw nothing of it and shows; the question stays visible beside the rest.
    assert json.loads(first[1][ARGUMENTS]) == {"q": "Gehalt"}
    assert first[1][RESULT] == notice(named)
    assert first[1]["papaia.data_class"] == "internal"
    for attributes in (first[-1], second[-1]):
        assert attributes[OUTPUT] == notice(named)
        assert attributes["papaia.redaction.reason"] == "data_class"
        assert attributes["papaia.data_class"] == "internal"
        assert "Wie hoch ist das Gehalt?" in texts(attributes, INPUT)


def test_tel_20_a_tool_of_a_low_class_does_not_wash_what_it_was_given(
    debugged: Factory, fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    """The calculation tools say `public` of what they return, whatever they got."""
    client = debugged(calculation_tools="on", text_data_class=TOO_HIGH)
    cid = _new_conversation(client)
    on(client, cid)
    fake_llm.queue = [
        [tool_call(CALCULATE, {"expression": "77310+1"}), "[DONE]"],
        ANSWERS,
    ]
    _say(client, cid)
    offered = [t["function"]["name"] for t in fake_llm.requests[0].get("tools", [])]
    for attributes in calls(client, receiver):
        assert "77311" not in json.dumps(attributes), offered
        assert "77310" not in json.dumps(attributes), offered


def test_tel_20_what_a_step_waited_with_keeps_its_class(
    debugged: Factory, fake_llm: FakeLiteLLM, qdrant: FakeMcpServer, receiver: Receiver
) -> None:
    """A result above the limit, then a write that waits for the person, in one answer."""
    client = debugged()
    cid = _started(client)
    on(client, cid)
    qdrant.result_text, qdrant.result_class = MARKER, "employee"
    write = tool_call("qdrant__delete_collection", {"q": MARKER}, "call_2")
    fake_llm.queue = [
        [tool_call(SEARCH, {"q": "x"}), USAGE, "[DONE]"],
        [write, USAGE, "[DONE]"],
        [delta(MARKER), USAGE, "[DONE]"],
    ]
    events = _say(client, cid, "Lösche es")
    before = calls(client, receiver)
    _decide(client, cid, events, "confirm")
    after = calls(client, receiver)
    assert (len(before), len(after)) == (3, 2)
    assert MARKER not in json.dumps([before, after])
    # Without the write: the step went on with all it had, and says so.
    assert "origins" not in json.dumps(fake_llm.requests)
    assert "Lösche es" in texts(after[-1], INPUT)
    assert after[0][ARGUMENTS] == after[-1][OUTPUT] == notice("employee")


@pytest.mark.parametrize("decision", ["confirm", "decline"])
def test_tel_05_a_decided_write_shows_arguments_without_the_key(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
    decision: str,
) -> None:
    """The workplace sets the key of a write itself: the id of a row of work-db."""
    text = {"type": "string"}
    schema = {"type": "object", "properties": {"q": text, "idempotency_key": text}}
    next(t for t in qdrant.tools if t["name"] == "delete_collection")["inputSchema"] = schema
    client = debugged()
    cid = _started(client)
    on(client, cid)
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    _decide(client, cid, events, decision)
    key = dict(events)["confirm.requested"]["id"]
    if decision == "confirm":
        assert qdrant.calls[-1][1] == {"q": MARKER, "idempotency_key": key}
    flush(client)
    assert key not in receiver.text() and "idempotency_key" not in receiver.text()
    chat, tool, last = calls(client, receiver)
    assert MARKER in chat[OUTPUT]
    assert json.loads(tool[ARGUMENTS]) == {"q": MARKER}
    assert (RESULT in tool) == (decision == "confirm")
    assert texts(last, OUTPUT) == ["Fertig."]


# --- before the release, after it, and while it ends -------------------------------------------


def test_tel_05_texts_from_before_the_release_are_replaced(
    debugged: Factory, fake_llm: FakeLiteLLM, qdrant: FakeMcpServer, receiver: Receiver
) -> None:
    client = debugged()
    cid = _started(client)
    qdrant.result_text = f"Ergebnis {MARKER}"
    fake_llm.queue = [
        [tool_call(SEARCH, {"q": MARKER}), USAGE, "[DONE]"],
        [delta(f"Antwort {MARKER}"), USAGE, "[DONE]"],
        [delta("Neu."), USAGE, "[DONE]"],
    ]
    _say(client, cid, f"Frage {MARKER}")
    calls(client, receiver)
    on(client, cid)
    _say(client, cid, "Neue Frage")
    assert MARKER in json.dumps(fake_llm.requests[-1])
    (chat,) = calls(client, receiver)
    assert MARKER not in json.dumps(chat)
    assert chat["papaia.redaction.reason"] == "no_release"
    assert texts(chat, INPUT)[-1] == "Neue Frage"
    assert texts(chat, OUTPUT) == ["Neu."]
    # Answered again under debug, the question from before stays hidden.
    client.post(f"/api/v1/conversations/{cid}/regenerate", json={"locale": "de"})
    calls(client, receiver)
    other = _new_conversation(client)
    _say(client, other, MARKER)
    on(client, other)
    calls(client, receiver)
    client.post(f"/api/v1/conversations/{other}/regenerate", json={"locale": "de"})
    (chat,) = calls(client, receiver)
    assert MARKER not in json.dumps(chat)


def test_tel_05_an_edited_message_shows_but_not_its_earlier_files(
    debugged: Factory, receiver: Receiver
) -> None:
    client = debugged()
    cid = _new_conversation(client)
    _upload(client, cid)
    calls(client, receiver)
    on(client, cid)
    messages = client.get(f"/api/v1/conversations/{cid}").json()["messages"]
    body = {"content": "Neu gefragt", "last_message_id": messages[-1]["id"], "locale": "de"}
    path = f"/api/v1/conversations/{cid}/messages/{messages[0]['id']}/edit"
    assert client.post(path, json=body).status_code == 200
    (chat,) = calls(client, receiver)
    assert MARKER not in json.dumps(chat)
    assert "Neu gefragt" in texts(chat, INPUT)


class Gate:
    """A receiver that does not answer until it is told to."""

    def __init__(self, receiver: Receiver) -> None:
        self.receiver = receiver
        self.reached = asyncio.Event()
        self.open = asyncio.Event()

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.reached.set()
        await self.open.wait()
        return self.receiver.handler(request)


def _ends(client: TestClient, cid: str, how: str, monkeypatch: pytest.MonkeyPatch) -> str:
    """Ends debug in one of its ways; returns the reason the trace then names."""
    state = client.app.state.work  # type: ignore[attr-defined]
    if how == "expired":
        late = int(time.time()) + trace_debug.LASTS_SECONDS + 1
        monkeypatch.setattr(tracing, "clock", lambda: late)
    elif how == "switched off":
        assert client.delete(one(cid)).status_code == 200
    elif how == "halted":
        state.halt = HaltGuard(Path("/not-there"), audit=lambda _: None, writer="papaia-work")
        return "halted"
    elif how == "halt unreadable":
        state.halt = None
        return "halted"
    elif how == "deleted":
        assert client.delete(f"/api/v1/conversations/{cid}").status_code == 204
        return "excluded"
    elif how == "deleted beside the process":
        _database(client, delete(Conversation).where(Conversation.id == cid))
        return "excluded"
    elif how == "ended beside the process":
        now = tracing.moment()
        _database(client, update(TraceDebugOwn).values(ended_at=now))
        _database(client, update(TraceDebugCentral).values(ended_at=now))
    elif how == "work-db away":

        async def away(*_: Any) -> Any:
            raise OSError(MARKER)

        monkeypatch.setattr(state.tracer, "kept", away)
    return "no_release"


WAYS = [
    "expired",
    "switched off",
    "halted",
    "halt unreadable",
    "deleted",
    "deleted beside the process",
    "ended beside the process",
    "work-db away",
]


@pytest.mark.parametrize("how", WAYS)
def test_tel_05_content_that_waits_is_judged_again_right_before_it_is_sent(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    logs: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    monkeypatch.setattr(tracing, "GATHER_SECONDS", 3600)
    client = debugged()
    cid = _started(client)
    on(client, cid)
    fake_llm.queue = [[tool_call(SEARCH, {"q": MARKER}), USAGE, "[DONE]"], ANSWERS]
    _say(client, cid, MARKER)
    assert receiver.requests == []
    reason = _ends(client, cid, how, monkeypatch)
    found = calls(client, receiver)
    # Of a deleted conversation nothing leaves any more, not even the measurements.
    assert len(found) == (0 if how.startswith("deleted") else 3)
    for attributes in found:
        assert attributes["papaia.redaction.reason"] == reason
        fields = [attributes[f] for f in tracecontract.CONTENT_FIELDS if f in attributes]
        assert set(fields) == {notice("internal")}
    assert MARKER not in logged(logs)


@pytest.mark.parametrize("how", ["switched off", "deleted"])
def test_tel_05_ending_debug_takes_the_content_out_of_the_queue(
    debugged: Factory, receiver: Receiver, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    monkeypatch.setattr(tracing, "GATHER_SECONDS", 3600)
    client = debugged()
    cid, other = _new_conversation(client), _new_conversation(client)
    for conversation in (cid, other):
        on(client, conversation)
        _say(client, conversation, f"{MARKER} {conversation[:8]}")
    _ends(client, cid, how, monkeypatch)
    queue = client.app.state.work.tracer.sender._queue  # type: ignore[attr-defined]
    waiting = "".join(json.dumps(item.wire()) for item in queue)
    assert cid[:8] not in waiting and other[:8] in waiting


@pytest.mark.parametrize("how", ["switched off", "deleted"])
def test_tel_05_ending_debug_cuts_off_a_request_under_way(
    debugged: Factory, receiver: Receiver, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    monkeypatch.setattr(tracing, "GATHER_SECONDS", 0)
    gate = Gate(receiver)
    client = debugged(traces_transport=httpx.MockTransport(gate.handler))
    cid = _new_conversation(client)
    on(client, cid)
    _say(client, cid, MARKER)
    client.portal.call(gate.reached.wait)  # type: ignore[union-attr]
    _ends(client, cid, how, monkeypatch)
    gate.open.set()
    flush(client)
    assert MARKER not in receiver.text()


def test_tel_05_an_answer_that_waits_is_replaced_while_the_platform_is_halted(
    debugged: Factory, fake_llm: FakeLiteLLM, receiver: Receiver, tmp_path: Path
) -> None:
    client = debugged()
    cid = _started(client)
    on(client, cid)
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    calls(client, receiver)
    state = client.app.state.work  # type: ignore[attr-defined]
    guard = HaltGuard(tmp_path / "not-there", audit=lambda _: None, writer="papaia-work")
    state.halt = guard
    _decide(client, cid, events, "decline")
    (tool,) = calls(client, receiver)
    assert tool["papaia.redaction.reason"] == "halted"
    assert tool[ARGUMENTS] == notice("internal")


def test_tel_10_switched_off_for_all_nothing_leaves(
    debugged: Factory, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tracing, "GATHER_SECONDS", 3600)
    client = debugged()
    cid = _new_conversation(client)
    on(client, cid)
    _say(client, cid, MARKER)
    switch(client, "off")
    flush(client)
    assert receiver.requests == []


# --- debug of all conversations ----------------------------------------------------------------


def release_all(client: TestClient) -> None:
    four_eyes(client, "off")
    response = client.post("/api/v1/admin/telemetry/debug", json={"reason": "Fehler"})
    assert response.status_code == 200, response.text
    assert response.json()["latest"]["expires_at"]


@pytest.mark.parametrize("limit", ["internal", "personal"])
@pytest.mark.parametrize("level", ["internal", "personal", "employee"])
def test_tel_05_tel_20_debug_of_all_shows_personal_data_by_setting_alone(
    debugged: Factory, receiver: Receiver, limit: str, level: str
) -> None:
    receiver.central_max_class = limit
    client = debugged(text_data_class=level, traces_central_max_class=limit)
    release_all(client)
    _say(client, _new_conversation(client), MARKER)
    (chat,) = calls(client, receiver)
    assert chat["papaia.debug.max_class"] == limit
    shown = level == "internal" or level == limit
    assert (MARKER in json.dumps(chat)) == shown


def test_tel_05_the_limit_of_a_release_of_all_is_never_raised(
    debugged: Factory, receiver: Receiver, tmp_path: Path
) -> None:
    """A change of the setting counts for the next release; a lower one at once."""
    receiver.central_max_class = "personal"
    database = f"sqlite+aiosqlite:///{tmp_path / 'limit.db'}"

    def limit(setting: str, *, anew: bool = False) -> str:
        client = debugged(database_url=database, traces_central_max_class=setting)
        if anew:
            client.delete("/api/v1/admin/telemetry/debug")
            release_all(client)
        _say(client, _new_conversation(client))
        (chat,) = calls(client, receiver)
        return str(chat["papaia.debug.max_class"])

    assert limit("internal", anew=True) == "internal"
    assert limit("personal") == "internal"
    assert limit("personal", anew=True) == "personal"
    assert limit("internal") == "internal"


@pytest.mark.parametrize("value", ["", "internal", "personal", "confidential", "Personal"])
def test_tel_05_any_other_limit_of_debug_of_all_is_internal_and_logged(
    debugged: Factory, receiver: Receiver, logs: pytest.LogCaptureFixture, value: str
) -> None:
    receiver.central_max_class = "personal"
    client = debugged(traces_central_max_class=value)
    release_all(client)
    _say(client, _new_conversation(client))
    (chat,) = calls(client, receiver)
    assert chat["papaia.debug.max_class"] == ("personal" if value == "personal" else "internal")
    wrong = value in ("confidential", "Personal")
    assert ("WORK_TRACES_CENTRAL_MAX_CLASS" in logs.text) == wrong


def _preset(client: TestClient, *tools: str) -> str:
    body = {
        "language": "de",
        "title": "Mein Angebot",
        "description": "Schreibt Angebote",
        "instructions": f"Beachte {MARKER}.",
        "tools": list(tools),
        "model": None,
        "examples": [],
    }
    created = client.post("/api/v1/own-presets", json=body)
    assert created.status_code == 201, created.text
    started = client.post("/api/v1/conversations", json={"preset": created.json()["id"]})
    assert started.status_code == 201, started.text
    return str(started.json()["id"])


def _own_settings(client: TestClient, field: str) -> str:
    response = client.patch("/api/v1/me/settings", json={field: MARKER})
    assert response.status_code == 200, response.text
    return _new_conversation(client)


def _own_project(client: TestClient, field: str) -> str:
    body = {"name": "Angebote", "instructions": "Kurz.", field: MARKER}
    project = client.post("/api/v1/projects", json=body)
    assert project.status_code == 201, project.text
    started = client.post("/api/v1/conversations", json={"project": project.json()["id"]})
    return str(started.json()["id"])


PARTS: dict[str, Callable[[TestClient], str]] = {
    "about me": lambda client: _own_settings(client, "about_me"),
    "answer style": lambda client: _own_settings(client, "answer_style"),
    "own template": _preset,
    "project name": lambda client: _own_project(client, "name"),
    "project instructions": lambda client: _own_project(client, "instructions"),
    "mail": lambda client: _mail(client, "internal"),
    "operator": _new_conversation,
}


@pytest.mark.parametrize("part", list(PARTS))
def test_tel_06_tel_20_debug_of_all_shows_of_the_instructions_what_the_organisation_wrote(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    monkeypatch: pytest.MonkeyPatch,
    part: str,
) -> None:
    """What a person wrote about themselves or for their own work is personal there, and so is the
    answer that saw it. The model gateway is asked with the same class as ever."""
    settings: dict[str, Any] = {"mail_credentials_key": MAIL_KEY, "mail_data_class": "internal"}
    if part == "operator":
        settings["system_prompt"] = f"Sie helfen bei {MARKER}."
    client = debugged(**settings)
    monkeypatch.setattr(trace_debug, "NOTICE_SHOWN", part == "mail")
    cid = PARTS[part](client) if part != "mail" else ""
    release_all(client)
    if part == "mail":
        monkeypatch.setattr(sys.modules[__name__], "on", lambda *_: None)
        _mail(client, "internal")
    else:
        _say(client, cid, "Wie geht das?")
    assert MARKER in fake_llm.requests[-1]["messages"][0]["content"]
    assert fake_llm.classes == ["internal"]
    (chat,) = calls(client, receiver)
    operator = part == "operator"
    assert (MARKER in json.dumps(chat)) == operator
    assert texts(chat, OUTPUT) == ["Fertig."] if operator else [notice("personal")]
    # The rules and the question are internal and show in any case.
    assert "Heute ist" in chat[INPUT] or operator
    assert texts(chat, INPUT)[-1] in ("Wie geht das?", "Was ist neu?")
    assert chat["papaia.data_class"] == "internal"


def test_tel_20_instructions_that_changed_while_a_step_waited_are_hidden(
    debugged: Factory, fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    """A deleted template is taken out of the kept instructions: the parts are then not where they
    were, and none is taken for another."""
    client = debugged()
    approve(client, "qdrant", ["search", "delete_collection"], default_on=True)
    response = client.patch("/api/v1/me/settings", json={"about_me": "Kennwort Nordwind"})
    assert response.status_code == 200, response.text
    cid = _preset(client, "qdrant")
    release_all(client)
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    calls(client, receiver)
    own = client.get("/api/v1/own-presets").json()
    (kept,) = own["items"] if isinstance(own, dict) else own
    assert client.delete(f"/api/v1/own-presets/{kept['id']}").is_success
    _decide(client, cid, events, "decline")
    last = calls(client, receiver)[-1]
    assert "Kennwort Nordwind" in fake_llm.requests[-1]["messages"][0]["content"]
    assert MARKER not in fake_llm.requests[-1]["messages"][0]["content"]
    assert "Nordwind" not in json.dumps(last)
    assert texts(last, INPUT)[0] == notice(None)


@pytest.mark.parametrize("change", ["four eyes", "unreadable", "deleted", "ended"])
def test_tel_05_tel_15_what_ends_debug_of_all_counts_at_once(
    debugged: Factory,
    receiver: Receiver,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """The setting of the platform is read anew before content is sent, not within 30 seconds; a
    release of all outlives the conversations, whose content does not."""
    monkeypatch.setattr(tracing, "GATHER_SECONDS", 3600)
    client = debugged()
    release_all(client)
    cid = _new_conversation(client)
    _say(client, cid, MARKER)
    path = Path(client.app.state.work.settings.mcp_directory_file)  # type: ignore[attr-defined]
    reason = "no_release"
    if change == "four eyes":
        document = json.loads(path.read_text(encoding="utf-8"))
        write_catalogue(path, {**document, "approvals": {"four_eyes": "on"}})
    elif change == "unreadable":
        path.write_text("{", encoding="utf-8")
    elif change == "ended":
        assert client.delete("/api/v1/admin/telemetry/debug").status_code == 200
    else:
        _ends(client, cid, "deleted", monkeypatch)
        assert calls(client, receiver) == []
        return
    (chat,) = calls(client, receiver)
    assert MARKER not in json.dumps(chat)
    assert chat["papaia.redaction.reason"] == reason


# --- what people are told ------------------------------------------------------------------------


LEVELS = ["internal", "personal", "confidential"]


@pytest.mark.parametrize("files", LEVELS)
@pytest.mark.parametrize("text", LEVELS)
def test_tel_16_the_notice_names_what_is_redacted_in_this_installation(
    traced: Factory,
    receiver: Receiver,
    fake_llm: FakeLiteLLM,
    tmp_path: Path,
    text: str,
    files: str,
) -> None:
    """What the API says of each source is what arrives of it, for every class below, at and above
    the two limits. Mail goes through the same classes here as files."""
    fake_llm.answer = ANSWERS

    def conversation(client: TestClient, source: str) -> str:
        """A conversation whose first message brings the marker in with this source."""
        if source == "tables":
            table = f"Name;Umsatz\n{MARKER};1\n".encode()
            made = client.post(
                "/api/v1/analyses",
                params={"filename": "a.csv"},
                content=table,
                headers={"Content-Type": "text/csv"},
            )
            return str(made.json()["conversation_id"])
        if source == "mail":
            store = FakeStore()
            client.app.state.work.mail.mailbox_factory = lambda a, s: FakeMailbox(store)  # type: ignore[attr-defined]
            account = add_account(client, label=MARKER)["id"]
            made = client.post(f"/api/v1/mail/accounts/{account}/conversation")
            return str(made.json()["conversation_id"])
        if source != "projects_with_files":
            return _new_conversation(client)
        body = {"name": "Angebote", "instructions": MARKER}
        project = client.post("/api/v1/projects", json=body).json()["id"]
        client.post(
            f"/api/v1/projects/{project}/files",
            content=b"Text",
            headers={"Content-Type": "application/octet-stream", "X-File-Name": "a.txt"},
        )
        return str(client.post("/api/v1/conversations", json={"project": project}).json()["id"])

    def arrives(client: TestClient, source: str, own: bool) -> bool:
        receiver.requests.clear()
        about = MARKER if source == "personal" else ""
        client.patch("/api/v1/me/settings", json={"about_me": about})
        cid = conversation(client, source)
        if own:
            on(client, cid)
        if source == "files":
            _upload(client, cid)
        elif source == "mail":
            folder = base64.urlsafe_b64encode(b"INBOX").decode().rstrip("=")
            body = {"content": "Hallo", "locale": "de", "mail": {"folder_id": folder}}
            client.post(f"/api/v1/conversations/{cid}/messages", json=body)
        else:
            _say(client, cid, MARKER if source == "written" else "Hallo")
        assert MARKER in str(fake_llm.requests[-1]["messages"]), source
        flush(client)
        return MARKER in receiver.text()

    for limit, own in (("internal", False), ("personal", False), ("internal", True)):
        client = traced(
            database_url=f"sqlite+aiosqlite:///{tmp_path / f'{limit}-{own}.db'}",
            traces_central_max_class=limit,
            text_data_class=text,
            file_data_class=files,
            mail_data_class=files,
            mail_credentials_key=MAIL_KEY,
        )
        if not own:
            release_all(client)
        found = client.get("/api/v1/debug").json()
        readable = found["own_readable"] if own else found["central"]["readable"]
        if not own:
            shown = client.get("/api/v1/admin/telemetry/debug").json()["readable"]
            assert shown == readable
        arrived = {source: arrives(client, source, own) for source in readable}
        assert arrived == readable, (limit, own)


# --- the choice of tool servers ----------------------------------------------------------------


def test_tel_05_the_choice_of_tool_servers_shows_the_new_question_alone(
    debugged: Factory, fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = debugged()
    approve(client, "qdrant", ["search"])
    cid = str(client.post("/api/v1/conversations", json={"auto_tools": True}).json()["id"])
    _say(client, cid, f"Frage {MARKER}")
    on(client, cid)
    calls(client, receiver)
    _say(client, cid, "Zweite Frage")
    choice, _ = calls(client, receiver)
    assert len(fake_llm.choices) == 2
    assert MARKER not in json.dumps(choice)
    assert texts(choice, INPUT)[1:] == [notice("internal"), "Zweite Frage"]
    assert texts(choice, OUTPUT) == ["[]"]


# --- single spans ------------------------------------------------------------------------------

OWN = Release("r", "own", 2**40, "personal", "00000001")


def asked(*messages: tuple[str, str], text: str = "Ja.", data_class: str = "internal") -> ModelCall:
    got = Transcript([], [], "r")
    for role, content in messages:
        got.add({"role": role, "content": content}, data_class)
    return ModelCall(got, got.seen(), text=[text])


def content_of(source: ModelCall | ToolCall, release: Release = OWN) -> Content:
    found = source.content(release)
    assert found is not None
    return found


def test_tel_20_the_notice_is_that_of_the_contract() -> None:
    words = tracecontract.CONTENT["notice"]["de"]
    assert words["text"] == trace_content.NOTICE
    assert words["levels"] == trace_content.LEVELS
    assert tracecontract.CONTENT_FIELDS == [INPUT, OUTPUT, ARGUMENTS, RESULT]


@pytest.mark.parametrize("size", [1_000, LIMIT, 3 * LIMIT])
@pytest.mark.parametrize("letter", ["ä ", "😀 ", '"\n', "👩🏽‍💻 "])
def test_tel_05_long_texts_are_cut_within_the_limit_and_between_characters(
    size: int, letter: str
) -> None:
    long = (letter * size)[:size]
    source = asked(("system", "kurz"), ("user", long), ("user", "zuletzt"), text=long)
    fields = content_of(source).fields
    for key in (INPUT, OUTPUT):
        assert len(fields[key]) <= LIMIT
        assert json.loads(fields[key])
        fields[key].encode("utf-8")
    got = json.loads(fields[INPUT])
    assert got[0]["parts"][0]["content"] == "kurz"
    assert got[2]["parts"][0]["content"] == "zuletzt"
    cut = got[1]["parts"][0]["content"]
    if size > LIMIT:
        assert cut.endswith(trace_content.SHORTENED)
        assert not cut.removesuffix(trace_content.SHORTENED).endswith("‍")
    tool = content_of(ToolCall({"q": long}, "r", "internal", long, "internal")).fields
    assert all(len(value) <= LIMIT for value in tool.values())


def test_tel_05_of_very_many_messages_the_newest_are_sent() -> None:
    many = [("user", f"Frage {n} " + "wort " * 200) for n in range(900)]
    fields = content_of(asked(("system", "Regeln"), *many)).fields
    got = json.loads(fields[INPUT])
    assert len(fields[INPUT]) <= LIMIT
    assert got[0]["parts"][0]["content"] == "Regeln"
    assert "earlier messages left out" in got[1]["parts"][0]["content"]
    assert got[-1]["parts"][0]["content"].startswith("Frage 899 ")


def test_tel_05_half_a_character_is_not_sent() -> None:
    fields = content_of(ToolCall('{"q": "\ud83d"}', "r", "internal", "a\x00b", "internal")).fields
    assert fields == {ARGUMENTS: '{"q": "?"}', RESULT: "ab"}


BASE64 = base64.b64encode(bytes(range(256)) * 3).decode()


@pytest.mark.parametrize(
    "text",
    [
        f"Bild data:image/png;base64,{BASE64} danach",
        f'<img src="data:image/png;base64,{BASE64}"> danach',
        f"url(data:image/png;base64,{BASE64}) danach",
        f"DATA:image/PNG;Base64,{BASE64} danach",
        f'{{"a": "data:image\\/png;base64,{BASE64}"}} danach',
        "data:image/png;base64,\n" + "\n".join(BASE64[i : i + 76] for i in range(0, 1024, 76)),
        "\n".join(BASE64[i : i + 76] for i in range(0, 1024, 76)) + "\n danach",
        f"{BASE64} danach",
        f"data:text/plain,{MARKER} danach",
        f'src="data:text/html,<b>{MARKER}</b> und" danach',
        f"data:image/svg+xml;utf8,<svg xmlns='x'><text>{MARKER} a</text></svg> danach",
        f"data:;base64,{base64.b64encode(MARKER.encode()).decode()} danach",
    ],
)
def test_tel_05_embedded_data_is_never_sent(text: str) -> None:
    shown = json.loads(content_of(asked(("user", text))).fields[INPUT])[0]["parts"][0]["content"]
    for part in (MARKER, BASE64[:40], BASE64[-40:], "WkVCUkEtNzczMQ"):
        assert part not in shown
    assert trace_content.DATA_LEFT_OUT in shown
    if "danach" in text:
        assert shown.endswith("danach")


def test_tel_05_ordinary_text_stays_as_it_is() -> None:
    text = "Die Daten: a/b, c. metadata: x; siehe https://example.org/a/b?c=d, „data“ (data: 5)."
    shown = json.loads(content_of(asked(("user", text))).fields[INPUT])[0]["parts"][0]["content"]
    assert shown == text


def test_tel_05_pictures_are_left_out() -> None:
    parts = [
        {"type": "text", "text": "<<<FILE>>> a.png"},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{BASE64}"}},
        {"type": "text", "text": "Was ist das?"},
    ]
    marks = [(Part(16, Origin("confidential", "r")), Part(None, Origin("internal", "r")))]
    got = Transcript([{"role": "user", "content": parts}], marks, "r")  # type: ignore[arg-type]
    found = content_of(ModelCall(got, got.seen(), text=["Ein Bild"]))
    (message,) = json.loads(found.fields[INPUT])
    assert [p["content"] for p in message["parts"]] == [
        notice("confidential"),
        "Was ist das?",
        trace_content.PICTURE,
    ]
    assert found.fields[OUTPUT] == notice("confidential")
    assert (found.data_class, found.reason) == ("internal", "data_class")


@pytest.mark.parametrize("marks", [[], [()], [(Part(3, Origin("internal", "r")),)]])
def test_tel_20_a_text_nobody_accounts_for_is_unknown(marks: Any) -> None:
    got = Transcript([{"role": "user", "content": MARKER}], marks, "r")
    found = content_of(ModelCall(got, None, text=[MARKER]))
    assert set(found.fields.values()) == {notice(None)}
    assert (found.data_class, found.reason) == (None, "data_class")


def test_tel_06_names_and_ids_the_model_made_up_are_not_sent() -> None:
    got = Transcript([], [], "r")
    function = {"name": MARKER, "arguments": "{}"}
    got.add({"role": "assistant", "tool_calls": [{"id": MARKER, "function": function}]}, "internal")
    got.add({"role": "tool", "tool_call_id": MARKER, "content": "gut"}, "internal")
    made_up = {0: {"id": MARKER, "name": MARKER, "arguments": "{}"}}
    found = content_of(ModelCall(got, "internal", calls=made_up)).fields
    assert MARKER not in json.dumps(found)
    call, result = json.loads(found[INPUT])
    assert call["parts"][0]["id"] == result["parts"][0]["id"] == "call_1"
    assert call["parts"][0]["name"] == "other"


# --- it never holds up an answer ---------------------------------------------------------------


def test_tel_07_an_error_while_content_is_made_costs_the_content_alone(
    debugged: Factory,
    receiver: Receiver,
    logs: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError(MARKER)

    monkeypatch.setattr(ModelCall, "content", broken)
    client = debugged()
    cid = _new_conversation(client)
    on(client, cid)
    assert _say(client, cid)[-1][0] == "turn.finished"
    (chat,) = calls(client, receiver)
    assert chat[INPUT] == chat[OUTPUT] == notice(None)
    assert chat["papaia.redaction.reason"] == "data_class"
    assert logs.text.count("recorded without its texts: RuntimeError") == 1
    assert MARKER not in logged(logs)


async def test_tel_07_content_that_waits_is_bounded_and_sent_in_parts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    receiver = Receiver()
    sender = Sender(URL, transport=transport(receiver))
    tracer = Tracer(sender, lambda: ["m"])
    tracer.releases["r"] = OWN

    async def kept(*_: Any) -> tuple[set[str], set[str], set[str]]:
        return {"r"}, {"c"}, set()

    tracer.kept = kept
    monkeypatch.setattr(tracing, "MAX_CONTENT", 500_000)
    monkeypatch.setattr(tracing, "MAX_BATCH_CONTENT", 150_000)
    trace = tracer.start()
    trace.debug_id, trace.conversation_id = "r", "c"
    trace.release()
    for _ in range(10):
        call = trace.chat("m")
        call.says(asked(("user", "wort " * 20_000)))
        call.end(tracing.OK)
    await trace.settle()
    await sender.flush()
    spans = receiver.spans()
    assert len(spans) == 10
    assert sum(INPUT in s["attributes"] for s in spans) == 7
    assert len(receiver.requests) > 3
    assert max(len(r.content) for r in receiver.requests) < 200_000
    await tracer.aclose()


async def test_tel_05_without_a_check_no_content_is_sent() -> None:
    receiver = Receiver()
    sender = Sender(URL, transport=transport(receiver))
    content = content_of(ToolCall({"q": MARKER}, "r", "internal"))
    item = Outgoing({"attributes": []}, content)
    sender.add(item)
    await sender.flush()
    assert MARKER not in receiver.text()
    await sender.aclose()


@pytest.mark.parametrize("url", [URL, ""])
def test_tel_01_tel_05_the_class_of_every_answer_is_kept_where_there_is_a_receiver(
    debugged: Factory, fake_llm: FakeLiteLLM, qdrant: FakeMcpServer, url: str
) -> None:
    """Also without debug, so that an answer from before is not taken for one of a known class; but
    not without a receiver, where nothing changes."""
    client = debugged(traces_url=url)
    cid = _started(client)
    qdrant.result_class = "employee"
    fake_llm.queue = [[tool_call(SEARCH, {"q": "x"}), USAGE, "[DONE]"], ANSWERS, DELETES, ANSWERS]
    _say(client, cid)
    _decide(client, cid, _say(client, cid), "decline")

    async def read() -> list[tuple[str, str | None]]:
        async with client.app.state.work.db.sessionmaker() as db:  # type: ignore[attr-defined]
            rows = await db.scalars(select(Message).order_by(Message.position))
            return [(m.role, m.data_class) for m in rows]

    found = client.portal.call(read)  # type: ignore[union-attr]
    roles = ["user", "assistant", "user", "assistant", "assistant"]
    classes = ["internal", "employee", "internal", "employee", "employee"] if url else [None] * 5
    assert found == list(zip(roles, classes, strict=True))


@pytest.mark.parametrize("failure", ["refused", "in the stream", "of a tool server"])
def test_tel_01_without_a_receiver_the_log_names_errors_as_before(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    logs: pytest.LogCaptureFixture,
    failure: str,
) -> None:
    client = debugged(traces_url="")
    cid = _started(client)
    if failure == "refused":
        fake_llm.status = 500
    elif failure == "in the stream":
        fake_llm.answer = [{"error": {"message": "upstream broke"}}]
    else:
        qdrant.call_error = {"message": "upstream broke", "code": -32000}
        fake_llm.queue = [[tool_call(SEARCH, {"q": "x"}), "[DONE]"], ANSWERS]
    _say(client, cid)
    assert "upstream broke" in logs.text


WORDS = "Ein Satz über die Lieferung, mit Zahlen wie 4711 und a/b. "


@pytest.mark.parametrize(
    "text",
    [
        WORDS * 20_000,
        "data:image/svg+xml,<svg x " * 40_000,
        'src="data:image/svg+xml,<svg></svg>" ' * 30_000,
        "data: " * 100_000,
        ("a" * 239 + " ") * 4_000,
        "A" * 1_000_000,
        ("A" * 76 + "\n") * 12_000,
        '"\n\\' * 300_000,
        "👩🏽‍💻" * 200_000,
    ],
    ids=["words", "open svg", "svg", "data", "runs", "one run", "lines", "escapes", "joined"],
)
@pytest.mark.parametrize("count", [1, 20, 3_000])
def test_tel_07_the_work_on_very_long_content_is_bounded(
    monkeypatch: pytest.MonkeyPatch, text: str, count: int
) -> None:
    """Judging holds up the one process of the workplace. Counted are the characters looked at, not
    the time: they stay the same however long the content gets."""
    looked_at = 0

    def counted(real: Callable[[str], Any]) -> Callable[[str], Any]:
        def count_and_do(given: str) -> Any:
            nonlocal looked_at
            looked_at += len(given)
            return real(given)

        return count_and_do

    for name in ("_without_data", "_encoded"):
        monkeypatch.setattr(trace_content, name, counted(getattr(trace_content, name)))
    for longer in (text, text * 2):
        looked_at = 0
        part = longer[: max(len(longer) // count, 300)]
        content_of(asked(("system", longer), *[("user", part)] * count, text=longer))
        content_of(ToolCall({"q": longer}, "r", "internal", longer, "internal"))
        assert looked_at < 60 * LIMIT


def test_tel_07_each_picture_in_a_text_costs_its_own_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The end of each is looked for from its beginning, not in the whole text again."""
    real, looked_at = trace_content._SVG_END, 0

    class Counted:
        def search(self, text: str, at: int) -> Any:
            nonlocal looked_at
            found = real.search(text, at)
            looked_at += (found.end() if found else len(text)) - at
            return found

    monkeypatch.setattr(trace_content, "_SVG_END", Counted())
    text = 'src="data:image/svg+xml,<svg>x</svg>" ' * 1_500
    assert "svg>" not in trace_content._without_data(text)
    assert 0 < looked_at < len(text)


def test_tel_05_what_was_not_looked_at_is_counted() -> None:
    many = [("user", f"Frage {n}") for n in range(1_000)]
    got = json.loads(content_of(asked(("system", "Regeln"), *many)).fields[INPUT])
    texts_ = [m["parts"][0]["content"] for m in got]
    assert texts_[0] == "Regeln" and texts_[-1] == "Frage 999"
    left_out = int(texts_[1].split()[0].strip("("))
    assert left_out == 1_000 - (len(got) - 2)
    assert texts_[2] == f"Frage {left_out}"


FAR = [("x", 400), ("wort " * 30_000, 2)]


@pytest.mark.parametrize(("filler", "count"), FAR, ids=["401 messages back", "far back"])
@pytest.mark.parametrize("level", [TOO_HIGH, None])
async def test_tel_20_what_is_not_looked_at_counts_for_the_class_of_the_answer(
    db: Database, level: str | None, filler: str, count: int
) -> None:
    """The bounds say what is recorded as text, never what the model saw."""
    receiver = Receiver()
    tracer = Tracer(Sender(URL, transport=transport(receiver)), lambda: ["m"])
    tracer.releases["r"] = OWN
    turn = await test_traces.prepared(db, tracer)

    async def kept(*_: Any) -> tuple[set[str], set[str], set[str]]:
        return {"r"}, {turn.conversation_id}, set()

    tracer.kept = kept
    turn.trace.debug_id, turn.trace.conversation_id = "r", turn.conversation_id
    turn.keeps_class = True
    rest = [{"role": "user", "content": filler} for _ in range(count)]
    system, secret = ({"role": "system", "content": "Regeln"}, {"role": "user", "content": MARKER})
    turn.context = [system, secret, *rest]
    turn.marks = [whole("internal", "r"), whole(level, "r"), *[whole("internal", "r")] * count]
    async for _ in test_traces.streamed(db, turn, ScriptedLLM([[Chunk(content=MARKER)]])):
        pass
    await tracer.aclose()
    (chat,) = [s["attributes"] for s in receiver.spans() if s["name"] == "chat"]
    assert "(1 earlier messages left out)" in chat[INPUT]
    if count == 2:
        assert trace_content.SHORTENED in chat[INPUT]
    assert chat[OUTPUT] == notice(level)
    assert MARKER not in receiver.text()
    async with db.sessionmaker() as session:
        answer = await session.get(Message, turn.assistant_id)
    assert answer is not None and answer.data_class == level
