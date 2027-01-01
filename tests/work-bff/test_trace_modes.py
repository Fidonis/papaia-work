"""The mode of the traces for the installation (`work_bff.trace_mode`): off or quality."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import test_traces
from conftest import FakeLiteLLM, audit_rows, delta
from mcpfakes import FakeMcpServer
from test_files import stored
from test_mcp import _new_conversation, _say, sign_in
from test_traces import (
    ANSWERS,
    CHAT,
    DELETES,
    MARKER,
    SEARCHES,
    URL,
    USAGE,
    Hanging,
    Receiver,
    _decide,
    _started,
    _stored,
    assert_one_trace,
    brief,
    drained,
    flush,
    prepared,
    streamed,
    transport,
)
from work_bff import tracing
from work_bff.db import Database
from work_bff.engine.turns import recover_interrupted
from work_bff.tracing import Sender, Tracer

issuer, qdrant, router = test_traces.issuer, test_traces.qdrant, test_traces.router
services_file, mcp_client = test_traces.services_file, test_traces.mcp_client
receiver, papaia_chat = test_traces.receiver, test_traces.papaia_chat
traced, db, tracer = test_traces.traced, test_traces.db, test_traces.tracer

PATH = "/api/v1/admin/telemetry"
PAGE = "/admin/telemetry"


def telemetry(response: httpx.Response) -> dict[str, Any]:
    """Without the word that there is debug of all conversations, which has its own tests."""
    found: dict[str, Any] = response.json()
    assert found.pop("central_debug") == "on"
    assert found.pop("exclusion") is True
    # And without what is said of deletions while the secret for them is not set.
    assert found.pop("deletions_resting") is True
    found.pop("deletions_open", None)
    return found


def switch(client: TestClient, mode: str) -> None:
    response = client.put(PATH, json={"mode": mode})
    assert response.status_code == 200, response.text
    assert telemetry(response) == {"mode": mode}


def _marked_answer(client: TestClient, fake_llm: FakeLiteLLM, qdrant: FakeMcpServer) -> None:
    """An answer with the marker in the title, the question, a file, both tool calls, a tool
    result and the answer itself."""
    cid = _started(client)
    client.patch(f"/api/v1/conversations/{cid}", json={"title": MARKER})
    file = stored(client, cid, f"{MARKER}.txt", f"Inhalt {MARKER}".encode())
    qdrant.result_text = MARKER
    answer = [delta(MARKER, reasoning=MARKER), USAGE, "[DONE]"]
    fake_llm.queue = [SEARCHES, DELETES, answer]
    response = client.post(
        f"/api/v1/conversations/{cid}/messages",
        json={"content": f"{MARKER}?", "files": [file["id"]]},
    )
    _decide(client, cid, test_traces.read_events(response), "confirm")
    # The marker did reach the model: it is in the workplace, title and file included.
    assert client.get(f"/api/v1/conversations/{cid}").json()["title"] == MARKER
    assert f"Inhalt {MARKER}" in str(fake_llm.requests)


def test_tel_04_in_quality_the_marker_is_nowhere(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
) -> None:
    client = traced(file_data_class="internal")
    assert telemetry(client.get(PATH)) == {"mode": "quality"}
    _marked_answer(client, fake_llm, qdrant)
    flush(client)
    spans = receiver.spans()
    assert [brief(s) for s in spans] == [
        ("work.turn", "ok"),
        CHAT,
        ("execute_tool", "search", "ok"),
        CHAT,
        ("execute_tool", "delete_collection", "ok"),
        CHAT,
    ]
    assert {s["attributes"]["papaia.mode"] for s in spans} == {"quality"}
    assert MARKER.lower() not in receiver.text().lower()


def test_tel_10_in_off_nothing_arrives(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
) -> None:
    client = traced(file_data_class="internal")
    switch(client, "off")
    _marked_answer(client, fake_llm, qdrant)
    flush(client)
    assert receiver.requests == []
    assert {(a.trace_id, a.trace_period) for a in _stored(client)} == {(None, None)}


@pytest.mark.parametrize("on_again", [False, True])
@pytest.mark.parametrize("way", ["confirm", "decline", "message"])
def test_tel_10_an_answer_that_waits_ends_with_the_switch(
    traced: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    way: str,
    on_again: bool,
) -> None:
    client = traced()
    cid = _started(client)
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    flush(client)
    assert [brief(s) for s in receiver.spans()] == [CHAT]
    waiting = _stored(client)[0].trace_id
    receiver.requests.clear()

    switch(client, "off")
    if on_again:
        switch(client, "quality")
    if way == "message":
        _say(client, cid)
    else:
        _decide(client, cid, events, way)
    flush(client)
    spans = receiver.spans()
    # The id of what was sent before stays with the answer, so that it can be named.
    assert _stored(client)[0].trace_id == waiting
    if way == "message" and on_again:
        assert [brief(s) for s in spans] == [("work.turn", "ok"), CHAT]
        assert assert_one_trace(spans)["traceId"] != waiting
    else:
        assert spans == []


def test_tel_10_switching_on_again_counts_for_new_answers(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    """Also for one that began in off and waits: its second half is no answer of its own."""
    client = traced()
    cid = _started(client)
    switch(client, "off")
    fake_llm.queue = [DELETES, ANSWERS, ANSWERS]
    events = _say(client, cid)
    switch(client, "quality")
    _decide(client, cid, events, "confirm")
    flush(client)
    assert receiver.requests == []
    _say(client, cid)
    flush(client)
    assert [brief(s) for s in receiver.spans()] == [("work.turn", "ok"), CHAT]


@pytest.mark.parametrize("on_again", [False, True])
async def test_tel_10_an_answer_under_way_ends_with_the_switch(
    db: Database, tracer: Tracer, receiver: Receiver, on_again: bool
) -> None:
    events = streamed(db, await prepared(db, tracer), Hanging())
    while b"text.delta" not in await anext(events):
        pass
    await tracer.switch("off", 2)
    if on_again:
        await tracer.switch("quality", 3)
    await events.aclose()  # type: ignore[attr-defined]
    assert await drained(tracer, receiver) == []
    # Neither does one that was cut off by the end of the process.
    await prepared(db, tracer)
    await tracer.switch("off" if not on_again else "quality", 4)
    assert await recover_interrupted(db.sessionmaker, tracer) == 1
    assert await drained(tracer, receiver) == []


async def test_tel_10_a_switch_before_the_answer_is_stored(
    db: Database, tracer: Tracer, receiver: Receiver
) -> None:
    """The choice of tool servers was measured, its spans wait for the answer."""
    trace = tracer.start()
    trace.chat("m").end(tracing.OK)
    await tracer.switch("off", 2)
    trace.release()
    trace.end(tracing.OK)
    assert await drained(tracer, receiver) == []


async def test_tel_10_nothing_leaves_the_queue_after_the_switch(
    receiver: Receiver, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Neither what waits nor the rest of a request that is under way."""
    monkeypatch.setattr(tracing, "MAX_BATCH", 1)
    reached, hanging = asyncio.Event(), True

    async def handler(request: httpx.Request) -> httpx.Response:
        if hanging:
            reached.set()
            await asyncio.sleep(3600)
        return receiver.handler(request)

    sender = Sender(URL, transport=httpx.MockTransport(handler))
    tracer = Tracer(sender)

    def answer() -> None:
        trace = tracer.start()
        trace.release()
        trace.tool("search").end(tracing.OK)
        trace.end(tracing.OK)

    answer()
    sending = asyncio.create_task(sender.flush())
    await asyncio.wait_for(reached.wait(), 5)
    began = time.monotonic()
    await tracer.switch("off", 2)
    assert time.monotonic() - began < 1
    await asyncio.wait_for(sending, 1)
    hanging = False
    await sender.flush()
    assert receiver.requests == []
    # Nothing was lost to an outage.
    assert (sender.dropped, caplog.records) == (0, [])

    await tracer.switch("quality", 3)
    answer()
    await sender.aclose()
    assert len(receiver.spans()) == 2


