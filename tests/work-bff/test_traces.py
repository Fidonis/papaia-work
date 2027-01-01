"""Traces of answers for the telemetry add-on (`work_bff.tracing`), checked against the trace
contract (`tracecontract.py`)."""

from __future__ import annotations

import asyncio
import base64
import itertools
import json
import logging
import re
import ssl
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from papaia_kit.halt import PlatformHalted
from pydantic import ValidationError
from sqlalchemy import select

import test_mcp
import tracecontract
from conftest import SECRET, FakeLiteLLM, delta, read_events
from mcpfakes import FakeIssuer, FakeMcpServer, Router, tool, tool_call
from test_mcp import _new_conversation, _say, admin_servers, approve, sign_in
from test_turn_limits import READ, WRITE, CountingToolBox, ScriptedLLM, asks
from tlsfakes import FakeCA
from work_bff import tracing
from work_bff.config import Settings
from work_bff.db import Conversation, Database, Message
from work_bff.engine.llm import Chunk
from work_bff.engine.tools import ToolOutcome, ToolRef
from work_bff.engine.turns import (
    PreparedTurn,
    TurnLocks,
    prepare_resume,
    prepare_turn,
    recover_interrupted,
    stream_turn,
)
from work_bff.mcp import choice
from work_bff.trace_debug import NOTICE_HEADER
from work_bff.tracing import Sender, Tracer, open_tracer

issuer, qdrant, router = test_mcp.issuer, test_mcp.qdrant, test_mcp.router
services_file, mcp_client = test_mcp.services_file, test_mcp.mcp_client

URL = "https://telemetry.test"
MARKER = "ZEBRA-7731"
USAGE = {"choices": [], "usage": {"prompt_tokens": 321, "completion_tokens": 45}}


