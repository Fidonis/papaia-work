"""The calculation tools as an entry of the server list: offered, switched, run and shown without
a server, and without a change of the conversation's class."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import test_mcp
from conftest import FakeLiteLLM, delta
from mcpfakes import FakeMcpServer, tool_call
from test_mcp import _new_conversation, _offered, _say, admin_servers, approve, reconcile, sign_in
from work_bff.config import Settings
from work_bff.mcp.builtin import SERVER_ID

issuer, qdrant, mcp_client = test_mcp.issuer, test_mcp.qdrant, test_mcp.mcp_client
router, services_file = test_mcp.router, test_mcp.services_file

CALCULATE, AGGREGATE = "calc__calculate", "calc__aggregate_table"
# In the order `_offered` sorts them.
NAMES = [AGGREGATE, CALCULATE, "calc__convert_unit", "calc__date_calculate"]


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    client = make_client(calculation_tools="on")
    sign_in(client, token=None)
    return client


def listed(client: TestClient) -> dict[str, Any] | None:
    items = client.get("/api/v1/mcp/servers").json()["items"]
    return next((s for s in items if s["id"] == SERVER_ID), None)


def calculating(
    client: TestClient, fake_llm: FakeLiteLLM, cid: str, expression: str
) -> dict[str, Any]:
    fake_llm.queue = [
        [tool_call(CALCULATE, {"expression": expression}), "[DONE]"],
        [delta("Fertig."), "[DONE]"],
    ]
    return dict(_say(client, cid, "Was ergibt das?"))


def stored_line(client: TestClient, cid: str) -> dict[str, Any]:
    messages = client.get(f"/api/v1/conversations/{cid}").json()["messages"]
    return next(line for m in messages for line in m["tools"])


def select(client: TestClient, cid: str, tools: list[str] | None, *, on: bool = True) -> None:
    items = [{"server_id": SERVER_ID, "tools": tools}] if on else []
    response = client.put(f"/api/v1/conversations/{cid}/servers", json={"items": items})
    assert response.status_code == 200, response.text


def test_a_new_conversation_starts_with_the_tools(
    client: TestClient, fake_llm: FakeLiteLLM
) -> None:
    entry = listed(client)
    assert entry is not None
    assert (entry["state"], entry["default_on"], entry["external"]) == ("connected", True, False)
    assert [t["access"] for t in entry["tools"]] == ["read"] * 4

    _say(client, _new_conversation(client))

    request = fake_llm.requests[-1]
    assert _offered(request) == NAMES
    assert "Rechnen: Berechnen Sie" in request["messages"][0]["content"]


def test_a_calculation_is_run_shown_and_stored(client: TestClient, fake_llm: FakeLiteLLM) -> None:
    cid = _new_conversation(client)

    events = calculating(client, fake_llm, cid, "0.1+0.2")

    expected = {"result": "0.3", "input": "0.1 + 0.2", "exact": True}
    assert events["tool.started"]["server_id"] == SERVER_ID
    finished = events["tool.finished"]
    assert (finished["status"], finished["calculation"]) == ("done", expected)
    # No confirmation, and the class of the conversation stays what it was.
    assert "confirm.requested" not in events
    assert events["turn.started"]["data_class"] == events["turn.finished"]["data_class"]
    line = stored_line(client, cid)
    assert (line["calculation"], line["sources"], line["tool"]) == (expected, None, "calculate")
    (result,) = [m["content"] for m in fake_llm.requests[-1]["messages"] if m["role"] == "tool"]
    assert json.dumps(expected) in result

    # A later question gets the call with its result again.
    fake_llm.queue = []
    _say(client, cid, "Und nochmal?")
    assert any('"0.3"' in str(m["content"]) for m in fake_llm.requests[-1]["messages"])


def test_a_refusal_reaches_the_model_and_the_line(
    client: TestClient, fake_llm: FakeLiteLLM
) -> None:
    cid = _new_conversation(client)

    events = calculating(client, fake_llm, cid, "1.234,56 * 2")

    finished = events["tool.finished"]
    assert (finished["status"], finished["error"]) == ("failed", "WORK-MCP-004")
    assert finished["calculation"]["error"]["code"] == "ambiguous_number"
    line = stored_line(client, cid)
    assert (line["status"], line["calculation"]) == ("failed", finished["calculation"])
    (result,) = [m["content"] for m in fake_llm.requests[-1]["messages"] if m["role"] == "tool"]
    assert "decimal_separator" in result


@pytest.mark.parametrize(
    "arguments",
    [
        # A lone surrogate, in text that is calculated with and in a name that is echoed.
        '{"expression": "1+\\ud800"}',
        '{"rows": [{"g": "\\ud800", "v": 1}], "column": "v", "group_by": ["g"]}',
        # No JSON, though `json` reads them.
        '{"rows": [{"g": NaN, "v": 1}], "column": "v", "group_by": ["g"]}',
        '{"values": [1e999]}',
        # Deeper than the answer of a later request can be written, and than it can be read.
        '{"values": ' + "[" * 200 + "]" * 200 + "}",
        '{"values": ' + "[" * 100_000 + "]" * 100_000 + "}",
    ],
)
def test_arguments_no_answer_can_carry_are_not_run(
    client: TestClient, fake_llm: FakeLiteLLM, arguments: str
) -> None:
    call = tool_call(AGGREGATE if "rows" in arguments or "values" in arguments else CALCULATE, {})
    call["choices"][0]["delta"]["tool_calls"][0]["function"]["arguments"] = arguments
    fake_llm.queue = [[call, "[DONE]"], [delta("Ohne."), "[DONE]"]]
    cid = _new_conversation(client)

    events = dict(_say(client, cid, "Rechne."))

    assert "tool.started" not in events
    assert events["turn.finished"]["message"]["content"] == "Ohne."
    (note,) = [m["content"] for m in fake_llm.requests[-1]["messages"] if m["role"] == "tool"]
    assert "not run" in note
    opened = client.get(f"/api/v1/conversations/{cid}")
    assert opened.status_code == 200
    assert [m["tools"] for m in opened.json()["messages"]] == [[], []]


def test_arguments_at_the_deepest_level_allowed_run_and_can_be_read_again(
    client: TestClient, fake_llm: FakeLiteLLM
) -> None:
    # The object of the arguments is the first of 64 levels.
    nested = "[" * 63 + "]" * 63
    call = tool_call(AGGREGATE, {})
    call["choices"][0]["delta"]["tool_calls"][0]["function"]["arguments"] = (
        f'{{"values": {nested}}}'
    )
    fake_llm.queue = [[call, "[DONE]"], [delta("Ohne."), "[DONE]"]]
    cid = _new_conversation(client)

    events = dict(_say(client, cid, "Rechne."))

    assert events["tool.finished"]["calculation"]["error"]["code"] == "invalid_number"
    assert client.get(f"/api/v1/conversations/{cid}").status_code == 200
    assert client.get(f"/api/v1/conversations/{cid}/export").status_code == 200


def test_a_person_switches_them_off_per_conversation_and_by_default(
    client: TestClient, fake_llm: FakeLiteLLM
) -> None:
    cid = _new_conversation(client)
    select(client, cid, ["calculate"])
    _say(client, cid)
    assert _offered(fake_llm.requests[-1]) == [CALCULATE]
    select(client, cid, None, on=False)
    _say(client, cid)
    assert _offered(fake_llm.requests[-1]) == []

    body = {"items": {SERVER_ID: False}}
    assert client.put("/api/v1/me/mcp-defaults", json=body).status_code == 200
    _say(client, _new_conversation(client))
    assert _offered(fake_llm.requests[-1]) == []


def test_the_setting_takes_them_away_and_brings_them_back(
    client: TestClient, fake_llm: FakeLiteLLM
) -> None:
    cid = _new_conversation(client)
    settings = client.app.state.work.settings  # type: ignore[attr-defined]
    settings.calculation_tools = "off"
    reconcile(client)
    assert listed(client) is None
    _say(client, cid)
    assert _offered(fake_llm.requests[-1]) == []

    settings.calculation_tools = "on"
    reconcile(client)
    _say(client, cid)
    assert _offered(fake_llm.requests[-1]) == NAMES


def test_the_administration_and_the_sign_in_do_not_know_the_entry(client: TestClient) -> None:
    assert admin_servers(client) == {}
    base = f"/api/v1/admin/mcp/servers/{SERVER_ID}"
    assert client.get(base).status_code == 404
    assert client.patch(base, json={"max_class": "public"}).status_code == 404
    for action in ("discover", "approve", "pause", "probe"):
        assert client.post(f"{base}/{action}").status_code == 404
    assert client.delete(base).status_code == 404
    assert client.post(f"/api/v1/mcp/servers/{SERVER_ID}/connect").status_code == 404


def test_beside_a_server_of_a_low_class_they_stay_after_a_high_result(
    mcp_client: Callable[..., TestClient], qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = mcp_client(calculation_tools="on")
    sign_in(client)
    approve(client, "qdrant", ["search"], default_on=True, max_class="internal")
    qdrant.result_class = "professional_secret"
    cid = _new_conversation(client)
    fake_llm.queue = [
        [tool_call("qdrant__search", {"q": "Gehalt"}), "[DONE]"],
        [tool_call(CALCULATE, {"expression": "2*3"}, "c2"), "[DONE]"],
        [delta("6"), "[DONE]"],
    ]

    events = _say(client, cid)

    assert _offered(fake_llm.requests[-1]) == NAMES
    results = [data for name, data in events if name == "tool.finished"]
    assert results[-1]["calculation"]["result"] == "6"
    # The calculation itself neither raises nor lowers the class.
    assert dict(events)["turn.finished"]["data_class"] == "professional_secret"
    # No request but the search left work-bff.
    assert [name for name, _ in qdrant.calls] == ["search"]


def test_an_answer_above_the_limit_of_a_result_is_refused(
    make_client: Callable[..., TestClient], fake_llm: FakeLiteLLM
) -> None:
    client = make_client(calculation_tools="on", mcp_result_chars=200)
    sign_in(client, token=None)
    rows = [{"g": f"Gruppe {n}", "v": n} for n in range(50)]
    fake_llm.queue = [
        [tool_call(AGGREGATE, {"rows": rows, "column": "v", "group_by": ["g"]}), "[DONE]"],
        [delta("Zu viel."), "[DONE]"],
    ]
    events = dict(_say(client, _new_conversation(client)))
    assert events["tool.finished"]["calculation"]["error"]["code"] == "result_too_long"


def test_the_setting_is_on_or_off(settings: Settings) -> None:
    values = settings.model_dump()
    assert Settings(**{**values, "calculation_tools": ""}).calculation_tools == "on"
    with pytest.raises(ValidationError, match="WORK_CALCULATION_TOOLS"):
        Settings(**{**values, "calculation_tools": "yes"})