def test_tel_10_the_mode_outlives_a_restart(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, tmp_path: Path
) -> None:
    database = f"sqlite+aiosqlite:///{tmp_path / 'modes.db'}"
    client = traced(database_url=database)
    cid = _started(client)
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    flush(client)
    receiver.requests.clear()
    switch(client, "off")

    client = traced(database_url=database)
    assert telemetry(client.get(PATH)) == {"mode": "off"}
    switch(client, "quality")
    client = traced(database_url=database)
    assert telemetry(client.get(PATH)) == {"mode": "quality"}
    _decide(client, cid, events, "confirm")
    flush(client)
    assert receiver.requests == []
    _say(client, _new_conversation(client))
    flush(client)
    assert_one_trace(receiver.spans())


# --- who may set it --------------------------------------------------------------------------


def test_tel_10_every_change_is_one_audit_row(traced: Callable[..., TestClient]) -> None:
    client = traced()
    for mode in ("quality", "off", "off", "quality"):
        switch(client, mode)
    for refused in ({"mode": "debug"}, {"mode": "off", "until": 1}, {}):
        assert client.put(PATH, json=refused).status_code == 422
    rows = [r for r in audit_rows(client) if "trace_mode" in r["operation"]]
    assert [(r["operation"], r["effect"], r["result"]) for r in rows] == [
        ("set_trace_mode_off", "write", "allowed"),
        ("set_trace_mode_quality", "write", "allowed"),
    ]
    assert {r["sub"] for r in rows} == {"dev-user"}
    assert rows[0]["object_ref"] == {"type": "setting", "id": "trace_mode"}