class Receiver:
    """The receiver of the add-on. Every request must conform to the contract and pass its filter
    unchanged."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        # The receiver's own limit for debug of all conversations.
        self.central_max_class = "internal"

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json={})

    def spans(self) -> list[dict[str, Any]]:
        """What arrived, in the order it began."""
        found = []
        for request in self.requests:
            assert (request.method, str(request.url)) == ("POST", f"{URL}/v1/traces")
            body = tracecontract.flatten(json.loads(request.content))
            assert tracecontract.violations("trace", body) == []
            # The end of a release of all is set by the clock of the workplace, which some tests
            # set by hand; that of one's own comes from the end of the span.
            central = '"central"' in json.dumps(body)
            now = tracing.clock() if central else int(time.time())
            assert tracecontract.filtered(body, now, self.central_max_class) == body
            found += tracecontract.spans(body)
        return sorted(found, key=lambda s: (s["startTimeUnixNano"], s["name"] != "work.turn"))

    def text(self) -> str:
        return "\n".join(f"{dict(r.headers)} {r.content.decode()}" for r in self.requests)


@pytest.fixture
def receiver() -> Receiver:
    return Receiver()


def transport(receiver: Receiver) -> httpx.MockTransport:
    return httpx.MockTransport(receiver.handler)


def flush(client: TestClient) -> None:
    sender = client.app.state.work.tracer.sender  # type: ignore[attr-defined]
    client.portal.call(sender.flush)  # type: ignore[union-attr]


def brief(span: dict[str, Any]) -> tuple[str, ...]:
    """Name, the model or tool, outcome and error."""
    a = span["attributes"]
    what = a.get("gen_ai.request.model") or a.get("gen_ai.tool.name") or ""
    return tuple(p for p in (span["name"], what, a["papaia.outcome"], a.get("error.type")) if p)


def assert_one_trace(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """One trace with one root, which holds its children in time; returns the root."""
    (root,) = [s for s in spans if s["name"] == "work.turn"]
    assert spans[0] is root
    assert {s["traceId"] for s in spans} == {root["traceId"]}
    assert len({s["spanId"] for s in spans}) == len(spans)
    for span in spans[1:]:
        assert span["parentSpanId"] == root["spanId"]
        assert int(span["startTimeUnixNano"]) <= int(span["endTimeUnixNano"])
        assert int(span["endTimeUnixNano"]) <= int(root["endTimeUnixNano"])
    return root


@pytest.fixture
def papaia_chat(fake_llm: FakeLiteLLM) -> None:
    """The alias the platform catalogue of the tests lists."""
    fake_llm.model_info = [{"model_name": "papaia-chat", "model_info": {"mode": "chat"}}]


@pytest.fixture
def traced(  # type: ignore[no-untyped-def]
    mcp_client, receiver: Receiver, papaia_chat: None
) -> Callable[..., TestClient]:
    def factory(**overrides: Any) -> TestClient:
        values = {"traces_url": URL, "traces_transport": transport(receiver), **overrides}
        client: TestClient = mcp_client(**values)
        sign_in(client)
        show_notices(client)
        return client

    return factory


def show_notices(client: TestClient) -> None:
    """As the pages of the workplace: each new answer is asked for with the notices of debug that
    are on the page."""

    def name_them(request: httpx.Request) -> None:
        found = re.fullmatch(
            r"(/api/v1/conversations/[^/]+)/(messages(/[^/]+/edit)?|regenerate)", request.url.path
        )
        if request.method != "POST" or found is None or NOTICE_HEADER in request.headers:
            return
        everywhere = client.get("/api/v1/debug")
        here = client.get(f"{found[1]}/debug")
        ids = []
        if everywhere.status_code == 200:
            ids = [n["id"] for n in (everywhere.json()["central"], everywhere.json()["own"]) if n]
        if here.status_code == 200:
            ids.append(here.json()["notice"])
        request.headers[NOTICE_HEADER] = ",".join(filter(None, ids))

    client.event_hooks = {"request": [name_them], "response": []}


def _started(client: TestClient) -> str:
    approve(client, "qdrant", ["search", "delete_collection"], default_on=True)
    return _new_conversation(client)


def _stored(client: TestClient) -> list[Message]:
    """The answers of the database, oldest first."""

    async def read() -> list[Message]:
        async with client.app.state.work.db.sessionmaker() as db:  # type: ignore[attr-defined]
            query = select(Message).where(Message.role == "assistant").order_by(Message.created_at)
            return list(await db.scalars(query))

    return client.portal.call(read)  # type: ignore[union-attr,no-any-return]


def _decide(client: TestClient, cid: str, events: list[tuple[str, Any]], decision: str) -> None:
    action = dict(events)["confirm.requested"]["action_id"]
    path = f"/api/v1/conversations/{cid}/actions/{action}"
    assert client.post(path, json={"decision": decision}).status_code == 200


SEARCHES = [tool_call("qdrant__search", {"q": MARKER}), USAGE, "[DONE]"]
DELETES = [tool_call("qdrant__delete_collection", {"q": MARKER}), USAGE, "[DONE]"]
ANSWERS = [delta("Fertig."), USAGE, "[DONE]"]
CHAT = ("chat", "papaia-chat", "ok")


# --- the contract itself ---------------------------------------------------------------------


@pytest.mark.parametrize("name", ["work-turn-quality", "work-write-declined"])
def test_tel_02_examples_of_the_contract_pass_the_reference_rule(name: str) -> None:
    example = tracecontract.load(f"examples/{name}.json")
    body = tracecontract.flatten(example["data"])
    assert tracecontract.violations("trace", body) == []
    assert tracecontract.filtered(body, example["checked_at"], "internal") == body


def test_tel_20_the_reference_rule_replaces_the_end_of_a_release_of_ones_own() -> None:
    example = tracecontract.load("examples/own-release-too-long.json")
    body = tracecontract.flatten(example["data"])
    passed = tracecontract.filtered(body, example["checked_at"], "internal")
    assert passed == tracecontract.flatten(example["result"])


# --- one trace per answer --------------------------------------------------------------------


def test_tel_02_tel_03_an_answer_with_a_tool_is_one_trace_in_order(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = traced()
    cid = _started(client)
    fake_llm.queue = [SEARCHES, ANSWERS]
    events = _say(client, cid)
    flush(client)

    spans = receiver.spans()
    assert [brief(s) for s in spans] == [
        ("work.turn", "ok"),
        CHAT,
        ("execute_tool", "search", "ok"),
        CHAT,
    ]
    root = assert_one_trace(spans)
    for before, after in itertools.pairwise(spans[1:]):
        assert int(before["endTimeUnixNano"]) <= int(after["startTimeUnixNano"])
    for call in (spans[1], spans[3]):
        assert call["attributes"]["gen_ai.usage.input_tokens"] == 321
        assert call["attributes"]["gen_ai.usage.output_tokens"] == 45
    (answer,) = _stored(client)
    assert (answer.trace_id, answer.trace_span_id) == (root["traceId"], root["spanId"])
    assert str(answer.trace_started_ns) == root["startTimeUnixNano"]
    # The ids stay in the workplace's database.
    page = client.get(f"/api/v1/conversations/{cid}").text
    assert root["traceId"] not in f"{events}{page}"


def test_tel_03_every_answer_has_a_trace_of_its_own(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = traced()
    cid = _new_conversation(client)
    fake_llm.answer = ANSWERS
    _say(client, cid)
    first = _stored(client)[0].trace_id
    # Before it is replaced: with the answer its trace goes too.
    flush(client)
    client.post(f"/api/v1/conversations/{cid}/regenerate", json={"locale": "de"})
    second = _stored(client)[0].trace_id
    flush(client)
    roots = [s["traceId"] for s in receiver.spans() if s["name"] == "work.turn"]
    assert roots == [first, second]
    assert first != second


@pytest.mark.parametrize(
    ("decision", "call"),
    [
        ("confirm", ("execute_tool", "delete_collection", "ok")),
        ("decline", ("execute_tool", "delete_collection", "refused", "declined")),
    ],
)
def test_tel_03_a_decided_write_goes_on_in_the_trace_of_its_answer(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    decision: str,
    call: tuple[str, ...],
) -> None:
    client = traced()
    cid = _started(client)
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    flush(client)
    # The answer waits: its own span comes with its end.
    assert [brief(s) for s in receiver.spans()] == [CHAT]

    _decide(client, cid, events, decision)
    flush(client)
    spans = receiver.spans()
    assert [brief(s) for s in spans] == [("work.turn", "ok"), CHAT, call, CHAT]
    root = assert_one_trace(spans)
    assert [a.trace_id for a in _stored(client)] == [root["traceId"]] * 2


@pytest.mark.parametrize("way", ["message", "regenerate"])
def test_tel_03_a_write_nobody_decides_on_ends_with_the_next_question(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, way: str
) -> None:
    client = traced()
    cid = _started(client)
    fake_llm.queue = [DELETES, ANSWERS]
    _say(client, cid)
    waiting = _stored(client)[0].trace_id
    if way == "message":
        _say(client, cid)
    else:
        client.post(f"/api/v1/conversations/{cid}/regenerate", json={"locale": "de"})
    flush(client)

    spans = receiver.spans()
    earlier = [s for s in spans if s["traceId"] == waiting]
    if way == "regenerate":
        # The answer is removed, and its trace is deleted.
        assert earlier == []
        assert_one_trace(spans)
        return
    assert [brief(s) for s in earlier] == [
        ("work.turn", "ok"),
        CHAT,
        ("execute_tool", "delete_collection", "refused", "expired"),
    ]
    assert_one_trace(earlier)
    later = [s for s in spans if s["traceId"] != waiting]
    assert [brief(s) for s in later] == [("work.turn", "ok"), CHAT]
    assert_one_trace(later)


def test_tel_02_the_choice_of_tool_servers_is_part_of_the_answer(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = traced()
    approve(client, "qdrant", ["search"])
    client.patch("/api/v1/me/settings", json={"auto_tools": True})
    cid = str(client.post("/api/v1/conversations", json={"auto_tools": True}).json()["id"])
    fake_llm.choice = '["qdrant"]'
    fake_llm.choice_usage = {"prompt_tokens": 9, "completion_tokens": 2}
    fake_llm.queue = [ANSWERS]
    _say(client, cid)
    assert len(fake_llm.choices) == 1
    flush(client)
    spans = receiver.spans()
    assert [brief(s) for s in spans] == [("work.turn", "ok"), CHAT, CHAT]
    assert_one_trace(spans)
    assert spans[1]["attributes"]["gen_ai.usage.input_tokens"] == 9

    # A choice that fails does not keep the answer from coming, and shows.
    receiver.requests.clear()
    fake_llm.choice_status = 500
    fake_llm.queue = [ANSWERS]
    _say(client, cid)
    flush(client)
    assert [brief(s) for s in receiver.spans()] == [
        ("work.turn", "ok"),
        ("chat", "papaia-chat", "failed", "model_error"),
        CHAT,
    ]


def test_tel_02_a_request_without_an_answer_leaves_no_trace(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = traced()
    approve(client, "qdrant", ["search"])
    cid = str(client.post("/api/v1/conversations", json={"auto_tools": True}).json()["id"])
    path = f"/api/v1/conversations/{cid}/regenerate"
    assert client.post(path, json={"locale": "de"}).status_code == 409
    flush(client)
    assert receiver.requests == []


@pytest.mark.parametrize(
    ("status", "route", "ending"),
    [
        (500, None, ("failed", "model_error")),
        (200, "public", ("refused", "class_exceeded")),
    ],
)
def test_tel_02_a_failed_model_call_names_its_code(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    status: int,
    route: str | None,
    ending: tuple[str, str],
) -> None:
    client = traced()
    cid = _new_conversation(client)
    fake_llm.status = status
    if route:
        fake_llm.routes["papaia-chat"] = route
    assert _say(client, cid)[-1][0] == "turn.failed"
    flush(client)
    spans = receiver.spans()
    assert [brief(s) for s in spans] == [("work.turn", *ending), ("chat", "papaia-chat", *ending)]
    assert {s["status"]["code"] for s in spans} == {2 if ending[0] == "failed" else 1}


def test_tel_02_a_failed_tool_call_names_its_code(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
) -> None:
    client = traced()
    cid = _started(client)
    qdrant.is_error = True
    qdrant.result_text = MARKER
    fake_llm.queue = [SEARCHES, ANSWERS]
    _say(client, cid)
    flush(client)
    spans = receiver.spans()
    assert brief(spans[2]) == ("execute_tool", "search", "failed", "WORK-MCP-004")
    assert brief(spans[0]) == ("work.turn", "ok")
    assert MARKER not in receiver.text()


async def test_tel_02_a_choice_that_takes_too_long_is_cut_off(
    receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def only_ask(*_: Any, trace: tracing.TurnTrace, **__: Any) -> list[dict[str, Any]]:
        await choice.ask(
            Hanging(),  # type: ignore[arg-type]
            model="m",
            candidates=[],
            questions=["Frage"],
            locale="de",
            user="work-x",
            data_class="internal",
            usage={},
            trace=trace,
        )
        raise AssertionError

    monkeypatch.setattr(choice, "SECONDS", 0.05)
    monkeypatch.setattr(choice, "_choose", only_ask)
    sender = Sender(URL, transport=transport(receiver))
    trace = Tracer(sender, lambda: ["m"]).start()
    rest: dict[str, Any] = dict.fromkeys(
        ("selection", "own_selection", "questions", "asked", "model", "data_class", "locale")
    )
    found = await choice.choose(None, None, None, **rest, user="", usage={}, trace=trace)  # type: ignore[arg-type]
    assert found == []
    trace.release()
    trace.end(tracing.OK)
    await sender.aclose()
    assert brief(receiver.spans()[1]) == ("chat", "m", "stopped", "TimeoutError")


# --- no person, no content -------------------------------------------------------------------


def test_tel_06_no_person_and_no_content_leaves_the_workplace(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
) -> None:
    client = traced()
    about = client.patch("/api/v1/me/settings", json={"about_me": MARKER})
    assert about.json()["about_me"] == MARKER, about.text
    cid = _started(client)
    qdrant.result_text = MARKER
    answer = [delta(MARKER, reasoning=MARKER), USAGE, "[DONE]"]
    fake_llm.queue = [SEARCHES, DELETES, answer]
    _decide(client, cid, _say(client, cid, f"{MARKER}?"), "confirm")
    assert MARKER in fake_llm.requests[0]["messages"][0]["content"]
    flush(client)
    assert len(receiver.spans()) == 6

    state = client.app.state.work  # type: ignore[attr-defined]
    text = receiver.text()
    ids = [cid, *(a.id for a in _stored(client)), admin_servers(client)["qdrant"]["id"]]
    person = ["dev-user", "Dev User", "dev@example.org", state.crypto.pseudonym("dev-user")]
    for word in [MARKER, *ids, *person, "correlation", "cookie", "authorization", "Vektorsuche"]:
        assert word.lower() not in text.lower(), word


def test_tel_06_names_outside_the_catalogue_are_replaced(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, router: Router, receiver: Receiver
) -> None:
    """A tool server an administrator added and a tool the model made up: each name may be one of a
    person."""
    session = FakeIssuer().person_token()
    router.add("own-mcp", FakeMcpServer([tool("ask_mueller")], token=session).handler)
    client = traced()
    sign_in(client, token=session)
    body = {"url": "http://own-mcp:8000/mcp", "title": "Mueller"}
    created = client.post("/api/v1/admin/mcp/servers", json=body).json()
    path = f"/api/v1/admin/mcp/servers/{created['id']}"
    client.patch(path, json={"mode": "forward"})
    approve(client, created["slug"], ["ask_mueller"], default_on=True)
    cid = _new_conversation(client)
    fake_llm.queue = [
        [tool_call("mueller__ask_mueller", {}), "[DONE]"],
        [tool_call("mueller__made_up", {}), "[DONE]"],
        ANSWERS,
    ]
    _say(client, cid)
    flush(client)
    assert [brief(s) for s in receiver.spans()] == [
        ("work.turn", "ok"),
        CHAT,
        ("execute_tool", "other", "ok"),
        CHAT,
        ("execute_tool", "other", "failed", "unknown_tool"),
        CHAT,
    ]
    assert "mueller" not in receiver.text().lower()


def test_tel_02_a_model_the_operator_named_is_sent_by_its_alias(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    """Also where the key may not read the information of the models, as in the core."""
    fake_llm.model_info = [{"model_name": "own-model-35b", "model_info": {"mode": "chat"}}]
    fake_llm.info_allowed = False
    client = traced()
    _say(client, _new_conversation(client))
    flush(client)
    assert brief(receiver.spans()[1]) == ("chat", "own-model-35b", "ok")


async def test_tel_06_a_model_nobody_configured_is_replaced(receiver: Receiver) -> None:
    sender = Sender(URL, transport=transport(receiver))
    trace = Tracer(sender, lambda: ["m", "Erika Mustermann"]).start()
    trace.release()
    for model in ("m", "unknown", "Erika Mustermann"):
        trace.chat(model).end(tracing.OK)
    trace.end(tracing.OK)
    await sender.aclose()
    sent = [s["attributes"].get("gen_ai.request.model") for s in receiver.spans()[1:]]
    assert sent == ["m", "other", "other"]


@pytest.mark.parametrize(
    ("value", "sent"),
    [
        ("search_documents", "search_documents"),
        ("", "other"),
        ("Erika Mustermann", "other"),
        ("search\n", "other"),
        ("https://x", "other"),
        ("a" * 129, "other"),
        ("u-0123456789abcdef", "other"),
        ("123e4567-e89b-12d3-a456-426614174000", "other"),
    ],
)
async def test_tel_06_a_name_is_a_code_of_the_contract(
    receiver: Receiver, value: str, sent: str
) -> None:
    sender = Sender(URL, transport=transport(receiver))
    trace = Tracer(sender).start()
    trace.release()
    trace.tool(value).end(tracing.OK)
    trace.end(tracing.OK)
    await sender.aclose()
    assert brief(receiver.spans()[1]) == ("execute_tool", sent, "ok")


async def test_tel_02_tokens_nobody_reported_are_left_out(receiver: Receiver) -> None:
    sender = Sender(URL, transport=transport(receiver))
    trace = Tracer(sender, lambda: ["m"]).start()
    trace.release()
    call = trace.chat("m")
    for odd in (None, -1, True, "7", 1.5, 10**9 + 1):
        call.tokens(odd, odd)
    call.end(tracing.OK)
    call = trace.chat("m")
    call.tokens(0, 1)
    call.tokens(None, 7)
    call.end(tracing.OK)
    trace.end(tracing.OK)
    await sender.aclose()
    usages = [
        {k: v for k, v in s["attributes"].items() if "usage" in k} for s in receiver.spans()[1:]
    ]
    assert usages == [{}, {"gen_ai.usage.input_tokens": 0, "gen_ai.usage.output_tokens": 7}]


# --- stopped, halted, cut off ----------------------------------------------------------------

OWN_READ = ToolRef(*(getattr(READ, f) for f in list(READ.__slots__)[:8]), declared=True)


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'traces.db'}")
    await database.migrate()
    yield database
    await database.dispose()


@pytest.fixture
async def tracer(receiver: Receiver) -> AsyncIterator[Tracer]:
    found = Tracer(Sender(URL, transport=transport(receiver)), lambda: ["m"])
    yield found
    await found.aclose()


async def prepared(db: Database, tracer: Tracer, **limits: Any) -> PreparedTurn:
    async with db.sessionmaker() as session, session.begin():
        conversation = Conversation(owner="me")
        session.add(conversation)
        await session.flush()
        cid = conversation.id
    return await asked(db, tracer, cid, **limits)


async def asked(db: Database, tracer: Tracer, cid: str, **limits: Any) -> PreparedTurn:
    turn = await prepare_turn(
        db.sessionmaker,
        conversation_id=cid,
        owner="me",
        model="m",
        content="Frage",
        system=lambda **_: "Sie sind papaia.",
        char_budget=1000,
        result_budget=1000,
        send_results=True,
        data_class="internal",
        trace=tracer.start(),
    )
    turn.trace.release()
    for name, value in limits.items():
        setattr(turn, name, value)
    return turn


def streamed(
    db: Database, turn: PreparedTurn, llm: Any, check: Callable[[], None] | None = None
) -> AsyncIterator[bytes]:
    return stream_turn(
        turn,
        sessionmaker=db.sessionmaker,
        llm=llm,
        pseudonym="work-x",
        locks=TurnLocks(max_age=60),
        check_model=check,
    )


async def drained(tracer: Tracer, receiver: Receiver) -> list[tuple[str, ...]]:
    assert tracer.sender is not None
    await tracer.sender.flush()
    return [brief(s) for s in receiver.spans()]


class Halted(PlatformHalted):
    def __init__(self) -> None:
        Exception.__init__(self, "halted")


class Hanging:
    """A model that says a little, or a tool that runs, and never ends."""

    specs = CountingToolBox().specs

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.reached = asyncio.Event()

    async def stream_chat(self, **_: Any) -> AsyncIterator[Chunk]:
        yield Chunk(content="Teil", prompt_tokens=5)
        await self._hang()

    def lookup(self, model_name: str) -> ToolRef | None:
        return OWN_READ

    async def run(self, *_: Any, **__: Any) -> ToolOutcome:
        await self._hang()
        raise AssertionError

    async def _hang(self) -> None:
        self.reached.set()
        if self.error is not None:
            raise self.error
        await asyncio.sleep(3600)


async def test_tel_02_an_answer_the_person_stops_is_stopped(
    db: Database, tracer: Tracer, receiver: Receiver
) -> None:
    events = streamed(db, await prepared(db, tracer), Hanging())
    while b"text.delta" not in await anext(events):
        pass
    await events.aclose()  # type: ignore[attr-defined]
    assert await drained(tracer, receiver) == [
        ("work.turn", "stopped", "stopped"),
        ("chat", "m", "stopped", "stopped"),
    ]
    assert receiver.spans()[1]["attributes"]["gen_ai.usage.input_tokens"] == 5


@pytest.mark.parametrize("error", [None, RuntimeError(MARKER)])
async def test_tel_02_a_tool_call_that_is_cut_off_says_by_what(
    db: Database, tracer: Tracer, receiver: Receiver, error: Exception | None
) -> None:
    """Stopped by the person, or failed by an error nobody expected: both are stored as stopped.
    The trace names the class of the error, never its text."""
    box = Hanging(error)
    turn = await prepared(db, tracer, toolbox=box)

    async def consume() -> None:
        async for _ in streamed(db, turn, ScriptedLLM([asks(1)])):
            pass

    task = asyncio.create_task(consume())
    await asyncio.wait_for(box.reached.wait(), 5)
    if error is None:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if error is None else RuntimeError):
        await task
    why = ("stopped", "stopped") if error is None else ("failed", "RuntimeError")
    assert await drained(tracer, receiver) == [
        ("work.turn", *why),
        ("chat", "m", "ok"),
        ("execute_tool", "read", *why),
    ]
    async with db.sessionmaker() as session:
        answer = await session.get(Message, turn.assistant_id)
    assert answer is not None
    assert (answer.status, answer.error) == ("stopped", None)
    assert MARKER not in receiver.text()


async def test_tel_02_the_platform_halt_refuses_the_answer(
    db: Database, tracer: Tracer, receiver: Receiver
) -> None:
    checks = iter([False, True])

    def check() -> None:
        if next(checks):
            raise Halted

    turn = await prepared(db, tracer, toolbox=CountingToolBox())
    async for _ in streamed(db, turn, ScriptedLLM([asks(1)]), check):
        pass
    assert await drained(tracer, receiver) == [
        ("work.turn", "refused", "PK-HALT-001"),
        ("chat", "m", "ok"),
        ("execute_tool", "other", "ok"),
    ]


async def test_tel_02_calls_that_did_not_run_say_why(
    db: Database, tracer: Tracer, receiver: Receiver
) -> None:
    def calls(*wanted: tuple[str, str]) -> list[Chunk]:
        pieces = ({"index": n, "name": w[0], "arguments": w[1]} for n, w in enumerate(wanted))
        return [Chunk(tool_calls=tuple(pieces)), Chunk(prompt_tokens=10)]

    write = (WRITE.model_name, "{}")
    done = [Chunk(content="Fertig.")]
    llm = ScriptedLLM([calls(("files__none", "{}"), (READ.model_name, "no json"), write), done])
    turn = await prepared(db, tracer, toolbox=CountingToolBox(), max_calls=2)
    async for _ in streamed(db, turn, llm):
        pass
    llm = ScriptedLLM([calls(write), done])
    turn = await prepared(db, tracer, toolbox=CountingToolBox(), token_budget=5)
    async for _ in streamed(db, turn, llm):
        pass
    turn = await prepared(db, tracer, toolbox=CountingToolBox())
    async for _ in streamed(db, turn, ScriptedLLM([calls(write, write)])):
        pass
    found = [b[2:] for b in await drained(tracer, receiver) if b[0] == "execute_tool"]
    assert found == [
        ("failed", "unknown_tool"),
        ("failed", "invalid_arguments"),
        ("refused", "tool_call_limit"),
        ("refused", "token_budget"),
        ("refused", "one_write_per_step"),
    ]


async def test_tel_03_a_restart_ends_the_trace_of_a_cut_off_answer(
    db: Database, tracer: Tracer, receiver: Receiver
) -> None:
    turn = await prepared(db, tracer)
    assert await recover_interrupted(db.sessionmaker, tracer) == 1
    assert await drained(tracer, receiver) == [("work.turn", "stopped", "stopped")]
    (root,) = receiver.spans()
    assert (root["traceId"], root["spanId"]) == (turn.trace.trace_id, turn.trace.span_id)


async def test_tel_03_a_waiting_write_keeps_its_trace_open_over_a_restart(
    db: Database, tracer: Tracer, receiver: Receiver
) -> None:
    """Also where the connection closed with the question to the person: the decision ends it."""
    turn = await prepared(db, tracer, toolbox=CountingToolBox())
    events = streamed(db, turn, ScriptedLLM([asks(1, ref=WRITE)]))
    while b"confirm.requested" not in (event := await anext(events)):
        pass
    await events.aclose()  # type: ignore[attr-defined]
    async with db.sessionmaker() as session, session.begin():
        answer = await session.get(Message, turn.assistant_id)
        assert answer is not None
        answer.status = "streaming"  # the process ended before it could store the answer
    await recover_interrupted(db.sessionmaker, tracer)
    assert await drained(tracer, receiver) == [("chat", "m", "ok")]

    action = json.loads(event.decode().split("data: ")[1])["action_id"]
    resumed = await prepare_resume(
        db.sessionmaker,
        conversation_id=turn.conversation_id,
        owner="me",
        action_id=action,
        confirmed=True,
        data_class="internal",
        own_presets=True,
        tracer=tracer,
    )
    resumed.trace.release()
    resumed.toolbox = CountingToolBox()
    async for _ in streamed(db, resumed, ScriptedLLM([[Chunk(content="Fertig.")]])):
        pass
    await drained(tracer, receiver)
    assert assert_one_trace(receiver.spans())["attributes"]["papaia.outcome"] == "ok"


async def test_tel_03_answers_written_at_the_same_time_keep_their_traces_apart(
    db: Database, tracer: Tracer, receiver: Receiver
) -> None:
    tracer.models = lambda: ["first", "second"]
    both = asyncio.Barrier(2)

    class Together(ScriptedLLM):
        """Each model call of one answer begins while that of the other is going on."""

        async def stream_chat(self, **request: Any) -> AsyncIterator[Chunk]:
            await both.wait()
            async for chunk in super().stream_chat(**request):
                yield chunk
            await both.wait()

    async def answer(model: str, tokens: int) -> str:
        turn = await prepared(db, tracer, model=model, toolbox=CountingToolBox())
        done = [Chunk(content="Fertig."), Chunk(prompt_tokens=tokens)]
        async for _ in streamed(db, turn, Together([asks(1, tokens=tokens), done])):
            pass
        return turn.trace.trace_id

    ids = await asyncio.wait_for(asyncio.gather(answer("first", 11), answer("second", 22)), 10)
    await drained(tracer, receiver)
    assert ids[0] != ids[1]
    for trace_id, model, tokens in zip(ids, ("first", "second"), (11, 22), strict=True):
        spans = [s for s in receiver.spans() if s["traceId"] == trace_id]
        assert [brief(s) for s in spans] == [
            ("work.turn", "ok"),
            ("chat", model, "ok"),
            ("execute_tool", "other", "ok"),
            ("chat", model, "ok"),
        ]
        assert_one_trace(spans)
        used = [s["attributes"].get("gen_ai.usage.input_tokens") for s in spans]
        assert used == [None, tokens, None, tokens]


# --- the receiver never matters to the answer ------------------------------------------------


def _gone(_: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("no route")


async def _slow(_: httpx.Request) -> httpx.Response:
    await asyncio.sleep(3600)
    raise AssertionError


RECEIVERS: dict[str, Callable[[httpx.Request], Any]] = {
    "gone": _gone,
    "slow": _slow,
    "error": lambda _: httpx.Response(500, text="broken"),
    "wrong-secret": lambda _: httpx.Response(401),
    "refused": lambda _: httpx.Response(400),
    "full": lambda _: httpx.Response(503),
    "elsewhere": lambda _: httpx.Response(307, headers={"location": "https://other.test/"}),
    "nonsense": lambda _: httpx.Response(200, content=b"\xff" * 100),
}


def _comparable(events: list[tuple[str, Any]]) -> str:
    """The events without ids and times."""
    text = json.dumps(events, ensure_ascii=False)
    text = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "<id>", text)
    text = re.sub(r'"(created_at)": "[^"]*"', r'"\1": ""', text)
    return re.sub(r'"duration_ms": \d+', '"duration_ms": 0', text)


@pytest.mark.parametrize("kind", RECEIVERS)
def test_tel_07_the_answer_is_the_same_whatever_the_receiver_does(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    papaia_chat: None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    kind: str,
) -> None:
    monkeypatch.setattr(tracing, "GATHER_SECONDS", 0.0)
    monkeypatch.setattr(tracing, "CLOSE_SECONDS", 0.2)
    asked: list[str] = []

    async def receive(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        found = RECEIVERS[kind](request)
        return await found if asyncio.iscoroutine(found) else found

    def conversation(**settings: Any) -> tuple[str, TestClient]:
        database = f"sqlite+aiosqlite:///{tmp_path / f'{len(settings)}.db'}"
        client = mcp_client(database_url=database, **settings)
        sign_in(client)
        cid = _started(client)
        fake_llm.queue = [SEARCHES, DELETES, ANSWERS, ANSWERS]
        events = _say(client, cid)
        action = dict(events)["confirm.requested"]["action_id"]
        path = f"/api/v1/conversations/{cid}/actions/{action}"
        events += read_events(client.post(path, json={"decision": "confirm"}))
        return _comparable(events + _say(client, cid)), client

    without, _ = conversation()
    began = time.monotonic()
    found, client = conversation(traces_url=URL, traces_transport=httpx.MockTransport(receive))
    assert found == without
    assert time.monotonic() - began < 5
    for _ in range(100):
        if asked:
            break
        time.sleep(0.02)
    # It was asked, and a redirect is not followed.
    assert set(asked) == {"telemetry.test"}
    # A receiver that never answers holds up the end of the workplace no longer than this.
    began = time.monotonic()
    client.portal.call(client.app.state.work.tracer.aclose)  # type: ignore[attr-defined,union-attr]
    assert time.monotonic() - began < 2


async def test_tel_07_the_queue_is_bounded_and_goes_on_after_an_outage(
    receiver: Receiver, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(tracing, "MAX_QUEUE", 5)
    monkeypatch.setattr(tracing, "MAX_BATCH", 2)
    down = True

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503) if down else receiver.handler(request)

    sender = Sender(URL, transport=httpx.MockTransport(handler))
    trace = Tracer(sender).start()
    trace.release()
    for _ in range(8):
        trace.tool("search").end(tracing.OK)
    assert sender.dropped == 3
    await sender.flush()
    await sender.flush()
    assert sender.dropped == 7
    assert [r.getMessage() for r in caplog.records if r.name == "work_bff.tracing"] == [
        "traces are not taken and dropped: status 503"
    ]
    down = False
    trace.end(tracing.OK)
    await sender.flush()
    assert len(receiver.spans()) == 2
    await sender.aclose()


def test_tel_07_without_a_receiver_nothing_is_kept(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM
) -> None:
    client = mcp_client()
    sign_in(client)
    _say(client, _new_conversation(client))
    assert client.app.state.work.tracer.sender is None  # type: ignore[attr-defined]
    (answer,) = _stored(client)
    assert (answer.trace_id, answer.trace_span_id, answer.trace_started_ns) == (None, None, None)


def test_tel_07_a_ca_file_that_cannot_be_used_switches_the_traces_off(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    broken = tmp_path / "broken.crt"
    broken.write_text("no certificate", encoding="ascii")
    for path in (broken, tmp_path / "missing.crt"):
        assert open_tracer(URL, str(path), None, tuple).sender is None
    assert [r.levelname for r in caplog.records] == ["ERROR", "ERROR"]


# --- the way to the receiver -----------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://x.test",
        "x.test",
        "https://",
        "https://u:p@x.test",
        "https://x.test?a=b",
        "https://x:y",
    ],
)
def test_only_an_https_address_is_taken(url: str) -> None:
    with pytest.raises(ValidationError, match="WORK_TRACES_URL") as refused:
        Settings(secret_key=SECRET, auth_mode="dev", traces_url=url)
    # The message goes to the log, and the address may hold a secret.
    assert "input_value" not in str(refused.value)
    assert "u:p@" not in str(refused.value)


def test_the_address_may_be_empty_or_end_with_a_slash() -> None:
    def url(value: str) -> str:
        return Settings(secret_key=SECRET, auth_mode="dev", traces_url=value).traces_url

    assert url("") == url(" ") == ""
    assert url("https://x.test:4318/") == "https://x.test:4318"


@pytest.fixture
async def tls_receiver(tmp_path: Path) -> AsyncIterator[tuple[str, Path, list[bytes]]]:
    """A receiver with a certificate of a CA of its own: its address, the CA and the heads of
    the requests it got."""
    issued = FakeCA().issue(tmp_path / "pki", "localhost")
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(issued.cert, issued.key)
    heads: list[bytes] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        heads.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=context)
    async with server:
        port = server.sockets[0].getsockname()[1]
        yield f"https://localhost:{port}", issued.ca, heads


async def test_the_named_ca_is_trusted_and_no_proxy_is_used(
    tls_receiver: tuple[str, Path, list[bytes]], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, ca, heads = tls_receiver
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    for ca_file, dropped in ((str(ca), 0), (None, 1)):
        sender = Sender(url, ca_file=ca_file)
        trace = Tracer(sender).start()
        trace.release()
        trace.end(tracing.OK)
        await sender.aclose()
        assert sender.dropped == dropped
    (head,) = heads
    assert head.startswith(b"POST /v1/traces HTTP/1.1\r\n")
    assert b"authorization" not in head.lower()


async def test_the_sign_in_is_sent_and_never_logged(
    tls_receiver: tuple[str, Path, list[bytes]], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    url, ca, heads = tls_receiver
    file = tmp_path / "traces-secret"
    secrets = ["first-secret_" + "a" * 30, "second-secret_" + "b" * 30]
    unusable = ["", "short", "with a space " + "c" * 30, "umlaut-ä" + "d" * 30]
    caplog.set_level(logging.DEBUG)
    for name in ("httpx", "httpcore", "work_bff.tracing"):
        caplog.set_level(logging.DEBUG, logger=name)
    sender = Sender(url, ca_file=str(ca), secret_file=str(file))

    async def send() -> None:
        trace = Tracer(sender).start()
        trace.release()
        trace.end(tracing.OK)
        await sender.flush()

    await send()  # no file yet
    for secret in unusable:
        file.write_text(secret, encoding="utf-8")
        await send()
    assert (heads, sender.dropped) == ([], 5)
    for secret in secrets:
        file.write_text(f"{secret}\n", encoding="ascii")
        await send()
    await sender.aclose()

    tokens = [base64.b64encode(f"work:{s}".encode()).decode() for s in secrets]
    assert len(heads) == 2
    for head, token in zip(heads, tokens, strict=True):
        assert f"Authorization: Basic {token}".encode() in head
    # httpx and httpcore did log the requests.
    assert {r.name.split(".")[0] for r in caplog.records} >= {"httpx", "httpcore", "work_bff"}
    for word in [*secrets, *tokens, *filter(None, unusable)]:
        assert word not in caplog.text
    assert "WORK_TRACES_SECRET_FILE cannot be used" in caplog.text
