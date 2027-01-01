"""Thumbs up and down on answers (`work_bff.ratings`), checked against the trace contract."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

import test_traces
import tracecontract
from conftest import FakeLiteLLM, audit_rows
from mefakes import EXPORT_SCHEMA_FILE
from test_audit_halt import _halt
from test_conversations import _session_for
from test_mcp import _new_conversation, _say, sign_in
from test_trace_modes import PATH, switch, telemetry
from test_traces import ANSWERS, DELETES, MARKER, URL, _decide, _started, _stored, flush
from work_bff import ratings, tracing
from work_bff.ratings import RatingSender, open_ratings
from work_bff.tracing import Sender, Tracer

issuer, qdrant, router = test_traces.issuer, test_traces.qdrant, test_traces.router
services_file, mcp_client = test_traces.services_file, test_traces.mcp_client
papaia_chat, traced = test_traces.papaia_chat, test_traces.traced
tls_receiver = test_traces.tls_receiver

SECRET = "rating-secret_" + "r" * 30
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
OTHER = "0af7651916cd43dd8448eb211c80319c"


class Receiver(test_traces.Receiver):
    """Takes ratings beside the traces. Every rating must conform to the contract."""

    def __init__(self) -> None:
        super().__init__()
        self.rated: list[httpx.Request] = []
        self.status = 202
        # Traces whose ratings it cannot take.
        self.failing: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/ratings":
            return super().handler(request)
        self.rated.append(request)
        failed = json.loads(request.content)["trace_id"] in self.failing
        return httpx.Response(500 if failed else self.status)

    def ratings(self) -> list[tuple[str, str]]:
        found = []
        for request in self.rated:
            assert (request.method, str(request.url)) == ("POST", f"{URL}/v1/ratings")
            body = json.loads(request.content)
            assert tracecontract.violations("rating", body) == []
            found.append((body["trace_id"], body["rating"]))
        return found


@pytest.fixture
def receiver() -> Receiver:
    return Receiver()


@pytest.fixture
def secret_file(tmp_path: Path) -> str:
    file = tmp_path / "ratings-secret"
    file.write_text(f"{SECRET}\n", encoding="ascii")
    return str(file)


@pytest.fixture
def rated(traced: Callable[..., TestClient], secret_file: str) -> Callable[..., TestClient]:
    def factory(**overrides: Any) -> TestClient:
        return traced(**{"ratings_secret_file": secret_file, **overrides})

    return factory


def rate(client: TestClient, cid: str, message: str, rating: str) -> int:
    path = f"/api/v1/conversations/{cid}/messages/{message}/rating"
    response = client.put(path, json={"rating": rating})
    if response.status_code == 200:
        assert response.json() == {"rating": rating}
    return response.status_code


def passed_on(client: TestClient) -> None:
    client.portal.call(client.app.state.work.ratings.flush)  # type: ignore[attr-defined,union-attr]


def shown(client: TestClient, cid: str) -> list[tuple[bool, str | None]]:
    """What the page gets of each answer: whether it has thumbs, and the one pressed."""
    messages = client.get(f"/api/v1/conversations/{cid}").json()["messages"]
    assert not any(m["rateable"] or m["rating"] for m in messages if m["role"] == "user")
    return [(m["rateable"], m["rating"]) for m in messages if m["role"] == "assistant"]


async def until(reached: Callable[[], bool]) -> None:
    for _ in range(500):
        if reached():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("not reached within 5 s")


# --- the right answer, and no person ---------------------------------------------------------


@pytest.mark.parametrize("way", ["regenerate", "edit"])
def test_tel_11_a_rating_belongs_to_the_right_answer_and_names_nobody(
    rated: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, way: str
) -> None:
    client = rated()
    cid = _new_conversation(client)
    client.patch(f"/api/v1/conversations/{cid}", json={"title": MARKER})
    fake_llm.answer = ANSWERS
    _say(client, cid)
    _say(client, cid)
    first, second = _stored(client)
    assert rate(client, cid, first.id, "up") == 200
    assert rate(client, cid, second.id, "down") == 200
    assert shown(client, cid) == [(True, "up"), (True, "down")]

    passed_on(client)
    flush(client)

    # The answer in place of the second begins without a rating and is rated for itself.
    path = f"/api/v1/conversations/{cid}"
    if way == "regenerate":
        response = client.post(f"{path}/regenerate", json={"locale": "de"})
    else:
        question = client.get(path).json()["messages"][2]
        body = {"content": "Anders?", "last_message_id": second.id, "locale": "de"}
        response = client.post(f"{path}/messages/{question['id']}/edit", json=body)
    assert response.status_code == 200
    assert shown(client, cid) == [(True, "up"), (True, None)]
    third = _stored(client)[1]
    assert third.trace_id not in (first.trace_id, second.trace_id)
    assert rate(client, cid, second.id, "up") == 404
    assert rate(client, cid, third.id, "up") == 200
    assert shown(client, cid) == [(True, "up"), (True, "up")]

    passed_on(client)
    flush(client)
    assert receiver.ratings() == [
        (first.trace_id, "up"),
        (second.trace_id, "down"),
        (third.trace_id, "up"),
    ]
    # Each of them names a trace the receiver has.
    roots = {s["traceId"] for s in receiver.spans() if s["name"] == "work.turn"}
    assert roots == {first.trace_id, second.trace_id, third.trace_id}
    sent = "\n".join(f"{dict(r.headers)} {r.content.decode()}" for r in receiver.rated).lower()
    for word in ("dev-user", "dev@example.org", "dev user", MARKER, cid, first.id, third.id):
        assert word.lower() not in sent
    assert "cookie" not in sent
    # Neither does the audit trail say who rated, nor the page which trace it is.
    assert not [r for r in audit_rows(client) if "rat" in r["operation"].split("_")[0]]
    assert str(first.trace_id) not in client.get(path).text


def test_tel_11_a_rating_is_changed_and_taken_back(
    rated: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = rated()
    cid = _new_conversation(client)
    fake_llm.answer = ANSWERS
    _say(client, cid)
    (answer,) = _stored(client)
    before = client.get(f"/api/v1/conversations/{cid}").json()["updated_at"]
    for rating, seen in (("up", "up"), ("down", "down"), ("withdrawn", None)):
        assert rate(client, cid, answer.id, rating) == 200
        passed_on(client)
        assert shown(client, cid) == [(True, seen)]
    assert receiver.ratings() == [(answer.trace_id, r) for r in ("up", "down", "withdrawn")]
    # The conversation stays where it is in the list, and its retention period as it was.
    assert client.get(f"/api/v1/conversations/{cid}").json()["updated_at"] == before
    for refused in ({"rating": "great"}, {"rating": None}, {}, {"rating": "up", "text": "x"}):
        path = f"/api/v1/conversations/{cid}/messages/{answer.id}/rating"
        assert client.put(path, json=refused).status_code == 422


@pytest.mark.parametrize("way", ["confirm", "decline", "message"])
def test_tel_11_an_answer_with_a_decision_is_rated_once_at_its_end(
    rated: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, way: str
) -> None:
    client = rated()
    cid = _started(client)
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    waiting = _stored(client)[0]
    assert shown(client, cid) == [(False, None)]
    assert rate(client, cid, waiting.id, "up") == 404
    if way == "message":
        # Nobody decided: the first answer ended there and has a trace of its own.
        _say(client, cid)
        assert shown(client, cid) == [(True, None), (True, None)]
    else:
        _decide(client, cid, events, way)
        assert shown(client, cid) == [(False, None), (True, None)]
        assert rate(client, cid, waiting.id, "up") == 404
    last = _stored(client)[1]
    assert rate(client, cid, last.id, "down") == 200
    passed_on(client)
    assert receiver.ratings() == [(last.trace_id, "down")]


def test_tel_11_only_a_finished_answer_is_rated(
    rated: Callable[..., TestClient], fake_llm: FakeLiteLLM
) -> None:
    client = rated()
    cid = _new_conversation(client)
    fake_llm.status = 500
    _say(client, cid)
    question, answer = client.get(f"/api/v1/conversations/{cid}").json()["messages"]
    assert answer["status"] == "failed"
    assert shown(client, cid) == [(False, None)]
    for message in (question["id"], answer["id"], "missing"):
        assert rate(client, cid, message, "up") == 404


# --- who rates, and when nobody does ---------------------------------------------------------


def test_tel_11_only_the_person_rates_their_answers(
    rated: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = rated()
    cid = _new_conversation(client)
    fake_llm.answer = ANSWERS
    _say(client, cid)
    (answer,) = _stored(client)
    # An answer counts in its own conversation alone.
    assert rate(client, _new_conversation(client), answer.id, "up") == 404
    token = client.headers.pop("X-CSRF-Token")
    assert rate(client, cid, answer.id, "up") == 409  # as for every change
    client.headers["X-CSRF-Token"] = token

    client.cookies.set("work_session", _session_for(client, "someone-else", ["work-user"]))
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    assert rate(client, cid, answer.id, "up") == 404
    passed_on(client)
    assert (receiver.rated, _stored(client)[0].rating) == ([], None)


def test_tel_11_in_off_nothing_is_rated(
    rated: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = rated()
    cid = _new_conversation(client)
    fake_llm.answer = ANSWERS
    _say(client, cid)
    switch(client, "off")
    _say(client, cid)
    old, untraced = _stored(client)
    assert shown(client, cid) == [(False, None)] * 2
    assert [rate(client, cid, a.id, "up") for a in (old, untraced)] == [404, 404]
    # On again counts for new answers, as for their traces.
    switch(client, "quality")
    _say(client, cid)
    assert shown(client, cid) == [(False, None), (False, None), (True, None)]
    assert rate(client, cid, old.id, "up") == 404
    passed_on(client)
    assert receiver.rated == []


@pytest.mark.parametrize("missing", ["receiver", "secret"])
def test_tel_11_without_a_receiver_of_ratings_there_are_none(
    mcp_client: Callable[..., TestClient],
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    secret_file: str,
    missing: str,
) -> None:
    if missing == "receiver":
        client = mcp_client(ratings_secret_file=secret_file)
        sign_in(client)
    else:
        client = traced()
    assert client.app.state.work.ratings is None  # type: ignore[attr-defined]
    cid = _new_conversation(client)
    fake_llm.answer = ANSWERS
    _say(client, cid)
    (answer,) = _stored(client)
    assert shown(client, cid) == [(False, None)]
    assert rate(client, cid, answer.id, "up") == 404
    assert (receiver.rated, answer.rating) == ([], None)


def test_tel_11_the_export_has_the_rating_and_it_goes_with_the_conversation(
    rated: Callable[..., TestClient], fake_llm: FakeLiteLLM
) -> None:
    client = rated()
    cid = _new_conversation(client)
    fake_llm.answer = ANSWERS
    _say(client, cid)
    _say(client, cid)
    first, second = _stored(client)
    rate(client, cid, first.id, "down")
    rate(client, cid, second.id, "up")
    rate(client, cid, second.id, "withdrawn")
    document = client.get("/api/v1/me/export").json()
    schema = json.loads(EXPORT_SCHEMA_FILE.read_text(encoding="utf-8"))
    assert list(Draft202012Validator(schema).iter_errors(document)) == []
    (conversation,) = document["conversations"]
    assert [m.get("rating") for m in conversation["messages"]] == [None, "down", None, None]
    assert str(first.trace_id) not in json.dumps(document)
    assert client.delete(f"/api/v1/conversations/{cid}").status_code == 204
    assert _stored(client) == []


# --- the way to the receiver -----------------------------------------------------------------


def test_tel_11_a_receiver_that_hangs_holds_nobody_up(
    rated: Callable[..., TestClient], fake_llm: FakeLiteLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tracing, "CLOSE_SECONDS", 0.2)
    monkeypatch.setattr(ratings, "CLOSE_SECONDS", 0.2)

    async def hang(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(3600)
        raise AssertionError

    client = rated(traces_transport=httpx.MockTransport(hang))
    cid = _new_conversation(client)
    fake_llm.answer = ANSWERS
    _say(client, cid)
    (answer,) = _stored(client)
    began = time.monotonic()
    for rating in ("up", "down", "up"):
        assert rate(client, cid, answer.id, rating) == 200
    assert shown(client, cid) == [(True, "up")]
    client.portal.call(client.app.state.work.ratings.aclose)  # type: ignore[attr-defined,union-attr]
    assert time.monotonic() - began < 3


async def test_tel_11_what_waits_is_bounded_and_sent_after_an_outage(
    receiver: Receiver,
    secret_file: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(ratings, "MAX_WAITING", 2)
    monkeypatch.setattr(ratings, "FIRST_PAUSE", 0.01)
    receiver.status = 503
    sender = RatingSender(URL, secret_file, transport=test_traces.transport(receiver))
    sender.add(TRACE, "up")
    sender.add(OTHER, "up")
    sender.add("a" * 32, "up")  # no room
    sender.add(TRACE, "withdrawn")  # the newest of a trace counts
    assert sender.dropped == 1
    assert not await sender.flush()
    receiver.rated.clear()
    sender.start()
    await until(lambda: len(receiver.rated) >= 3)
    assert set(receiver.ratings()) == {(TRACE, "withdrawn"), (OTHER, "up")}
    receiver.status = 202
    await until(lambda: not sender._waiting)
    await sender.aclose()
    assert sorted(receiver.ratings()[-2:]) == [(OTHER, "up"), (TRACE, "withdrawn")]
    assert [r.getMessage() for r in caplog.records if r.name == "work_bff.ratings"] == [
        "ratings are not taken: status 503"
    ]


async def test_tel_11_a_rating_given_while_the_last_one_is_sent_follows_it(
    receiver: Receiver, secret_file: str
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if not receiver.rated:
            sender.add(TRACE, "down")
        return receiver.handler(request)

    sender = RatingSender(URL, secret_file, transport=httpx.MockTransport(handler))
    sender.add(TRACE, "up")
    assert await sender.flush()
    assert receiver.ratings() == [(TRACE, "up"), (TRACE, "down")]
    await sender.aclose()


async def test_tel_11_a_rating_the_receiver_refuses_does_not_hold_up_the_next(
    receiver: Receiver, secret_file: str
) -> None:
    receiver.status = 400
    sender = RatingSender(URL, secret_file, transport=test_traces.transport(receiver))
    sender.add(TRACE, "up")
    sender.add(OTHER, "up")
    assert await sender.flush()
    assert (len(receiver.rated), sender.dropped) == (2, 2)
    await sender.aclose()


async def test_tel_11_a_rating_the_receiver_always_fails_on_blocks_nobody(
    receiver: Receiver,
    secret_file: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = [0.0]
    monkeypatch.setattr(ratings, "_now", lambda: now[0])
    receiver.failing = {TRACE}
    sender = RatingSender(URL, secret_file, transport=test_traces.transport(receiver))
    sender.add(TRACE, "up")
    sender.add(OTHER, "up")
    assert not await sender.flush()
    assert receiver.ratings() == [(TRACE, "up"), (OTHER, "up")]
    # A new one does not wait for the pause of up to five minutes.
    monkeypatch.setattr(ratings, "FIRST_PAUSE", 300.0)
    receiver.rated.clear()
    sender.start()
    await until(lambda: len(receiver.rated) == 1)
    now[0] = 3000.0
    sender.add(OTHER, "down")
    await until(lambda: (OTHER, "down") in receiver.ratings())
    await until(lambda: list(sender._waiting) == [TRACE])
    # After an hour it is dropped; the log names it once, and no trace.
    receiver.rated.clear()
    now[0] = 3601.0
    sender.add(OTHER, "up")
    await until(lambda: not sender._waiting)
    await sender.aclose()
    assert receiver.ratings() == [(OTHER, "up")]
    assert sender.dropped == 1
    assert [r.getMessage() for r in caplog.records if r.name == "work_bff.ratings"] == [
        "ratings are not taken: status 500",
        "1 ratings dropped: not taken for too long",
    ]


async def test_tel_11_a_receiver_that_fails_on_everything_gets_a_pause(
    receiver: Receiver, secret_file: str
) -> None:
    receiver.status = 500
    sender = RatingSender(URL, secret_file, transport=test_traces.transport(receiver))
    traces = [f"{n:032x}" for n in range(1, 6)]
    for trace in traces:
        sender.add(trace, "up")
    assert not await sender.flush()
    assert [t for t, _ in receiver.ratings()] == traces[:3]
    receiver.rated.clear()
    assert not await sender.flush()
    assert [t for t, _ in receiver.ratings()] == [*traces[3:], traces[0]]
    await sender.aclose()


def test_tel_11_rating_goes_on_while_the_platform_is_halted(
    rated: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / "state"
    _halt(folder, active=False)
    monkeypatch.setenv("PAPAIA_HALT_DIR", str(folder))
    client = rated()
    cid = _new_conversation(client)
    fake_llm.answer = ANSWERS
    _say(client, cid)
    (answer,) = _stored(client)
    _halt(folder, active=True)
    question = client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Hallo"})
    assert question.status_code == 503
    assert rate(client, cid, answer.id, "up") == 200
    passed_on(client)
    assert receiver.ratings() == [(answer.trace_id, "up")]


def test_tel_11_the_page_is_told_that_ratings_are_kept_back(
    rated: Callable[..., TestClient], traced: Callable[..., TestClient], tmp_path: Path
) -> None:
    secret = tmp_path / "other-secret"
    client = rated(ratings_secret_file=str(secret))
    assert telemetry(client.get(PATH)) == {"mode": "quality", "ratings_resting": True}
    secret.write_text("too short", encoding="ascii")
    assert telemetry(client.get(PATH)) == {"mode": "quality", "ratings_resting": True}
    secret.write_text(SECRET, encoding="ascii")
    assert telemetry(client.get(PATH)) == {"mode": "quality"}
    # Without the setting there is nothing to tell.
    assert telemetry(traced().get(PATH)) == {"mode": "quality"}


async def test_tel_11_switching_off_drops_what_waits_and_cuts_off_the_request(
    receiver: Receiver, secret_file: str
) -> None:
    reached, hanging = asyncio.Event(), True

    async def handler(request: httpx.Request) -> httpx.Response:
        if hanging:
            reached.set()
            await asyncio.sleep(3600)
        return receiver.handler(request)

    sender = RatingSender(URL, secret_file, transport=httpx.MockTransport(handler))
    sender.start()
    sender.add(TRACE, "up")
    sender.add(OTHER, "up")
    await asyncio.wait_for(reached.wait(), 5)
    await asyncio.wait_for(sender.discard(), 1)
    hanging = False
    assert await sender.flush()
    assert receiver.rated == []
    # And it goes on with what comes after that.
    sender.add(OTHER, "down")
    await until(lambda: bool(receiver.rated))
    await sender.aclose()
    assert receiver.ratings() == [(OTHER, "down")]


def test_tel_11_the_switch_reaches_the_ratings(
    rated: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = rated()
    cid = _new_conversation(client)
    fake_llm.answer = ANSWERS
    _say(client, cid)
    receiver.status = 503
    assert rate(client, cid, _stored(client)[0].id, "up") == 200
    passed_on(client)
    receiver.rated.clear()
    receiver.status = 202
    switch(client, "off")
    passed_on(client)
    assert receiver.rated == []


async def test_tel_11_the_sign_in_is_its_own_and_never_logged(
    tls_receiver: tuple[str, Path, list[bytes]], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    url, ca, heads = tls_receiver
    file = tmp_path / "secret"
    for name in ("httpx", "httpcore", "work_bff.ratings"):
        caplog.set_level(logging.DEBUG, logger=name)
    tracer = Tracer(Sender(url, ca_file=str(ca)))
    assert open_ratings(tracer, url, str(ca), None) is None
    assert open_ratings(Tracer(), url, str(ca), str(file)) is None
    sender = open_ratings(tracer, url, str(ca), str(file))
    assert sender is not None
    sender.add(TRACE, "up")
    assert not await sender.flush()  # no file yet
    file.write_text("short", encoding="ascii")
    assert not await sender.flush()
    assert heads == []
    # A new secret needs no restart, and the rating still goes.
    file.write_text(f"{SECRET}\n", encoding="ascii")
    assert await sender.flush()
    await sender.aclose()
    await tracer.aclose()
    (head,) = heads
    token = base64.b64encode(f"work:{SECRET}".encode()).decode()
    assert head.startswith(b"POST /v1/ratings HTTP/1.1\r\n")
    assert f"Authorization: Basic {token}".encode() in head
    assert "WORK_RATINGS_SECRET_FILE cannot be used" in caplog.text
    for word in (SECRET, token, TRACE):
        assert word not in caplog.text
