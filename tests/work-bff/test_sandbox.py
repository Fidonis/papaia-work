"""Code execution and documents in the core's sandbox, as a tool server of the workplace."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from sqlalchemy import select

import test_mcp
from conftest import FakeLiteLLM, delta
from mcpfakes import FakeMcpServer, Router, exchanged_for, tool, tool_call
from test_mcp import (
    _new_conversation,
    _say,
    admin_servers,
    approve,
    catalogue,
    entry,
    operation,
    qdrant_entry,
    sign_in,
    write_catalogue,
)
from work_bff.db import MessageToolFile
from work_bff.mcp import sandbox
from work_bff.me.declaration import EXPORT_SCHEMA_FILE

issuer, qdrant, mcp_client = test_mcp.issuer, test_mcp.qdrant, test_mcp.mcp_client

# `run_code_online` writes (it reaches the network), so the person confirms it.
TOOLS = ["run_code", "run_code_online", "list_files", "create_document", "compare_documents"]
RUN = "sandbox-code__run_code"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


class FakeSandbox:
    """The MCP endpoint and the file endpoints of the sandbox, sessions in memory."""

    def __init__(self) -> None:
        tools = [tool(name, read_only=name != "run_code_online") for name in TOOLS]
        # As the sandbox lists it: the words of the report follow `language`.
        tools[TOOLS.index("compare_documents")]["inputSchema"] = {
            "type": "object",
            "properties": {
                "old": {"type": "string"},
                "new": {"type": "string"},
                "language": {"enum": ["de", "en"]},
            },
        }
        self.mcp = FakeMcpServer(
            tools,
            check=exchanged_for("mcp-sandbox"),
            instructions="",
        )
        self.mcp.respond = self.answer
        # Session id -> name -> entry with `data`.
        self.sessions: dict[str, dict[str, dict[str, Any]]] = {}
        self.uploads: list[tuple[str, str, str]] = []  # session, name, data class
        # What the next run writes: name -> bytes.
        self.writes: dict[str, bytes] = {}
        self.payload: dict[str, Any] | None = None
        # The class the sandbox names for what a run returns and writes.
        self.answer_class = "professional_secret"
        self.refuse: set[str] = set()
        # The next call answers as an error of the tool.
        self.fails = False
        # The file endpoints refuse: too much at once.
        self.busy = False
        self._ids = 0

    def put(self, session: str, name: str, data: bytes, data_class: str) -> dict[str, Any]:
        self._ids += 1
        found = {
            "file_id": f"f_{self._ids}",
            "name": name,
            "size": len(data),
            "media_type": "application/octet-stream",
            "sha256": hashlib.sha256(data).hexdigest(),
            "data_class": data_class,
            "data": data,
        }
        self.sessions.setdefault(session, {})[name] = found
        return found

    def answer(self, name: str, authorization: str | None) -> dict[str, Any]:
        session = self.mcp.metas[-1]["papaia/session"]
        if self.payload is not None:
            payload = self.payload
        else:
            made = [self.put(session, n, d, self.answer_class) for n, d in self.writes.items()]
            payload = {
                "ok": True,
                "status": "finished",
                "exit_code": 0,
                "stdout": "42\n",
                "stderr": "",
                "files": [{k: v for k, v in f.items() if k != "data"} for f in made],
            }
        return {
            "content": [{"type": "text", "text": json.dumps(payload)}],
            "structuredContent": payload,
            "isError": self.fails,
            "_meta": {"papaia/data_class": self.answer_class},
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        if not request.url.path.startswith("/files"):
            return self.mcp.handler(request)
        if not exchanged_for("mcp-sandbox")(request.headers.get("authorization")):
            return httpx.Response(401, json={"code": "PK-AUTH-001"})
        # The class of a route limits no file request of the workplace.
        assert "x-papaia-route-class" not in request.headers
        if self.busy and request.method == "GET":
            return httpx.Response(429, json={"code": "PK-RATE-001"})
        session = request.headers["x-papaia-session"]
        files = self.sessions.get(session, {})
        file_id = request.url.path.removeprefix("/files").lstrip("/")
        if request.method == "POST":
            name = request.url.params["name"]
            data_class = request.headers["x-papaia-data-class"]
            if name in self.refuse:
                return httpx.Response(422, json={"code": "PK-INPUT-001"})
            self.uploads.append((session, name, data_class))
            found = self.put(session, name, request.content, data_class)
            return httpx.Response(201, json={k: v for k, v in found.items() if k != "data"})
        if not file_id:
            listed = [{k: v for k, v in f.items() if k != "data"} for f in files.values()]
            return httpx.Response(200, json={"files": listed})
        for found in files.values():
            if found["file_id"] == file_id:
                return httpx.Response(200, content=found["data"])
        return httpx.Response(404, json={"code": "PK-ACCESS-001"})


@pytest.fixture
def box() -> FakeSandbox:
    return FakeSandbox()


@pytest.fixture
def router(qdrant: FakeMcpServer, box: FakeSandbox) -> Router:
    router = Router()
    router.add("qdrant-mcp", qdrant.handler)
    router.add("mcp-sandbox", box.handler)
    return router


def sandbox_entry() -> dict[str, Any]:
    return entry(
        "sandbox.code",
        "https://mcp-sandbox:8443/mcp",
        provider="core:sandbox-mcp",
        audience="mcp-sandbox",
        operations=[
            operation("run_code_online", "write")
            if name == "run_code_online"
            else operation(name, data_class="professional_secret")
            for name in TOOLS
        ],
    )


@pytest.fixture
def services_file(tmp_path: Path) -> Path:
    path = tmp_path / "services.json"
    write_catalogue(path, catalogue(qdrant_entry(), sandbox_entry()))
    return path


def started(mcp_client: Callable[..., TestClient], **overrides: Any) -> TestClient:
    client = mcp_client(sandbox_server="sandbox.code", **overrides)
    sign_in(client)
    approve(client, "sandbox-code", TOOLS)
    return client


def upload(client: TestClient, cid: str, name: str, data: bytes) -> str:
    response = client.post(
        f"/api/v1/conversations/{cid}/files",
        content=data,
        headers={"Content-Type": "application/octet-stream", "X-File-Name": quote(name, safe="")},
    )
    assert "file.stored" in response.text, response.text
    stored = response.text.split("data: ", 1)[1].split("\n", 1)[0]
    return str(json.loads(stored)["id"])


def ask(
    client: TestClient,
    fake_llm: FakeLiteLLM,
    cid: str,
    files: list[str] | None = None,
    call: str = RUN,
    arguments: dict[str, Any] | None = None,
    locale: str = "de",
) -> list[tuple[str, Any]]:
    fake_llm.queue = [
        [tool_call(call, arguments or {"code": "print(6 * 7)"}), "[DONE]"],
        [delta("Das Ergebnis ist 42."), "[DONE]"],
    ]
    body = {"content": "Rechne", "locale": locale, "files": files or []}
    response = client.post(f"/api/v1/conversations/{cid}/messages", json=body)
    assert response.status_code == 200, response.text
    return list(test_mcp.read_events(response))


def event(events: list[tuple[str, Any]], name: str) -> dict[str, Any]:
    return next(data for event_name, data in events if event_name == name)


def stored_line(client: TestClient, cid: str) -> dict[str, Any]:
    messages = client.get(f"/api/v1/conversations/{cid}").json()["messages"]
    return [line for m in messages for line in m["tools"]][-1]


def selection(client: TestClient, cid: str) -> list[str]:
    items = client.get(f"/api/v1/conversations/{cid}/servers").json()["items"]
    return [item["server_id"] for item in items]


def test_a_new_conversation_starts_with_code_execution_and_it_can_be_switched_off(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM
) -> None:
    client = started(mcp_client)
    box_id = str(admin_servers(client)["sandbox-code"]["id"])
    assert admin_servers(client)["sandbox-code"]["default_on"] is True
    cid = _new_conversation(client)
    assert box_id in selection(client, cid)
    _say(client, cid)
    offered = [t["function"]["name"] for t in fake_llm.requests[-1]["tools"]]
    assert RUN in offered
    system = fake_llm.requests[-1]["messages"][0]["content"]
    assert "Es gibt kein Netz" in system
    others = [s for s in selection(client, cid) if s != box_id]
    body = {"items": [{"server_id": s, "tools": None} for s in others]}
    assert client.put(f"/api/v1/conversations/{cid}/servers", json=body).status_code == 200
    _say(client, cid, "Noch einmal")
    offered = [t["function"]["name"] for t in fake_llm.requests[-1].get("tools", [])]
    assert RUN not in offered
    assert "Es gibt kein Netz" not in fake_llm.requests[-1]["messages"][0]["content"]


def test_a_run_gets_the_files_and_gives_its_results_to_the_person(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, box: FakeSandbox
) -> None:
    client = started(mcp_client)
    cid = _new_conversation(client)
    file_id = upload(client, cid, "zahlen.csv", b"a;b\n1;2\n")
    box.writes = {"diagramm.png": PNG, "summe.txt": b"3\n"}
    events = ask(client, fake_llm, cid, [file_id])

    # The file went into the session of the conversation, with the class of files.
    assert box.uploads == [(cid, "zahlen.csv", "professional_secret")]
    assert box.mcp.metas[-1]["papaia/session"] == cid
    assert box.mcp.calls[-1] == ("run_code", {"code": "print(6 * 7)"})
    # The model got the output; the browser got output and files.
    result = next(m for m in fake_llm.requests[-1]["messages"] if m["role"] == "tool")
    assert '"stdout": "42\\n"' in result["content"]
    finished = event(events, "tool.finished")
    view = finished["sandbox"]
    assert view["run"]["stdout"] == "42\n"
    assert [(f["name"], f["picture"]) for f in view["files"]] == [
        ("diagramm.png", True),
        ("summe.txt", False),
    ]
    line = stored_line(client, cid)
    assert line["sandbox"] == view
    assert line["data_class"] == "professional_secret"

    picture, text = view["files"]
    base = f"/api/v1/conversations/{cid}/results"
    download = client.get(f"{base}/{text['id']}")
    assert download.content == b"3\n"
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["content-type"] == "application/octet-stream"
    shown = client.get(f"{base}/{picture['id']}/picture")
    assert (shown.content, shown.headers["content-type"]) == (PNG, "image/png")
    assert shown.headers["content-security-policy"] == "default-src 'none'; sandbox"
    # A text is never shown as a picture, and a file only in its own conversation.
    assert client.get(f"{base}/{text['id']}/picture").status_code == 404
    other = _new_conversation(client)
    assert client.get(f"/api/v1/conversations/{other}/results/{text['id']}").status_code == 404


def test_a_session_gets_what_it_lacks_and_a_written_file_replaces_the_upload(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, box: FakeSandbox
) -> None:
    client = started(mcp_client)
    cid = _new_conversation(client)
    file_id = upload(client, cid, "daten.csv", b"alt\n")
    box.writes = {"daten.csv": b"neu\n"}
    ask(client, fake_llm, cid, [file_id])
    assert [name for _, name, _ in box.uploads] == ["daten.csv"]

    # Nothing is uploaded again while the session holds the newest version.
    box.writes = {}
    ask(client, fake_llm, cid)
    assert len(box.uploads) == 1

    # The session expired: what the run wrote goes back, not the upload it replaced.
    box.sessions.clear()
    ask(client, fake_llm, cid)
    assert [name for _, name, _ in box.uploads] == ["daten.csv", "daten.csv"]
    assert box.sessions[cid]["daten.csv"]["data"] == b"neu\n"


def test_two_uploads_of_one_name_stay_two_files(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, box: FakeSandbox
) -> None:
    client = started(mcp_client)
    cid = _new_conversation(client)
    first = upload(client, cid, "vertrag.txt", b"Laufzeit 12 Monate.\n")
    second = upload(client, cid, "vertrag.txt", b"Laufzeit 24 Monate.\n")
    box.payload = {
        "ok": True,
        "summary": {"added": 0, "removed": 0, "changed": 1, "unchanged": 0},
        "changes": [
            {
                "type": "changed",
                "old_position": 1,
                "new_position": 1,
                "old_text": "Laufzeit 12 Monate.",
                "new_text": "Laufzeit 24 Monate.",
                "words": [["equal", "Laufzeit "], ["delete", "12"], ["insert", "24"]],
            },
            {"type": "invented"},
        ],
        "truncated": False,
    }
    events = ask(
        client,
        fake_llm,
        cid,
        [first, second],
        call="sandbox-code__compare_documents",
        arguments={"old": "vertrag.txt", "new": "vertrag (2).txt"},
    )
    assert [name for _, name, _ in box.uploads] == ["vertrag.txt", "vertrag (2).txt"]
    assert box.sessions[cid]["vertrag (2).txt"]["data"] == b"Laufzeit 24 Monate.\n"
    comparison = event(events, "tool.finished")["sandbox"]["comparison"]
    assert comparison["summary"] == {"added": 0, "removed": 0, "changed": 1}
    assert [c["type"] for c in comparison["changes"]] == ["changed"]
    assert comparison["changes"][0]["words"][1] == ["delete", "12"]


def test_a_run_is_held_at_the_class_of_the_chat(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, box: FakeSandbox
) -> None:
    """The sandbox classes a run without files as internal whatever its code carries: the chat
    keeps its class, so the network stays out of reach and what the run wrote is classed with it."""
    online = "sandbox-code__run_code_online"
    client = started(mcp_client, text_data_class="confidential")
    cid = _new_conversation(client)
    box.answer_class = "internal"
    box.writes = {"notiz.txt": b"Gehalt\n"}
    events = ask(client, fake_llm, cid)
    for request in fake_llm.requests[-2:]:
        offered = [t["function"]["name"] for t in request["tools"]]
        assert RUN in offered
        assert online not in offered
    assert event(events, "tool.finished")["data_class"] == "confidential"

    # A new session gets the written file with the class of the chat.
    box.sessions.clear()
    box.writes = {}
    ask(client, fake_llm, cid)
    assert box.uploads == [(cid, "notiz.txt", "confidential")]

    # Called all the same, the tool with network does not run and asks for no confirmation.
    calls = len(box.mcp.calls)
    events = ask(client, fake_llm, cid, call=online)
    assert "confirm.requested" not in [name for name, _ in events]
    assert len(box.mcp.calls) == calls


def test_a_run_with_network_waits_for_the_person_and_then_shows_the_same(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, box: FakeSandbox
) -> None:
    client = started(mcp_client, text_data_class="internal", file_data_class="internal")
    cid = _new_conversation(client)
    file_id = upload(client, cid, "liste.csv", b"a\n")
    box.writes = {"kurse.txt": b"1,1\n"}
    events = ask(client, fake_llm, cid, [file_id], call="sandbox-code__run_code_online")
    requested = event(events, "confirm.requested")
    assert (box.mcp.calls, box.uploads) == ([], [])

    fake_llm.queue = [[delta("Erledigt."), "[DONE]"]]
    response = client.post(
        f"/api/v1/conversations/{cid}/actions/{requested['action_id']}",
        json={"decision": "confirm"},
    )
    finished = event(list(test_mcp.read_events(response)), "tool.finished")
    assert [name for _, name, _ in box.uploads] == ["liste.csv"]
    assert box.mcp.metas[-1]["papaia/session"] == cid
    view = finished["sandbox"]
    assert [f["name"] for f in view["files"]] == ["kurse.txt"]
    assert stored_line(client, cid)["sandbox"] == view


def test_a_long_output_is_shortened_and_still_shown_later(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, box: FakeSandbox
) -> None:
    client = started(mcp_client, mcp_result_chars=4000)
    cid = _new_conversation(client)
    box.payload = {
        "ok": True,
        "status": "finished",
        "exit_code": 0,
        "stdout": "Zeile\n" * 4000,
        "stderr": "",
        "files": [],
    }
    events = ask(client, fake_llm, cid)
    view = event(events, "tool.finished")["sandbox"]
    assert view["run"]["truncated"] is True
    assert view["run"]["stdout"].startswith("Zeile\n")
    assert stored_line(client, cid)["sandbox"] == view
    result = next(m for m in fake_llm.requests[-1]["messages"] if m["role"] == "tool")
    assert '"stdout_truncated": true' in result["content"]


def test_a_long_comparison_loses_changes_but_stays_readable() -> None:
    change = {"type": "added", "new_position": 1, "new_text": "x" * 500, "words": []}
    text = sandbox.fitted({"ok": True, "changes": [change] * 100, "truncated": False}, 5000)
    assert len(text) <= 5000
    shown = sandbox.display("compare_documents", text, [])
    assert shown["comparison"]["truncated"] is True
    assert 0 < len(shown["comparison"]["changes"]) < 100


def test_a_file_the_sandbox_refuses_is_named_to_the_model(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, box: FakeSandbox
) -> None:
    client = started(mcp_client)
    cid = _new_conversation(client)
    file_id = upload(client, cid, "gross.txt", b"x\n")
    box.refuse = {"gross.txt"}
    events = ask(client, fake_llm, cid, [file_id])
    view = event(events, "tool.finished")["sandbox"]
    assert view["skipped"] == [{"code": "file_not_passed_limit", "file": "gross.txt"}]
    result = next(m for m in fake_llm.requests[-1]["messages"] if m["role"] == "tool")
    assert "gross.txt" in result["content"]

    # A call the tool answers with an error names it as well.
    box.fails = True
    box.payload = {"ok": False, "reason": "missing_file", "detail": "not there"}
    compare = "sandbox-code__compare_documents"
    ask(client, fake_llm, cid, call=compare, arguments={"old": "gross.txt", "new": "gross.txt"})
    result = [m for m in fake_llm.requests[-1]["messages"] if m["role"] == "tool"][-1]
    assert "missing_file" in result["content"]
    assert "file_not_passed_limit" in result["content"]


@pytest.mark.parametrize(
    ("locale", "said", "expected"),
    [("de", {}, "de"), ("en", {}, "en"), ("en", {"language": "de"}, "de")],
)
def test_the_report_of_a_comparison_is_in_the_person_s_language(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    box: FakeSandbox,
    locale: str,
    said: dict[str, str],
    expected: str,
) -> None:
    client = started(mcp_client)
    cid = _new_conversation(client)
    arguments = {"old": "a.txt", "new": "b.txt", **said}
    call = "sandbox-code__compare_documents"
    ask(client, fake_llm, cid, call=call, arguments=arguments, locale=locale)
    assert box.mcp.calls[-1] == ("compare_documents", {**arguments, "language": expected})


def test_the_step_after_a_decision_keeps_the_person_s_language(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, box: FakeSandbox
) -> None:
    client = started(mcp_client, text_data_class="internal")
    cid = _new_conversation(client)
    events = ask(client, fake_llm, cid, call="sandbox-code__run_code_online")
    action = event(events, "confirm.requested")["action_id"]

    fake_llm.queue = [
        [tool_call("sandbox-code__compare_documents", {"old": "a.txt", "new": "b.txt"}), "[DONE]"],
        [delta("Erledigt."), "[DONE]"],
    ]
    response = client.post(
        f"/api/v1/conversations/{cid}/actions/{action}",
        json={"decision": "confirm", "locale": "en"},
    )
    assert response.status_code == 200, response.text
    list(test_mcp.read_events(response))
    assert box.mcp.calls[-1][1]["language"] == "en"


@pytest.mark.parametrize(
    ("where", "code", "advice"),
    [
        ("run", "PK-RATE-001", "busy"),
        ("files", "PK-RATE-001", "busy"),
        ("run", "PK-INPUT-001", "Correct the arguments"),
        ("run", "PK-UPSTREAM-001", "not available"),
        ("run", "PK-HALT-001", "Do not call it again"),
    ],
)
def test_a_refusal_of_the_sandbox_is_told_with_its_code(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    box: FakeSandbox,
    where: str,
    code: str,
    advice: str,
) -> None:
    client = started(mcp_client)
    cid = _new_conversation(client)
    if where == "run":
        box.mcp.call_error = {"code": -32000, "message": "refused", "data": {"code": code}}
        files = []
    else:
        box.busy = True
        files = [upload(client, cid, "liste.csv", b"a\n")]
    events = ask(client, fake_llm, cid, files)
    assert event(events, "tool.finished")["error"] == code
    result = next(m for m in fake_llm.requests[-1]["messages"] if m["role"] == "tool")
    assert code in result["content"] and advice in result["content"]


def test_two_runs_of_one_answer_go_one_after_the_other(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, box: FakeSandbox
) -> None:
    client = started(mcp_client)
    cid = _new_conversation(client)
    first = tool_call(RUN, {"code": "print(1)"}, call_id="call_a")
    second = tool_call(RUN, {"code": "print(2)"}, call_id="call_b")
    second["choices"][0]["delta"]["tool_calls"][0]["index"] = 1
    fake_llm.queue = [[first, second, "[DONE]"], [delta("Fertig."), "[DONE]"]]
    body = {"content": "Rechne", "locale": "de"}
    response = client.post(f"/api/v1/conversations/{cid}/messages", json=body)
    names = [name for name, _ in test_mcp.read_events(response)]
    assert [n for n in names if n.startswith("tool.")] == [
        "tool.started",
        "tool.finished",
        "tool.started",
        "tool.finished",
    ]
    assert [arguments["code"] for _, arguments in box.mcp.calls] == ["print(1)", "print(2)"]


def test_results_count_against_the_person_s_room_and_go_with_the_conversation(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, box: FakeSandbox
) -> None:
    client = started(mcp_client, files_person_max_bytes=1024 * 1024)
    cid = _new_conversation(client)
    box.writes = {"klein.txt": b"x" * 10, "gross.bin": b"y" * (1024 * 1024)}
    events = ask(client, fake_llm, cid)
    view = event(events, "tool.finished")["sandbox"]
    assert [f["name"] for f in view["files"]] == ["klein.txt"]
    assert view["skipped"] == [{"code": "result_not_kept_room_full", "file": "gross.bin"}]

    export = client.get("/api/v1/me/export").json()
    Draft202012Validator(json.loads(EXPORT_SCHEMA_FILE.read_text("utf-8"))).validate(export)
    (made,) = export["tool_files"]
    assert (made["name"], made["conversation_id"]) == ("klein.txt", cid)
    assert base64.b64decode(made["content"]) == b"x" * 10

    assert client.delete(f"/api/v1/conversations/{cid}").status_code == 204

    async def left() -> list[MessageToolFile]:
        async with client.app.state.work.db.sessionmaker() as db:  # type: ignore[attr-defined]
            return list(await db.scalars(select(MessageToolFile)))

    assert client.portal.call(left) == []  # type: ignore[union-attr]


def test_session_names_are_unique_short_and_no_path() -> None:
    assert sandbox.session_name("a.csv", {"a.csv"}) == "a (2).csv"
    assert sandbox.session_name("a.csv", {"a.csv", "a (2).csv"}) == "a (3).csv"
    assert sandbox.session_name("..env") == "env"
    assert sandbox.session_name("../x/y.txt") == "xy.txt"
    assert sandbox.session_name("") == "file"
    long = sandbox.session_name("n" * 300 + ".pdf", {"x"})
    assert len(long) == 128 and long.endswith(".pdf")
    # What the sandbox refuses: more than 255 bytes, a space or a dot at the start, a space at
    # the end.
    wide = sandbox.session_name("Д" * 200 + ".pdf")
    assert len(wide.encode()) <= 255 and wide.endswith("Д.pdf")
    numbered = sandbox.session_name("Д" * 200 + ".pdf", {wide})
    assert len(numbered.encode()) <= 255 and numbered.endswith(" (2).pdf")
    assert sandbox.session_name(". .env") == "env"
    assert sandbox.session_name("a" * 127 + " b") == "a" * 127
    assert sandbox.files_url("https://mcp-sandbox:8443/mcp") == "https://mcp-sandbox:8443/files"


def test_only_a_raster_picture_is_told_as_one() -> None:
    assert sandbox.picture_type(PNG) == "image/png"
    assert sandbox.picture_type(b"RIFF\0\0\0\0WEBPx") == "image/webp"
    assert sandbox.picture_type(b"<svg onload=alert(1)>") is None
    assert sandbox._media_type(b"<svg/>", "image/png") == "application/octet-stream"
    assert sandbox._media_type(b"a,b", "text/csv") == "text/csv"
