"""A writing operation takes content up to its own data class (`directory.takes_up_to`), also on
a server that takes more for its other operations."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import test_mcp
from conftest import FakeLiteLLM, delta, read_events
from mcpfakes import FakeMcpServer, exchanged_for, tool
from test_mcp import (
    _new_conversation,
    _offered,
    _say,
    admin_servers,
    approve,
    catalogue,
    entry,
    operation,
    sign_in,
    tool_call,
)
from work_bff.db import McpServer
from work_bff.mcp import directory

issuer, qdrant, mcp_client = test_mcp.issuer, test_mcp.qdrant, test_mcp.mcp_client

ALL = ["vault__contents", "vault__search", "vault__store"]
READING = ["vault__contents", "vault__search"]


@pytest.fixture
def vault() -> FakeMcpServer:
    return FakeMcpServer(
        [tool("search"), tool("contents"), tool("store", read_only=False)],
        check=exchanged_for("mcp-vault"),
    )


@pytest.fixture
def router(vault: FakeMcpServer) -> Any:
    router = test_mcp.Router()
    router.add("vault", vault.handler)
    return router


@pytest.fixture
def services_file(tmp_path: Path) -> Path:
    path = tmp_path / "services.json"
    operations = [
        operation("search", data_class="confidential"),
        operation("contents", data_class="internal"),
        operation("store", "write", data_class="internal"),
    ]
    vault = entry("vault", "http://vault:8000/mcp", operations=operations)
    test_mcp.write_catalogue(path, catalogue(vault))
    return path


def _client(
    mcp_client: Callable[..., TestClient], *, reading: tuple[str, ...] = (), **settings: Any
) -> TestClient:
    """A signed-in client with the vault approved; `reading` names tools the administrator
    calls reading."""
    client = mcp_client(**settings)
    sign_in(client)
    server_id = admin_servers(client)["vault"]["id"]
    assert client.post(f"/api/v1/admin/mcp/servers/{server_id}/discover").status_code == 200
    if reading:
        body = {"items": [{"name": name, "access": "read"} for name in reading]}
        response = client.patch(f"/api/v1/admin/mcp/servers/{server_id}/tools", json=body)
        assert response.status_code == 200, response.text
    approve(client, "vault", ["search", "contents", "store"], default_on=True)
    return client


def _store(call_id: str = "call_1") -> dict[str, Any]:
    return tool_call("vault__store", {"q": "Notiz"}, call_id)


def test_the_server_takes_the_highest_class_of_its_operations(
    mcp_client: Callable[..., TestClient],
) -> None:
    client = _client(mcp_client)
    assert admin_servers(client)["vault"]["max_class"] == "confidential"


def test_a_writing_tool_is_not_offered_above_the_class_of_its_operation(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM
) -> None:
    client = _client(mcp_client)
    _say(client, _new_conversation(client))
    assert _offered(fake_llm.requests[-1]) == ALL

    client = _client(mcp_client, input_data_class="confidential")
    _say(client, _new_conversation(client))
    # The reading tools follow the server's class, also the one declared lower.
    assert _offered(fake_llm.requests[-1]) == READING


def test_a_declared_write_the_administrator_calls_reading_is_held_too(
    mcp_client: Callable[..., TestClient], vault: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = _client(mcp_client, reading=("store",), input_data_class="confidential")
    fake_llm.queue = [[_store(), "[DONE]"], [delta("Nicht gespeichert."), "[DONE]"]]
    _say(client, _new_conversation(client))
    assert _offered(fake_llm.requests[0]) == READING
    assert vault.calls == []


def test_a_result_above_the_operation_withholds_the_write_of_the_same_step(
    mcp_client: Callable[..., TestClient], vault: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = _client(mcp_client)
    vault.result_class = "confidential"
    store = _store("call_2")
    store["choices"][0]["delta"]["tool_calls"][0]["index"] = 1
    fake_llm.queue = [
        [tool_call("vault__search", {"q": "Vertrag"}), store, "[DONE]"],
        [delta("Nicht gespeichert."), "[DONE]"],
    ]
    events = _say(client, _new_conversation(client))

    assert "confirm.requested" not in [name for name, _ in events]
    assert [name for name, _ in vault.calls] == ["search"]
    # The tool is named, not the server: the server's other tools go on.
    note = fake_llm.requests[-1]["messages"][-1]["content"]
    assert note.startswith("store of Vault is not offered")
    assert _offered(fake_llm.requests[-1]) == READING


def _waiting(client: TestClient, fake_llm: FakeLiteLLM) -> tuple[str, dict[str, Any]]:
    cid = _new_conversation(client)
    fake_llm.queue = [[_store(), "[DONE]"]]
    events = _say(client, cid)
    return cid, dict(next(data for name, data in events if name == "confirm.requested"))


@pytest.mark.parametrize("raised", [True, False], ids=["raised_meanwhile", "unchanged"])
def test_a_waiting_write_runs_only_while_its_operation_takes_the_conversation(
    mcp_client: Callable[..., TestClient],
    vault: FakeMcpServer,
    fake_llm: FakeLiteLLM,
    raised: bool,
) -> None:
    client = _client(mcp_client)
    cid, requested = _waiting(client, fake_llm)
    if raised:
        client = mcp_client(text_data_class="confidential")
        sign_in(client)

    fake_llm.queue = [[delta("Erledigt."), "[DONE]"]]
    action = f"/api/v1/conversations/{cid}/actions/{requested['action_id']}"
    events = read_events(client.post(action, json={"decision": "confirm"}))

    status = "expired" if raised else "confirmed"
    assert ("confirm.resolved", {"id": requested["id"], "status": status}) in events
    assert [name for name, _ in vault.calls] == ([] if raised else ["store"])
    # The result names no class: it counts as the server's, not as the operation's.
    held = client.get(f"/api/v1/conversations/{cid}").json()["data_class"]
    assert held == "confidential"


@pytest.mark.parametrize(
    ("server", "declared", "access", "proposed", "takes"),
    [
        ("confidential", "internal", "write", "write", "internal"),
        ("confidential", "internal", "read", "write", "internal"),
        ("confidential", "internal", "write", "read", "internal"),
        ("confidential", "internal", "read", "read", "confidential"),
        ("internal", "confidential", "write", "write", "internal"),
        ("confidential", None, "write", "write", "confidential"),
    ],
)
def test_the_class_a_call_may_carry(
    server: str, declared: str | None, access: str, proposed: str, takes: str
) -> None:
    row = McpServer(
        source_key="platform:core:rag/vault",
        max_class=server,
        config={
            "catalogue": {"tool_classes": {"store": declared} if declared else {}},
            "suggested_access": {"store": proposed},
        },
    )
    assert directory.takes_up_to(row, "store", access) == takes


def test_a_server_added_by_hand_has_one_class_for_all_its_tools() -> None:
    row = McpServer(source_key=None, max_class="confidential", config={})
    assert directory.takes_up_to(row, "store", "write") == "confidential"
