"""A writing operation takes content up to its own data class (`directory.takes_up_to`), also on
a server that takes more for its other operations."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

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
from work_bff.mcp.service import Offered, PersonServer
from work_bff.mcp.toolbox import offered_tools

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


def _declare(path: Path, *, store: str) -> None:
    operations = [
        operation("search", data_class="confidential"),
        operation("contents", data_class="internal"),
        operation("store", "write", data_class=store),
    ]
    vault = entry("vault", "http://vault:8000/mcp", operations=operations)
    test_mcp.write_catalogue(path, catalogue(vault))


@pytest.fixture
def services_file(tmp_path: Path) -> Path:
    path = tmp_path / "services.json"
    _declare(path, store="internal")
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


def test_the_list_of_servers_names_the_class_of_each_tool(
    mcp_client: Callable[..., TestClient],
) -> None:
    client = _client(mcp_client)
    [server] = client.get("/api/v1/mcp/servers").json()["items"]
    assert server["max_class"] == "confidential"
    assert {t["name"]: t["max_class"] for t in server["tools"]} == {
        "contents": "confidential",
        "search": "confidential",
        "store": "internal",
    }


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


def test_a_writing_tool_that_takes_less_gets_a_name_the_gateway_does_not_know(
    mcp_client: Callable[..., TestClient],
    vault: FakeMcpServer,
    fake_llm: FakeLiteLLM,
    tmp_path: Path,
) -> None:
    """The gateway judges a tool's name by the highest class of its server's entry."""
    key_file = tmp_path / "memory-key"
    key_file.write_text("5e" * 32, encoding="ascii")
    client = _client(mcp_client, memory_key_file=str(key_file))
    cid = _new_conversation(client)
    fake_llm.queue = [[tool_call("x_vault__store", {"q": "Notiz"}), "[DONE]"]]
    events = _say(client, cid)
    # The reading tools keep their names, also the one declared lower.
    assert _offered(fake_llm.requests[0]) == ["vault__contents", "vault__search", "x_vault__store"]
    [requested] = [data for name, data in events if name == "confirm.requested"]
    fake_llm.queue = [[delta("Erledigt."), "[DONE]"]]
    action = f"/api/v1/conversations/{cid}/actions/{requested['action_id']}"
    read_events(client.post(action, json={"decision": "confirm"}))
    assert [name for name, _ in vault.calls] == ["store"]


def _forget_the_classes(client: TestClient) -> None:
    """Takes the classes of the operations out of the stored row."""

    async def forget() -> None:
        async with client.app.state.work.db.sessionmaker() as db, db.begin():  # type: ignore[attr-defined]
            row = await db.scalar(select(McpServer).where(McpServer.slug == "vault"))
            assert row is not None
            config = dict(row.config)
            config["catalogue"] = {
                k: v for k, v in config["catalogue"].items() if k != "tool_classes"
            }
            row.config = config

    client.portal.call(forget)  # type: ignore[union-attr]


@pytest.mark.parametrize("readable", [True, False], ids=["read_at_start", "catalogue_invalid"])
def test_the_class_of_an_operation_holds_once_a_catalogue_was_read(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    services_file: Path,
    readable: bool,
) -> None:
    _declare(services_file, store="personal")
    _forget_the_classes(_client(mcp_client))
    if not readable:
        services_file.write_text("{", encoding="utf-8")

    client = mcp_client(input_data_class="personal")
    sign_in(client)
    _say(client, _new_conversation(client))
    # Read at start, the declared class holds; while no catalogue can be read, `internal` does.
    assert _offered(fake_llm.requests[-1]) == (ALL if readable else READING)


def test_a_declared_write_the_administrator_calls_reading_is_held_too(
    mcp_client: Callable[..., TestClient], vault: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = _client(mcp_client, reading=("store",), input_data_class="confidential")
    fake_llm.queue = [[_store(), "[DONE]"], [delta("Nicht gespeichert."), "[DONE]"]]
    _say(client, _new_conversation(client))
    assert _offered(fake_llm.requests[0]) == READING
    assert vault.calls == []


# Where no tool may be called any more, the request still names them for the calls it holds.
@pytest.mark.parametrize(
    ("result_class", "named", "sent", "choice"),
    [
        ("confidential", "store of Vault", READING, None),
        ("professional_secret", "Vault", ALL, "none"),
    ],
    ids=["above_the_operation", "above_the_server"],
)
def test_a_result_above_the_operation_withholds_the_write_of_the_same_step(
    mcp_client: Callable[..., TestClient],
    vault: FakeMcpServer,
    fake_llm: FakeLiteLLM,
    result_class: str,
    named: str,
    sent: list[str],
    choice: str | None,
) -> None:
    client = _client(mcp_client)
    vault.result_class = result_class
    store = _store("call_2")
    store["choices"][0]["delta"]["tool_calls"][0]["index"] = 1
    fake_llm.queue = [
        [tool_call("vault__search", {"q": "Vertrag"}), store, "[DONE]"],
        [delta("Nicht gespeichert."), "[DONE]"],
    ]
    events = _say(client, _new_conversation(client))

    assert "confirm.requested" not in [name for name, _ in events]
    assert [name for name, _ in vault.calls] == ["search"]
    # The tool is named while the server's other tools go on, else the server.
    note = fake_llm.requests[-1]["messages"][-1]["content"]
    assert note.startswith(f"{named} is not offered")
    assert _offered(fake_llm.requests[-1]) == sent
    assert fake_llm.requests[-1].get("tool_choice") == choice


def test_a_declared_write_read_by_the_administrator_is_not_run_after_a_higher_result(
    mcp_client: Callable[..., TestClient], vault: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    """It runs without a confirmation, so the check at the call is the one that holds it."""
    client = _client(mcp_client, reading=("store",))
    vault.result_class = "confidential"
    fake_llm.queue = [
        [tool_call("vault__search", {"q": "Vertrag"}), "[DONE]"],
        # Named although it is no longer offered.
        [_store("call_2"), "[DONE]"],
        [delta("Nicht gespeichert."), "[DONE]"],
    ]
    _say(client, _new_conversation(client))

    assert [name for name, _ in vault.calls] == ["search"]
    note = fake_llm.requests[-1]["messages"][-1]["content"]
    assert note.startswith("store of Vault is not offered")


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
        ("confidential", None, "write", "write", "internal"),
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


@pytest.mark.parametrize(("server", "takes"), [("confidential", "internal"), ("public", "public")])
def test_a_writing_tool_of_unknown_class_takes_internal_content_at_most(
    server: str, takes: str
) -> None:
    row = McpServer(
        source_key="platform:core:rag/vault",
        max_class=server,
        config={"catalogue": {}, "suggested_access": {"store": "write"}},
    )
    assert directory.takes_up_to(row, "store", "write") == takes
    assert directory.takes_up_to(row, "search", "read") == server


def test_a_server_left_without_a_tool_is_not_among_those_used() -> None:
    """Its instructions then stay out of the request, and it takes no room under the limit."""
    server = McpServer(id="s", max_class="confidential")
    store = Offered(
        server_id="s",
        server_slug="vault",
        server_title="Vault",
        external=False,
        max_class="confidential",
        name="store",
        title="store",
        description="",
        input_schema={},
        access="write",
        input_class="internal",
    )
    person = PersonServer(server=server, state="connected", tools=[store])
    above = offered_tools([person], {"s": None}, conversation_class="confidential")
    assert above == ([], [])
    within = offered_tools([person], {"s": None}, conversation_class="internal")
    assert within == ([store], [person])


def test_a_server_added_by_hand_has_one_class_for_all_its_tools() -> None:
    row = McpServer(source_key=None, max_class="confidential", config={})
    assert directory.takes_up_to(row, "store", "write") == "confidential"
