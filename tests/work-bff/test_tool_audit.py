"""Writing tools of MCP servers and papaia-kit: the caller row of a confirmed write, the platform
halt before the write and before every model call of a step, and the correlation id in `_meta`."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from papaia_kit.audit import validate_event
from papaia_kit.authz import Effect
from papaia_kit.correlation import CORRELATION_HEADER

from conftest import FakeLiteLLM, audit_rows, delta, read_events
from mcpfakes import (
    FakeIssuer,
    FakeMcpServer,
    Router,
    exchanged_for,
    public_resolver,
    tool,
    tool_call,
)
from test_mcp import (
    CATALOGUE,
    KEY,
    _conversation_with_qdrant,
    admin_servers,
    exchange_settings,
    sign_in,
)
from work_bff.audit import kit_principal, kit_request, operation_event
from work_bff.auth.sessions import Principal
from work_bff.db import McpServer
from work_bff.mcp.audit import catalog_id, operation_name

TOKEN_TIMES = ("token_iat", "token_auth_time", "token_remaining_s")
KIT_OPERATION = re.compile(r"[a-z][a-z0-9_]{0,63}")


@pytest.fixture
def qdrant() -> FakeMcpServer:
    return FakeMcpServer(
        [tool("search"), tool("delete_collection", read_only=False)],
        check=exchanged_for("mcp-qdrant"),
    )


@pytest.fixture
def make_mcp(
    make_client: Callable[..., TestClient], qdrant: FakeMcpServer, tmp_path: Path
) -> Callable[[], TestClient]:
    config = tmp_path / "services.json"
    config.write_text(json.dumps(CATALOGUE), encoding="utf-8")
    router = Router()
    router.add("qdrant-mcp", qdrant.handler)

    def factory() -> TestClient:
        client = make_client(
            mcp_transport=router.transport(),
            mcp_resolver=public_resolver,
            mcp_directory_file=str(config),
            mcp_credentials_key=KEY,
            **exchange_settings(FakeIssuer()),
        )
        sign_in(client)
        return client

    return factory


def _halt(folder: Path, *, active: bool) -> None:
    folder.mkdir(exist_ok=True)
    document = {"active": active, "by": "host:ops", "reason": "test", "since": 1790000000}
    (folder / "halt.json").write_text(json.dumps(document), encoding="utf-8")


def _pending_write(client: TestClient, conversation: str, fake_llm: FakeLiteLLM) -> str:
    """The model proposes `delete_collection`; returns the id of the waiting action."""
    fake_llm.queue = [[tool_call("qdrant__delete_collection", {"q": "alt"}), "[DONE]"]]
    events = read_events(
        client.post(
            f"/api/v1/conversations/{conversation}/messages",
            json={"content": "Lösche alt", "locale": "de"},
        )
    )
    return str(next(data for name, data in events if name == "confirm.requested")["action_id"])


def _confirm(client: TestClient, conversation: str, action: str, **headers: str) -> Any:
    return client.post(
        f"/api/v1/conversations/{conversation}/actions/{action}",
        json={"decision": "confirm"},
        headers=headers,
    )


def _event(events: list[tuple[str, dict[str, Any]]], name: str) -> dict[str, Any]:
    return next(data for event, data in events if event == name)


# --- the caller row --------------------------------------------------------------------------


def test_a_confirmed_write_leaves_one_caller_row(
    make_mcp: Callable[[], TestClient], qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = make_mcp()
    conversation = _conversation_with_qdrant(client)
    action = _pending_write(client, conversation, fake_llm)
    before = len(audit_rows(client))

    fake_llm.queue = [[delta("Erledigt."), "[DONE]"]]
    response = _confirm(client, conversation, action, **{CORRELATION_HEADER: "work-tool-0001"})
    assert _event(read_events(response), "tool.finished")["status"] == "done"

    assert qdrant.calls == [("delete_collection", {"q": "alt"})]
    (row,) = audit_rows(client)[before:]
    validate_event(row)
    assert (row["event"], row["role"], row["effect"], row["result"]) == (
        "operation",
        "caller",
        "write",
        "allowed",
    )
    assert (row["writer"], row["sub"], row["identity_kind"], row["azp"]) == (
        "papaia-work",
        "dev-user",
        "person",
        "papaia-work",
    )
    # The entry of platform/services.json and the tool's name, which fits the kit's rule.
    assert (row["catalog_id"], row["operation"]) == ("qdrant", "delete_collection")
    assert row["object_ref"] == {"type": "mcp_server", "id": admin_servers(client)["qdrant"]["id"]}
    assert row["correlation_id"] == "work-tool-0001"
    # Token times belong to server rows only; arguments and results never reach a row.
    assert not set(TOKEN_TIMES) & set(row)
    assert "error_code" not in row
    assert "alt" not in json.dumps(row)
    # The server of the installation gets the same correlation id in `_meta`.
    assert qdrant.metas == [{"correlation_id": "work-tool-0001"}]


def test_a_failed_write_leaves_an_error_row(
    make_mcp: Callable[[], TestClient], qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = make_mcp()
    conversation = _conversation_with_qdrant(client)
    action = _pending_write(client, conversation, fake_llm)
    before = len(audit_rows(client))
    qdrant.call_error = {"code": -32602, "message": "collection alt-intern unknown"}

    fake_llm.queue = [[delta("Hat nicht geklappt."), "[DONE]"]]
    finished = _event(read_events(_confirm(client, conversation, action)), "tool.finished")
    assert (finished["status"], finished["error"]) == ("failed", "WORK-MCP-004")

    (row,) = audit_rows(client)[before:]
    validate_event(row)
    assert (row["role"], row["result"], row["error_code"]) == ("caller", "error", "WORK-MCP-004")
    assert "alt-intern" not in json.dumps(row)


def test_a_declined_write_leaves_no_row(
    make_mcp: Callable[[], TestClient], qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = make_mcp()
    conversation = _conversation_with_qdrant(client)
    action = _pending_write(client, conversation, fake_llm)
    before = audit_rows(client)
    fake_llm.queue = [[delta("Gut."), "[DONE]"]]
    client.post(
        f"/api/v1/conversations/{conversation}/actions/{action}", json={"decision": "decline"}
    )
    assert qdrant.calls == []
    assert audit_rows(client) == before


def test_reading_tools_leave_no_row(
    make_mcp: Callable[[], TestClient], qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = make_mcp()
    conversation = _conversation_with_qdrant(client)
    before = audit_rows(client)
    fake_llm.queue = [
        [tool_call("qdrant__search", {"q": "Vertrag"}), "[DONE]"],
        [delta("Gefunden."), "[DONE]"],
    ]
    response = client.post(
        f"/api/v1/conversations/{conversation}/messages", json={"content": "Suche", "locale": "de"}
    )
    assert _event(read_events(response), "tool.finished")["status"] == "done"
    assert qdrant.calls == [("search", {"q": "Vertrag"})]
    assert audit_rows(client) == before
    assert qdrant.metas == [{"correlation_id": response.headers[CORRELATION_HEADER]}]


# --- the platform halt -------------------------------------------------------------------------


def test_halt_refuses_a_confirmed_write(
    make_mcp: Callable[[], TestClient],
    qdrant: FakeMcpServer,
    fake_llm: FakeLiteLLM,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / "state"
    _halt(folder, active=False)
    monkeypatch.setenv("PAPAIA_HALT_DIR", str(folder))
    client = make_mcp()
    conversation = _conversation_with_qdrant(client)
    action = _pending_write(client, conversation, fake_llm)
    rows = len(audit_rows(client))
    model_calls = len(fake_llm.requests)
    _halt(folder, active=True)

    response = _confirm(client, conversation, action, **{CORRELATION_HEADER: "work-halt-0001"})

    assert response.status_code == 200
    events = read_events(response)
    finished = _event(events, "tool.finished")
    assert (finished["status"], finished["error"], finished["error_class"]) == (
        "failed",
        "PK-HALT-001",
        "upstream_unavailable",
    )
    assert finished["correlation_id"] == "work-halt-0001"
    # The model is not asked to go on either.
    assert _event(events, "turn.failed")["code"] == "PK-HALT-001"
    assert len(fake_llm.requests) == model_calls
    assert qdrant.calls == []
    (row,) = audit_rows(client)[rows:]
    validate_event(row)
    assert (row["result"], row["error_code"], row["effect"]) == ("denied", "PK-HALT-001", "write")
    assert (row["catalog_id"], row["operation"]) == ("qdrant", "delete_collection")
    assert row["correlation_id"] == "work-halt-0001"
    # The tool line stays with the answer that proposed the write.
    messages = client.get(f"/api/v1/conversations/{conversation}").json()["messages"]
    [line] = [line for message in messages for line in message["tools"]]
    assert (line["status"], line["error"]) == ("failed", "PK-HALT-001")


def test_halt_refuses_the_model_call_after_a_tool(
    make_mcp: Callable[[], TestClient],
    qdrant: FakeMcpServer,
    fake_llm: FakeLiteLLM,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / "state"
    _halt(folder, active=False)
    monkeypatch.setenv("PAPAIA_HALT_DIR", str(folder))
    client = make_mcp()
    conversation = _conversation_with_qdrant(client)
    # The halt starts while the reading tool runs, after the step's first model call.
    qdrant.on_call = lambda: _halt(folder, active=True)
    fake_llm.queue = [
        [tool_call("qdrant__search", {"q": "Vertrag"}), "[DONE]"],
        [delta("Gefunden."), "[DONE]"],
    ]
    model_calls = len(fake_llm.requests)

    response = client.post(
        f"/api/v1/conversations/{conversation}/messages", json={"content": "Suche", "locale": "de"}
    )

    events = read_events(response)
    assert qdrant.calls == [("search", {"q": "Vertrag"})]
    assert len(fake_llm.requests) == model_calls + 1
    failed = _event(events, "turn.failed")
    assert (failed["code"], failed["class"]) == ("PK-HALT-001", "upstream_unavailable")
    assert failed["correlation_id"] == response.headers[CORRELATION_HEADER]
    stored = client.get(f"/api/v1/conversations/{conversation}").json()["messages"][-1]
    assert (stored["status"], stored["error"]) == ("failed", "PK-HALT-001")


# --- catalogue entry and operation name --------------------------------------------------------


@pytest.mark.parametrize(
    ("source_key", "expected"),
    [
        ("platform:core/qdrant", "qdrant"),
        ("platform:core:rag/qdrant.collections", "qdrant.collections"),
        ("platform:paperless/paperless.documents", "paperless.documents"),
        # Added by an administrator: no catalogue entry, the workplace's own.
        (None, "work"),
        # Entry ids the kit's request rule does not take.
        ("platform:core/9lives", "work"),
        ("platform:core/a..b", "work"),
    ],
)
def test_catalogue_entry_of_a_server(source_key: str | None, expected: str) -> None:
    server = McpServer(slug="s", origin="manual", url="http://s:8000/mcp", source_key=source_key)
    assert catalog_id(server) == expected
    assert catalog_id(None) == "work"


def _caller_row(operation: str) -> dict[str, Any]:
    moment = datetime.now(UTC)
    session = Principal(
        session_id_hash="h",
        sub="dev-user",
        name="Dev User",
        email="dev@example.org",
        roles=("work-user",),
        csrf_token="c",
        created_at=moment,
        expires_at=moment,
    )
    principal = kit_principal(session, {}, client_id="papaia-work", correlation_id="work-op-1")
    request = kit_request(
        operation, Effect.WRITE, correlation_id="work-op-1", catalog_id="paperless.documents"
    )
    return {**operation_event(principal, request, role="caller"), "source_seq": 1}


def test_tool_names_that_fit_the_kit_stay() -> None:
    for name in ("add_note", "delete_collection", "a" * 64):
        assert operation_name(name) == name


def test_other_tool_names_are_mapped_apart() -> None:
    names = [
        "createPage",
        "create-page",
        "create_page",
        "Create_Page",
        "jira.create-issue",
        "9lives",
        "-",
        "Seite_anlegen_ä",
        "x" * 128,
        "a" * 65,
        "ghp_" + "a" * 20,
    ]
    mapped = [operation_name(name) for name in names]
    assert len(set(mapped)) == len(names)
    for name in mapped:
        assert KIT_OPERATION.fullmatch(name), name
        validate_event(_caller_row(name))
    assert operation_name("createPage") == operation_name("createPage")
    assert operation_name("createPage").startswith("createpage_")
    assert operation_name("jira.create-issue").startswith("jira_create_issue_")
    assert operation_name("9lives").startswith("t_9lives_")
    # Shaped like a credential: nothing readable is kept.
    assert re.fullmatch(r"t_[0-9a-f]{16}", operation_name("ghp_" + "a" * 20))


def test_caller_rows_carry_no_token_times() -> None:
    row = _caller_row("add_note")
    validate_event(row)
    assert row["role"] == "caller"
    assert not set(TOKEN_TIMES) & set(row)