def _seen(client: TestClient) -> tuple[Any, ...]:
    """What the API and the page answer, and whether the front end is told of them."""
    pages = [p["path"] for p in client.get("/api/v1/frame").json()["pages"]]
    return (
        client.get(PATH).status_code,
        client.put(PATH, json={"mode": "off"}).status_code,
        client.get(PAGE).status_code,
        PAGE in pages,
        client.get("/api/v1/me").json()["telemetry"],
    )


def test_tel_04_only_administrators_see_and_change_it(traced: Callable[..., TestClient]) -> None:
    client = traced()
    assert _seen(client) == (200, 200, 200, True, True)
    switch(client, "quality")
    sign_in(client, admin=False)
    assert _seen(client) == (403, 403, 404, False, False)
    sign_in(client)
    assert telemetry(client.get(PATH)) == {"mode": "quality"}
    del client.headers["X-CSRF-Token"]
    assert client.put(PATH, json={"mode": "off"}).status_code == 409  # as for every change


def test_tel_04_without_a_receiver_there_is_nothing_to_set(
    mcp_client: Callable[..., TestClient],
) -> None:
    client = mcp_client()
    sign_in(client)
    assert _seen(client) == (404, 404, 404, False, False)
    assert not [r for r in audit_rows(client) if "trace_mode" in r["operation"]]
    sign_in(client, admin=False)
    assert client.get(PATH).status_code == 403


def test_a_receiver_without_a_secret_is_logged_at_the_start(
    caplog: pytest.LogCaptureFixture, receiver: Receiver
) -> None:
    async def opened(url: str, secret: str | None) -> list[str]:
        caplog.clear()
        found = tracing.open_tracer(url, None, secret, tuple, transport=transport(receiver))
        await found.aclose()
        return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]

    warning = "traces are sent without a sign-in: WORK_TRACES_SECRET_FILE is not set"
    assert asyncio.run(opened(URL, None)) == [warning]
    assert asyncio.run(opened(URL, "/run/secrets/traces")) == []
    assert asyncio.run(opened("", None)) == []


def test_tel_10_the_page_is_told_which_file_keeps_the_traces_back(
    traced: Callable[..., TestClient], receiver: Receiver, tmp_path: Path
) -> None:
    client = traced(traces_ca_file=str(tmp_path / "missing.crt"))
    assert telemetry(client.get(PATH)) == {"mode": "quality", "resting": "ca_file"}
    secret = tmp_path / "secret"
    client = traced(traces_secret_file=str(secret))
    assert telemetry(client.get(PATH)) == {"mode": "quality", "resting": "secret_file"}
    # It is read for each request: putting it right is enough.
    secret.write_text("s" * 32, encoding="ascii")
    assert telemetry(client.get(PATH)) == {"mode": "quality"}
    assert client.put(PATH, json={"mode": "off", "resting": None}).status_code == 422
