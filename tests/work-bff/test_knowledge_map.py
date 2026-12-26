"""The automatic choice of tool servers bound to the knowledge map (`mcp/knowledge_map.py`)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

import test_mcp
import test_tool_choice
from conftest import FakeLiteLLM, read_events
from mcpfakes import FakeIssuer, FakeMcpServer, Router, exchanged_for
from test_mcp import (
    _conversation_with_qdrant,
    _new_conversation,
    _offered,
    _say,
    _waiting_write,
    approve,
)
from test_tool_choice import CRM, WIKI, _candidates, _client, _id, _put
from work_bff.mcp import knowledge_map
from work_bff.mcp.knowledge_map import KnowledgeMap, MapAnswer, MapCandidate, parse
from work_bff.me import data as me_data

issuer, qdrant, mcp_client = test_mcp.issuer, test_mcp.qdrant, test_mcp.mcp_client
servers, router, services_file = (
    test_tool_choice.servers,
    test_tool_choice.router,
    test_tool_choice.services_file,
)

MAP_URL = "http://map:8080"
AUDIENCE = "mcp-knowledge-map"
BOUND: dict[str, Any] = {"knowledge_map_binding": True, "knowledge_map_url": MAP_URL}
CRM_TEXT = "Kundendaten, Angebote und Verkaufschancen (Quelle: CRM-Export)"


class FakeMap:
    """The knowledge map's candidates endpoint."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.headers: list[httpx.Headers] = []
        self.candidates: list[dict[str, Any]] = []
        self.excluded: list[dict[str, str]] = []
        self.map_hash = "h1"
        self.status = 200
        self.raw: bytes | None = None
        self.body: dict[str, Any] | None = None
        self.error: Exception | None = None

    def serve(self, *candidates: tuple[str, str] | dict[str, Any]) -> None:
        self.candidates = [
            c if isinstance(c, dict) else {"server_id": c[0], "text": c[1]} for c in candidates
        ]

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/candidates"
        body = json.loads(request.content)
        # No question text goes to the map, ever.
        assert set(body) == {"data_class"}
        self.calls.append(body)
        self.headers.append(request.headers)
        if not exchanged_for(AUDIENCE)(request.headers.get("authorization")):
            return httpx.Response(401)
        if self.error is not None:
            raise self.error
        if self.status != 200:
            return httpx.Response(self.status)
        if self.raw is not None:
            return httpx.Response(200, content=self.raw)
        body = self.body or {
            "candidates": self.candidates,
            "excluded": self.excluded,
            "class_checked": True,
            "map_hash": self.map_hash,
            "as_of": "2026-12-26T10:00:00Z",
        }
        return httpx.Response(200, json=body)


@pytest.fixture
def fake_map(router: Router) -> FakeMap:
    fake = FakeMap()
    router.add("map", fake.handler)
    return fake


def _bound(mcp_client: Callable[..., TestClient], **overrides: Any) -> TestClient:
    # Most tests serve candidates without tools: the class check is off for them, and on (the
    # default) in the tests that are about it.
    values = {**BOUND, "knowledge_map_require_class_check": False, **overrides}
    return _client(mcp_client, **values)


def _started(events: list[tuple[str, Any]]) -> dict[str, Any]:
    return dict(events)["turn.started"]  # type: ignore[no-any-return]


def _notes(events: list[tuple[str, Any]]) -> list[tuple[str, str]]:
    return [(p["title"], p["reason"]) for p in _started(events)["tool_picks"] if "reason" in p]


def _picks(events: list[tuple[str, Any]]) -> list[str]:
    return [p["title"] for p in _started(events)["tool_picks"] if "reason" not in p]


# --- off: nothing changes --------------------------------------------------------------------


def test_with_the_binding_off_the_map_is_neither_built_nor_called(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    router: Router,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(mcp_client, knowledge_map_url=MAP_URL)
    assert client.app.state.work.mcp.knowledge_map is None  # type: ignore[attr-defined]
    approve(client, "crm", CRM[:2])
    fake_llm.choice = '["crm"]'
    built: list[object] = []
    original = httpx.AsyncClient.__init__

    def counting(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        built.append(self)
        original(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", counting)

    events = _say(client, _new_conversation(client), "Welche Angebote sind offen?")

    # The choice works as before, and no HTTP client was built for the answer, none for the map.
    assert _picks(events) == ["Crm"]
    assert _offered(fake_llm.requests[-1]) == ["crm__crm_00", "crm__crm_01"]
    assert not built
    assert fake_map.calls == []
    assert all(r.url.host != "map" for r in router.requests)
    # The text of a candidate is its title, description and tool names, as ever.
    system = fake_llm.choices[-1]["messages"][0]["content"]
    assert "- crm: Crm." in system and "(Werkzeuge: crm_00, crm_01)" in system


def test_the_binding_needs_an_address() -> None:
    from pydantic import ValidationError

    from work_bff.config import Settings

    base: dict[str, Any] = {
        "secret_key": "x" * 40,
        "auth_mode": "dev",
        "knowledge_map_binding": True,
    }
    with pytest.raises(ValidationError, match="WORK_KNOWLEDGE_MAP_URL"):
        Settings(**base)
    assert Settings(**base, knowledge_map_url=MAP_URL).knowledge_map_audience == AUDIENCE
    assert Settings(secret_key="x" * 40, auth_mode="dev").knowledge_map_binding is False


# --- the intersection ------------------------------------------------------------------------


def test_the_map_narrower_than_the_workplace(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:2])
    approve(client, "wiki", WIKI[:1])
    approve(client, "qdrant", ["search"])
    fake_map.serve(("crm", CRM_TEXT))
    # Even if the model named the others, it can only name what it was shown.
    fake_llm.choice = '["wiki", "crm", "qdrant"]'

    events = _say(client, _new_conversation(client), "Welche Angebote sind offen?")

    assert _candidates(fake_llm) == {"crm"}
    assert _picks(events) == ["Crm"]
    assert _offered(fake_llm.requests[-1]) == ["crm__crm_00", "crm__crm_01"]
    assert len(fake_map.calls) == 1
    assert fake_map.calls == [{"data_class": "internal"}]


def test_the_workplace_narrower_than_the_map_and_the_map_adds_nothing(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    # Below the class of the conversation: the workplace does not take it.
    approve(client, "crm", CRM[:1], max_class="public")
    approve(client, "qdrant", ["search"])
    # Not approved, unknown to the workplace, and a catalogue entry nobody approved.
    fake_map.serve(("crm", "CRM"), ("qdrant", "Dokumente"), ("wiki", "Wiki"), ("nirgends", "?"))
    fake_llm.choice = '["crm", "wiki", "nirgends", "qdrant"]'

    events = _say(client, _new_conversation(client))

    assert _candidates(fake_llm) == {"qdrant"}
    assert _picks(events) == ["Vektorsuche"]
    assert _offered(fake_llm.requests[-1]) == ["qdrant__search"]


def test_disjoint_sets_offer_nothing_and_ask_no_model(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    fake_map.serve(("wiki", "Wiki"))

    events = _say(client, _new_conversation(client))

    assert fake_llm.choices == []
    assert _picks(events) == [] and _notes(events) == []
    assert "tools" not in fake_llm.requests[-1]
    assert dict(events)["turn.finished"]["message"]["status"] == "complete"


def test_the_model_reads_the_maps_text_uncut(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    # Longer than the 500 characters of a description, with line breaks, and a marker at the end.
    text = "Kundendaten.\n" + "Angebote und Verkaufschancen. " * 40 + "ENDE-DES-TEXTES"
    fake_map.serve(("crm", text))
    fake_llm.choice = '["crm"]'

    _say(client, _new_conversation(client))

    system = fake_llm.choices[-1]["messages"][0]["content"]
    line = next(line for line in system.splitlines() if line.startswith("- crm:"))
    assert line.endswith("ENDE-DES-TEXTES") and len(line) > 1000
    assert "Crm." not in line and "crm_00" not in line


def test_the_workplace_cuts_a_text_only_at_its_own_limit(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client, knowledge_map_text_chars=200)
    approve(client, "crm", CRM[:1])
    fake_map.serve(("crm", "a" * 300 + "ENDE"))

    _say(client, _new_conversation(client))

    system = fake_llm.choices[-1]["messages"][0]["content"]
    assert "- crm: " + "a" * 200 in system and "ENDE" not in system


# --- unverified, and the reasons -------------------------------------------------------------


@pytest.mark.parametrize("allowed", [False, True])
def test_a_server_the_map_marks_unverified_is_offered_only_if_allowed(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    allowed: bool,
) -> None:
    client = _bound(mcp_client, knowledge_map_allow_unverified=allowed)
    approve(client, "crm", CRM[:1])
    approve(client, "qdrant", ["search"])
    fake_map.serve(
        {"server_id": "crm", "text": CRM_TEXT, "unverified": True}, ("qdrant", "Dokumente")
    )
    fake_llm.choice = '["crm", "qdrant"]'

    events = _say(client, _new_conversation(client))

    if allowed:
        assert _candidates(fake_llm) == {"crm", "qdrant"}
        assert _notes(events) == []
    else:
        assert _candidates(fake_llm) == {"qdrant"}
        assert _picks(events) == ["Vektorsuche"]
        assert _notes(events) == [("Crm", "unverified")]


def test_the_reason_a_server_was_excluded_reaches_the_person(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    approve(client, "wiki", WIKI[:1])
    approve(client, "qdrant", ["search"])
    fake_map.serve(("qdrant", "Dokumente"))
    fake_map.excluded = [
        {"server_id": "crm", "reason": "class_too_high"},
        {"server_id": "wiki", "reason": "no_access"},
        # Excluded for the person, but not a server of this workplace: no note.
        {"server_id": "nirgends", "reason": "no_access"},
    ]
    fake_llm.choice = '["qdrant", "crm", "wiki"]'

    cid = _new_conversation(client)
    events = _say(client, cid, "Was steht im Vertrag?")

    assert _picks(events) == ["Vektorsuche"]
    # In the order of importance: no_access before class_too_high.
    assert _notes(events) == [("Wiki", "no_access"), ("Crm", "class_too_high")]
    assert _offered(fake_llm.requests[-1]) == ["qdrant__search"]
    # The reasons are kept with the answer.
    answer = client.get(f"/api/v1/conversations/{cid}").json()["messages"][-1]
    assert [(p["title"], p.get("reason")) for p in answer["tool_picks"]] == [
        ("Vektorsuche", None),
        ("Wiki", "no_access"),
        ("Crm", "class_too_high"),
    ]
    # A pick has no reason field, as before.
    assert "reason" not in answer["tool_picks"][0]
    # The next step of the answer (a decision) does not take a note for a pick.
    assert _selection_items(client, cid) == []


def _selection_items(client: TestClient, cid: str) -> list[Any]:
    return list(client.get(f"/api/v1/conversations/{cid}/servers").json()["items"])


def test_a_server_the_map_did_not_return_is_no_news_when_none_asked_for_it(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    approve(client, "qdrant", ["search"], default_on=True)
    fake_map.serve(("crm", CRM_TEXT))
    fake_llm.choice = "[]"

    events = _say(client, _new_conversation(client))

    # The default-on server does not fit the question: it is not offered, and the person is not
    # told about a selection they did not make.
    assert "tools" not in fake_llm.requests[-1]
    assert _notes(events) == []


# --- manual selection ------------------------------------------------------------------------


def test_a_server_the_person_switched_on_stays_inside_the_intersection(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    approve(client, "qdrant", ["search"])
    cid = _new_conversation(client)
    _put(client, cid, ["crm", "qdrant"], auto=False)
    fake_map.serve(("crm", CRM_TEXT), ("wiki", "Wiki"))

    events = _say(client, cid, "Welche Angebote sind offen?")

    # The one the map returns works as before; the other is not offered and says why.
    assert _offered(fake_llm.requests[-1]) == ["crm__crm_00"]
    assert _notes(events) == [("Vektorsuche", "not_in_map")]
    # No automatic choice in this conversation, so no request of its own.
    assert fake_llm.choices == []


def test_a_server_the_person_switched_on_and_the_map_excluded_gives_the_reason(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    cid = _new_conversation(client)
    _put(client, cid, ["crm"], auto=False)
    fake_map.excluded = [{"server_id": "crm", "reason": "class_too_high"}]

    events = _say(client, cid)

    assert "tools" not in fake_llm.requests[-1]
    assert _notes(events) == [("Crm", "class_too_high")]


def test_the_calculation_tools_are_not_the_maps_business(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client, calculation_tools="on")
    cid = _new_conversation(client)
    _say(client, cid, "Was ist 12 mal 7?")

    # Only the workplace's own tools are switched on: the map is not asked at all.
    assert fake_map.calls == []
    assert "calc__calculate" in _offered(fake_llm.requests[-1])


# --- fail closed -----------------------------------------------------------------------------

_BROKEN: dict[str, Callable[[FakeMap], None]] = {
    "timeout": lambda m: setattr(m, "error", httpx.ReadTimeout("slow")),
    "connect": lambda m: setattr(m, "error", httpx.ConnectError("down")),
    "5xx": lambda m: setattr(m, "status", 503),
    "not json": lambda m: setattr(m, "raw", b"<html>oops"),
    "not an object": lambda m: setattr(m, "raw", b"[]"),
    "no candidates": lambda m: setattr(m, "body", {"excluded": [], "class_checked": True}),
    "no excluded": lambda m: setattr(m, "body", {"candidates": [], "class_checked": True}),
    "no class_checked": lambda m: setattr(m, "body", {"candidates": [], "excluded": []}),
    "candidate without text": lambda m: setattr(
        m,
        "body",
        {"candidates": [{"server_id": "crm"}], "excluded": [], "class_checked": True},
    ),
    "candidate without id": lambda m: setattr(
        m,
        "body",
        {"candidates": [{"text": "x"}], "excluded": [], "class_checked": True},
    ),
    "wrong types": lambda m: setattr(
        m, "body", {"candidates": "crm", "excluded": [], "class_checked": True}
    ),
}


@pytest.mark.parametrize("broken", list(_BROKEN))
def test_a_map_that_fails_leaves_the_answer_without_servers(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    caplog: pytest.LogCaptureFixture,
    broken: str,
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    approve(client, "qdrant", ["search"], default_on=True)
    fake_map.serve(("crm", CRM_TEXT), ("qdrant", "Dokumente"))
    _BROKEN[broken](fake_map)
    fake_llm.choice = '["crm"]'
    cid = _new_conversation(client)

    with caplog.at_level(logging.DEBUG):
        events = _say(client, cid, "GEHEIME-FRAGE-4711")
        again = _say(client, cid, "GEHEIME-FRAGE-4712")

    for turn in (events, again):
        # No choice, no server (not the one that is on by default either), a visible reason.
        assert _picks(turn) == []
        assert _notes(turn) == [("", "map_unreachable")]
        assert dict(turn)["turn.finished"]["message"]["status"] == "complete"
    assert fake_llm.choices == []
    assert all("tools" not in r for r in fake_llm.requests)
    # One line in the log, and the short memory of the failure keeps the second question from
    # asking again.
    lines = [r for r in caplog.records if "knowledge map" in r.getMessage()]
    assert len(lines) == 1 and lines[0].levelno == logging.WARNING
    assert len(fake_map.calls) == 1
    assert "GEHEIME-FRAGE" not in caplog.text


def test_a_map_that_is_too_slow_is_given_up(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _bound(mcp_client, knowledge_map_timeout=0.05)
    approve(client, "crm", CRM[:1])
    mcp = client.app.state.work.mcp  # type: ignore[attr-defined]

    async def slow(*args: Any, **kwargs: Any) -> str:
        await asyncio.sleep(5)
        return "never"

    monkeypatch.setattr(mcp, "audience_token", slow)

    events = _say(client, _new_conversation(client))

    assert _notes(events) == [("", "map_unreachable")]
    assert fake_llm.choices == [] and fake_map.calls == []


def test_the_failure_is_forgotten_after_a_short_time(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    now = [1000.0]
    client.app.state.work.mcp.knowledge_map._clock = lambda: now[0]  # type: ignore[attr-defined]
    fake_map.status = 503
    cid = _new_conversation(client)
    _say(client, cid, "eins")
    _say(client, cid, "zwei")
    assert len(fake_map.calls) == 1

    # The map is back once the memory of the failure has run out.
    now[0] += 11
    fake_map.status = 200
    fake_map.serve(("crm", CRM_TEXT))
    fake_llm.choice = '["crm"]'
    events = _say(client, cid, "drei")

    assert len(fake_map.calls) == 2
    assert _picks(events) == ["Crm"]


# --- token, cache, logs ----------------------------------------------------------------------


def test_the_map_gets_a_token_exchanged_for_its_audience(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    issuer: FakeIssuer,
) -> None:
    client = _bound(mcp_client, knowledge_map_audience=AUDIENCE)
    approve(client, "crm", CRM[:1])
    fake_map.serve(("crm", CRM_TEXT))
    before = len(issuer.exchanges)

    events = _say(client, _new_conversation(client))

    asked = [form["audience"][0] for form in issuer.exchanges[before:]]
    assert AUDIENCE in asked
    # The fake refuses any other token with 401, so the answer did come with the right one.
    assert len(fake_map.calls) == 1 and _notes(events) == []
    assert fake_llm.choices


def test_the_audience_is_a_setting(
    mcp_client: Callable[..., TestClient],
    fake_map: FakeMap,
    issuer: FakeIssuer,
) -> None:
    client = _bound(mcp_client, knowledge_map_audience="mcp-other-map")
    approve(client, "crm", CRM[:1])

    events = _say(client, _new_conversation(client))

    assert "mcp-other-map" in [f["audience"][0] for f in issuer.exchanges]
    # The fake map takes only its own audience: this one is refused (401), and the turn fails
    # closed, as a map that said no.
    assert _notes(events) == [("", "map_refused")]


def test_an_answer_of_the_map_is_reused_for_person_and_class(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    fake_map.serve(("crm", CRM_TEXT))
    fake_llm.choice = '["crm"]'
    cid = _new_conversation(client)
    _say(client, cid, "Welche Angebote sind offen?")
    assert len(fake_map.calls) == 1

    # The same questions again (regenerate): no second call.
    client.post(f"/api/v1/conversations/{cid}/regenerate", json={})
    assert len(fake_map.calls) == 1

    # Another question is no other request: the answer holds for person and class.
    _say(client, cid, "Und im Dezember?")
    assert len(fake_map.calls) == 1


def test_the_cache_is_kept_per_person_and_class_and_ends(
    mcp_client: Callable[..., TestClient], fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    km: KnowledgeMap = client.app.state.work.mcp.knowledge_map  # type: ignore[attr-defined]
    now = [0.0]
    km._clock = lambda: now[0]
    from work_bff.auth.sessions import Principal

    def person(sub: str) -> Principal:
        return Principal("h", sub, "n", "e@example.org", ("work-user",), "c", None, None)  # type: ignore[arg-type]

    async def fake_ask(principal: Any, data_class: str) -> MapAnswer:
        fake_map.calls.append({"data_class": data_class})
        return MapAnswer({"crm": MapCandidate("crm", "x")}, {}, True, fake_map.map_hash, None)

    km._ask = fake_ask  # type: ignore[method-assign]

    async def run() -> None:
        await km._answer(person("a"), "internal")
        await km._answer(person("a"), "internal")
        assert len(fake_map.calls) == 1
        await km._answer(person("b"), "internal")
        await km._answer(person("a"), "confidential")
        assert len(fake_map.calls) == 3
        now[0] += 61
        await km._answer(person("a"), "internal")
        assert len(fake_map.calls) == 4
        # A new map hash ends what was cached for the person and class.
        fake_map.map_hash = "h2"
        now[0] += 61
        await km._answer(person("a"), "internal")
        await km._answer(person("a"), "internal")
        assert len(fake_map.calls) == 5

    client.portal.call(run)  # type: ignore[union-attr]


def test_no_question_text_is_logged(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    fake_map.serve(("crm", CRM_TEXT))
    fake_llm.choice = "kein Json"

    with caplog.at_level(logging.DEBUG):
        _say(client, _new_conversation(client), "GEHEIME-FRAGE-4711 zum Vertrag")

    assert "GEHEIME-FRAGE" not in caplog.text


# --- the answer of the map, parsed -----------------------------------------------------------


def test_the_answer_is_read_as_the_contract_has_it() -> None:
    answer = parse(
        {
            "candidates": [
                {
                    "server_id": "crm",
                    "source_ids": ["s1"],
                    "system": "CRM",
                    "text": "t",
                    "key_tools": ["a"],
                    "max_class": "internal",
                    "unverified": True,
                    "tools": [{"name": "a", "effect": "read", "max_class": "internal"}],
                    "tools_withheld": 2,
                    "class_checked": True,
                }
            ],
            "excluded": [
                {"server_id": "wiki", "reason": "class_too_high"},
                {"server_id": "zoo", "reason": "a reason of a later version"},
            ],
            "class_checked": False,
            "abstention_code": "no_visible_sources",
            "map_hash": "h",
            "as_of": "now",
        }
    )
    assert answer.candidates["crm"] == MapCandidate(
        "crm",
        "t",
        ("s1",),
        "CRM",
        ("a",),
        "internal",
        True,
        (knowledge_map.MapTool("a", "read", "internal"),),
        2,
        True,
    )
    assert answer.candidates["crm"].checked
    # A reason this version does not know still excludes, with a neutral reason.
    assert answer.excluded == {"wiki": "class_too_high", "zoo": knowledge_map.NOT_OFFERED}
    assert (answer.class_checked, answer.abstention, answer.map_hash) == (
        False,
        "no_visible_sources",
        "h",
    )


def test_the_map_knows_a_server_by_its_catalogue_entry() -> None:
    from work_bff.db import McpServer

    entry = McpServer(
        config={"catalogue": {"entry": "crm"}}, source_key="k", slug="a", origin="x", url="u"
    )
    by_hand = McpServer(config={}, slug="b", origin="manual", url="u")
    assert knowledge_map.catalogue_id(entry) == "crm"
    # A server added by hand has none: the map cannot name it, so it is never offered.
    assert knowledge_map.catalogue_id(by_hand) == ""
    answer = MapAnswer({"crm": MapCandidate("crm", "x")}, {}, True, None, None)
    binding = knowledge_map.Binding(answer)
    assert binding.reason(entry) is None
    # Like an unverified one: only with the setting.
    assert binding.reason(by_hand) == knowledge_map.NOT_IN_MAP
    assert knowledge_map.Binding(answer, allow_unverified=True).reason(by_hand) is None
    # The map unreachable beats everything.
    assert knowledge_map.Binding(None, allow_unverified=True).reason(by_hand) == (
        knowledge_map.MAP_UNREACHABLE
    )


def _with_tools(server_id: str, text: str, names: list[str], **fields: Any) -> dict[str, Any]:
    tools = [{"name": n, "effect": "read"} for n in names]
    return {"server_id": server_id, "text": text, "tools": tools, **fields}


def test_only_the_tools_the_map_lists_are_offered(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:3])
    fake_map.serve(_with_tools("crm", CRM_TEXT, [CRM[0], CRM[2], "unbekannt"], class_checked=True))
    fake_llm.choice = '["crm"]'

    _say(client, _new_conversation(client), "Welche Angebote sind offen?")

    assert _offered(fake_llm.requests[-1]) == ["crm__crm_00", "crm__crm_02"]


def test_a_server_the_person_switched_on_gets_the_maps_tools_only(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:3])
    cid = _new_conversation(client)
    _put(client, cid, ["crm"], auto=False)
    fake_map.serve(_with_tools("crm", CRM_TEXT, [CRM[1]], class_checked=True))

    _say(client, cid)

    assert _offered(fake_llm.requests[-1]) == ["crm__crm_01"]


@pytest.mark.parametrize("strict", [False, True])
def test_a_candidate_whose_class_the_map_did_not_check(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap, strict: bool
) -> None:
    client = _bound(mcp_client, knowledge_map_require_class_check=strict)
    approve(client, "crm", CRM[:2])
    approve(client, "qdrant", ["search"])
    # crm lists no tools (the workplace's own filter applies); qdrant is checked.
    fake_map.serve(
        ("crm", CRM_TEXT), _with_tools("qdrant", "Dokumente", ["search"], class_checked=True)
    )
    fake_llm.choice = '["crm", "qdrant"]'

    events = _say(client, _new_conversation(client))

    if strict:
        assert _candidates(fake_llm) == {"qdrant"}
        assert _notes(events) == [("Crm", "class_unchecked")]
    else:
        assert _candidates(fake_llm) == {"crm", "qdrant"}
        assert _notes(events) == []
        assert _offered(fake_llm.requests[-1]) == ["crm__crm_00", "crm__crm_01", "qdrant__search"]


def test_an_unknown_reason_is_neutral_and_logged_once(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    caplog: pytest.LogCaptureFixture,
) -> None:
    knowledge_map._unknown_reasons.clear()
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    approve(client, "qdrant", ["search"])
    fake_map.serve(("qdrant", "Dokumente"))
    fake_map.excluded = [{"server_id": "crm", "reason": "erfunden"}]
    fake_llm.choice = '["qdrant"]'
    cid = _new_conversation(client)

    with caplog.at_level(logging.WARNING):
        events = _say(client, cid, "eins")
        client.app.state.work.mcp.knowledge_map._answers.clear()  # type: ignore[attr-defined]
        _say(client, cid, "zwei")

    assert _notes(events) == [("Crm", "not_offered")]
    assert len([r for r in caplog.records if "unknown reason" in r.getMessage()]) == 1


# --- the call itself, and a confirmed write --------------------------------------------------


def _decide(client: TestClient, cid: str, requested: dict[str, Any]) -> list[tuple[str, Any]]:
    action = f"/api/v1/conversations/{cid}/actions/{requested['action_id']}"
    return read_events(client.post(action, json={"decision": "confirm"}))


def _forget(client: TestClient) -> None:
    """The map's answer and failures held so far are gone, as after their time."""
    km = client.app.state.work.mcp.knowledge_map  # type: ignore[attr-defined]
    km._answers.clear()
    km._failures.clear()


def _writing_client(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> tuple[TestClient, str, dict[str, Any]]:
    client = _bound(mcp_client)
    cid = _conversation_with_qdrant(client)
    fake_map.serve(_with_tools("qdrant", "Dokumente", ["search", "delete_collection"]))
    requested = _waiting_write(client, fake_llm, cid)
    assert fake_map.calls
    return client, cid, requested


def test_a_confirmed_write_runs_while_the_map_allows_it(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    qdrant: FakeMcpServer,
) -> None:
    client, cid, requested = _writing_client(mcp_client, fake_llm, fake_map)
    _forget(client)
    fake_llm.queue = [[test_mcp.delta("Erledigt."), "[DONE]"]]

    events = _decide(client, cid, requested)

    assert len(qdrant.calls) == 1
    assert ("confirm.resolved", {"id": requested["id"], "status": "confirmed"}) in events


@pytest.mark.parametrize("since", ["excluded", "tool_unlisted", "unreachable"])
def test_a_confirmed_write_is_not_run_once_the_map_no_longer_allows_it(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    qdrant: FakeMcpServer,
    since: str,
) -> None:
    client, cid, requested = _writing_client(mcp_client, fake_llm, fake_map)
    if since == "excluded":
        fake_map.serve()
        fake_map.excluded = [{"server_id": "qdrant", "reason": "class_too_high"}]
    elif since == "tool_unlisted":
        fake_map.serve(_with_tools("qdrant", "Dokumente", ["search"]))
    else:
        fake_map.status = 503
    _forget(client)
    fake_llm.queue = [[test_mcp.delta("Nichts getan."), "[DONE]"]]

    events = _decide(client, cid, requested)

    assert qdrant.calls == []
    assert ("confirm.resolved", {"id": requested["id"], "status": "expired"}) in events
    reason = {
        "excluded": "class_too_high",
        "tool_unlisted": "not_offered",
        "unreachable": "map_unreachable",
    }[since]
    # The person sees why, in the notes of the step, and the model is told.
    notes = _started(events)["tool_picks"]
    assert [p["reason"] for p in notes if "reason" in p] == [reason]
    assert reason in fake_llm.requests[-1]["messages"][-1]["content"]
    messages = client.get(f"/api/v1/conversations/{cid}").json()["messages"]
    assert [t["status"] for m in messages for t in m["tools"]] == ["expired"]
    # And the reason is still there when the conversation is loaded again.
    assert [p["reason"] for p in messages[-1]["tool_picks"] if "reason" in p] == [reason]


def test_every_call_is_checked_against_the_map_at_the_call(
    mcp_client: Callable[..., TestClient],
    fake_map: FakeMap,
    issuer: FakeIssuer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from work_bff.auth.sessions import Principal
    from work_bff.engine.tools import ToolRef
    from work_bff.mcp.toolbox import McpToolBox

    client = _bound(mcp_client)
    approve(client, "qdrant", ["search"], default_on=True)
    mcp = client.app.state.work.mcp  # type: ignore[attr-defined]
    person = Principal("h", "dev-user", "n", "e@example.org", ("work-user",), "c", None, None)  # type: ignore[arg-type]

    async def token(principal: Any, audience: str) -> str:
        return issuer.sign({"aud": audience, "azp": "papaia-work", "sub": principal.sub})

    monkeypatch.setattr(mcp, "audience_token", token)
    ref = ToolRef(
        model_name="qdrant__search",
        server_id=_id(client, "qdrant"),
        server_title="Vektorsuche",
        tool="search",
        tool_title="search",
        access="read",
        external=False,
        max_class="internal",
    )

    async def run() -> list[Any]:
        outcomes = []
        # Not among the map's candidates, then unreachable: refused, nothing sent to the server.
        for status in (200, 503):
            fake_map.status = status
            _forget(client)
            gate = mcp.knowledge_map.gate(person, "internal")
            box = McpToolBox(mcp, person, [], result_chars=1000, bound=gate.refusal)
            outcomes.append(await box.run(ref, {"q": "x"}, may_repeat=True))
        # Listed: the call is not refused (and another tool of the server is).
        fake_map.status = 200
        fake_map.serve(_with_tools("qdrant", "Dokumente", ["search"]))
        _forget(client)
        gate = mcp.knowledge_map.gate(person, "internal")
        server = await mcp.server(ref.server_id)
        outcomes += [await gate.refusal(server, "search"), await gate.refusal(server, "drop")]
        return outcomes

    refused, unreachable, allowed, other = client.portal.call(run)  # type: ignore[union-attr]
    assert "knowledge map" in refused.text and "not_in_map" in refused.text
    assert "map_unreachable" in unreachable.text
    assert (allowed, other) == (None, "not_offered")


def test_the_workplaces_own_tools_stay_when_the_map_fails(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client, calculation_tools="on")
    approve(client, "crm", CRM[:1], default_on=True)
    fake_map.status = 503

    events = _say(client, _new_conversation(client), "Was ist 12 mal 7?")

    assert _offered(fake_llm.requests[-1]) == [
        "calc__aggregate_table",
        "calc__calculate",
        "calc__convert_unit",
        "calc__date_calculate",
    ]
    assert _notes(events) == [("", "map_unreachable")]


def test_a_failed_token_exchange_fails_closed(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    issuer: FakeIssuer,
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    fake_map.serve(("crm", CRM_TEXT))
    issuer.refuse = "invalid_grant"

    events = _say(client, _new_conversation(client))

    assert _notes(events) == [("", "map_unreachable")]
    assert fake_map.calls == [] and fake_llm.choices == []


def test_an_unexpected_error_fails_closed_too(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    km = client.app.state.work.mcp.knowledge_map  # type: ignore[attr-defined]

    async def broken(principal: Any, data_class: str) -> MapAnswer:
        raise RuntimeError("GEHEIME-FRAGE-4711")

    km._ask = broken
    with caplog.at_level(logging.WARNING):
        events = _say(client, _new_conversation(client), "GEHEIME-FRAGE-4711")

    assert _notes(events) == [("", "map_unreachable")]
    assert dict(events)["turn.finished"]["message"]["status"] == "complete"
    assert "RuntimeError" in caplog.text and "GEHEIME-FRAGE" not in caplog.text


def test_one_persons_failure_does_not_block_another(
    mcp_client: Callable[..., TestClient], fake_map: FakeMap
) -> None:
    from work_bff.auth.sessions import Principal

    client = _bound(mcp_client)
    km: KnowledgeMap = client.app.state.work.mcp.knowledge_map  # type: ignore[attr-defined]

    asked: list[tuple[str, str]] = []

    async def ask(principal: Any, data_class: str) -> MapAnswer:
        asked.append((principal.sub, data_class))
        if principal.sub == "a":
            raise knowledge_map.MapUnavailable("status 503")
        return MapAnswer({"crm": MapCandidate("crm", "x")}, {}, True, None, None)

    km._ask = ask  # type: ignore[method-assign]

    def person(sub: str) -> Principal:
        return Principal("h", sub, "n", "e@example.org", ("work-user",), "c", None, None)  # type: ignore[arg-type]

    async def run() -> None:
        assert (await km.binding(person("a"), "internal")).answer is None
        assert (await km.binding(person("b"), "internal")).answer is not None
        # a stays refused for the short time without asking again, but the failure is a's in
        # that class only: in another class the map is asked.
        assert (await km.binding(person("a"), "internal")).answer is None
        assert asked == [("a", "internal"), ("b", "internal")]
        assert (await km.binding(person("a"), "confidential")).answer is None
        assert asked[-1] == ("a", "confidential")

    client.portal.call(run)  # type: ignore[union-attr]


def test_both_flags_on_do_not_let_an_unchecked_server_through() -> None:
    from work_bff.db import McpServer

    hand = McpServer(config={}, slug="b", origin="manual", url="u")
    unverified = McpServer(
        config={"catalogue": {"entry": "outbox"}}, source_key="k", slug="o", origin="x", url="u"
    )
    checked = McpServer(
        config={"catalogue": {"entry": "crm"}}, source_key="k2", slug="c", origin="x", url="u"
    )
    answer = MapAnswer(
        {
            "outbox": MapCandidate("outbox", "x", unverified=True),
            "crm": MapCandidate(
                "crm", "x", tools=(knowledge_map.MapTool("a"),), class_checked=True
            ),
        },
        {},
        False,
        None,
        None,
    )
    both = knowledge_map.Binding(answer, allow_unverified=True, require_class_check=True)
    assert both.reason(hand) == knowledge_map.CLASS_UNCHECKED
    assert both.reason(unverified) == knowledge_map.CLASS_UNCHECKED
    assert both.reason(checked) is None
    allow_only = knowledge_map.Binding(answer, allow_unverified=True)
    assert allow_only.reason(hand) is None and allow_only.reason(unverified) is None
    assert knowledge_map.Binding(answer, require_class_check=True).reason(unverified) == (
        knowledge_map.UNVERIFIED
    )


def test_the_class_check_is_on_by_default_and_an_empty_tool_list_is_not_offered(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    from work_bff.config import Settings

    assert Settings(secret_key="x" * 40, auth_mode="dev").knowledge_map_require_class_check
    # The tests' own helper switches it off; here it is as the installation has it.
    client = _client(mcp_client, **BOUND)
    approve(client, "crm", CRM[:1])
    approve(client, "qdrant", ["search"])
    fake_map.serve(("crm", CRM_TEXT), {"server_id": "qdrant", "text": "Dokumente", "tools": []})
    fake_llm.choice = '["crm", "qdrant"]'

    events = _say(client, _new_conversation(client))

    assert fake_llm.choices == []
    assert sorted(_notes(events)) == [
        ("Crm", "class_unchecked"),
        ("Vektorsuche", "class_unchecked"),
    ]
    assert "tools" not in fake_llm.requests[-1]


def test_a_url_that_is_not_internal_stops_the_start() -> None:
    from pydantic import ValidationError

    from work_bff.config import Settings

    base: dict[str, Any] = {
        "secret_key": "x" * 40,
        "auth_mode": "dev",
        "knowledge_map_binding": True,
    }
    with pytest.raises(ValidationError, match="internal"):
        Settings(**base, knowledge_map_url="https://map.example.org")
    Settings(
        **base, knowledge_map_url="https://map.example.org", mcp_internal_hosts="map.example.org"
    )


def _entry(entry: str) -> Any:
    from work_bff.db import McpServer

    config = {"catalogue": {"entry": entry}}
    return McpServer(config=config, source_key=entry, slug=entry, origin="x", url="u")


def test_a_real_answer_of_the_map_is_read() -> None:
    from pathlib import Path

    # An answer of the map's `candidates` operation for the class `confidential`, as the map's
    # own code builds it (a tool withheld, a server with no sources, servers left out).
    path = Path(__file__).parent / "fixtures" / "knowledge_map_candidates.json"
    answer = parse(json.loads(path.read_text()))

    crm = answer.candidates["crm"]
    assert [t.name for t in crm.tools] == ["search_customers", "update_customer"]
    assert (crm.tools_withheld, crm.max_class, crm.class_checked, crm.checked) == (
        1,
        "confidential",
        True,
        True,
    )
    assert crm.source_ids == ("crm.main",) and "\n" in crm.text
    outbox = answer.candidates["outbox"]
    assert outbox.unverified and outbox.checked and outbox.key_tools == ()
    assert answer.excluded == {
        "hr": "class_too_high",
        "notes": "class_too_high",
        "wiki": "class_too_high",
    }
    assert answer.class_checked is True and answer.map_hash.startswith("sha256:")  # type: ignore[union-attr]
    binding = knowledge_map.Binding(answer, require_class_check=True)
    assert [binding.reason(_entry(e)) for e in ("crm", "vault", "outbox", "hr", "erp")] == [
        None,
        None,
        knowledge_map.UNVERIFIED,
        "class_too_high",
        knowledge_map.NOT_IN_MAP,
    ]
    assert knowledge_map.Binding(answer, True, True).reason(_entry("outbox")) is None
    assert binding.tools(_entry("crm")) == {"search_customers", "update_customer"}


def test_an_empty_tool_list_with_key_tools_means_no_tools_known() -> None:
    answer = parse(
        {
            "candidates": [
                {
                    "server_id": "wiki",
                    "text": "t",
                    "key_tools": ["search_pages"],
                    "tools": [],
                    "class_checked": True,
                }
            ],
            "excluded": [],
            "class_checked": False,
        }
    )
    wiki = answer.candidates["wiki"]
    assert wiki.key_tools == ("search_pages",) and not wiki.checked
    # No limit on the tools from the map, and with the class check on, not offered.
    assert knowledge_map.Binding(answer).tools(_entry("wiki")) is None
    assert knowledge_map.Binding(answer).reason(_entry("wiki")) is None
    strict = knowledge_map.Binding(answer, require_class_check=True)
    assert strict.reason(_entry("wiki")) == knowledge_map.CLASS_UNCHECKED


def test_failures_are_kept_in_bounded_number(
    mcp_client: Callable[..., TestClient], fake_map: FakeMap
) -> None:
    from work_bff.auth.sessions import Principal

    client = _bound(mcp_client)
    km: KnowledgeMap = client.app.state.work.mcp.knowledge_map  # type: ignore[attr-defined]
    now = [0.0]
    km._clock = lambda: now[0]

    async def down(principal: Any, data_class: str) -> MapAnswer:
        raise knowledge_map.MapUnavailable("status 503")

    km._ask = down  # type: ignore[method-assign]

    async def run() -> None:
        for n in range(knowledge_map.MAX_ENTRIES + 100):
            who = Principal("h", f"p{n}", "n", "e@example.org", ("w",), "c", None, None)  # type: ignore[arg-type]
            await km.binding(who, "internal")
        assert len(km._failures) == knowledge_map.MAX_ENTRIES

    client.portal.call(run)  # type: ignore[union-attr]


def test_the_openapi_description_of_a_pick_keeps_its_fields(
    mcp_client: Callable[..., TestClient],
) -> None:
    client = _client(mcp_client)
    schemas = client.app.openapi()["components"]["schemas"]  # type: ignore[attr-defined]
    fields = set(schemas["ToolPick"]["properties"])
    assert {"server_id", "title", "sign_in", "ask", "reason"} <= fields


@pytest.mark.parametrize("status", [401, 403])
def test_a_map_that_says_no_is_told_from_one_that_is_out_of_reach(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    caplog: pytest.LogCaptureFixture,
    status: int,
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1], default_on=True)
    fake_map.status = status
    cid = _new_conversation(client)

    with caplog.at_level(logging.WARNING):
        first = _say(client, cid, "eins")
        second = _say(client, cid, "zwei")

    # Fails closed like an outage, with a reason of its own, also while the failure is remembered.
    for turn in (first, second):
        assert _notes(turn) == [("", "map_refused")]
    assert all("tools" not in r for r in fake_llm.requests)
    lines = [r.getMessage() for r in caplog.records if "knowledge map" in r.getMessage()]
    assert len(lines) == 1 and f"status {status}" in lines[0]
    assert len(fake_map.calls) == 1


def test_a_refused_token_exchange_for_the_maps_audience_is_a_refusal(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    issuer: FakeIssuer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    fake_map.serve(("crm", CRM_TEXT))
    # The identity provider grants the workplace no exchange for the audience (no pairing).
    issuer.refuse = "invalid_scope"

    with caplog.at_level(logging.WARNING):
        events = _say(client, _new_conversation(client))

    assert _notes(events) == [("", "map_refused")]
    assert fake_map.calls == [] and fake_llm.choices == []
    assert "exchange_refused" in caplog.text


def _withheld(n: int, reason: str, *, hand: bool = False) -> list[dict[str, Any]]:
    return [
        knowledge_map.note(f"{reason}-{hand}-{i}", f"S{reason}{hand}{i}", reason, hand=hand)
        for i in range(n)
    ]


def test_nine_withheld_servers_show_the_most_important_three_and_count_the_rest() -> None:
    notes = [
        *_withheld(2, knowledge_map.NOT_IN_MAP),
        *_withheld(2, knowledge_map.CLASS_TOO_HIGH),
        *_withheld(1, knowledge_map.CLASS_TOO_HIGH, hand=True),
        *_withheld(2, knowledge_map.NO_ACCESS),
        *_withheld(1, knowledge_map.CLASS_UNCHECKED),
        *_withheld(1, knowledge_map.NOT_OFFERED),
    ]
    assert len(notes) == 9

    shown = knowledge_map.finish_notes(notes)

    # no_access first, then class_too_high with the server the person switched on before the
    # default ones; the other five are counted.
    assert [(n["reason"], n["title"]) for n in shown[:3]] == [
        ("no_access", "Sno_accessFalse0"),
        ("no_access", "Sno_accessFalse1"),
        ("class_too_high", "Sclass_too_highTrue0"),
    ]
    assert shown[3]["reason"] == "more" and shown[3]["count"] == 6
    assert len(shown) == 4
    # The mark used for the order does not leave.
    assert all("_hand" not in n for n in shown)
    # Few notes: no counting line.
    assert len(knowledge_map.finish_notes(_withheld(3, knowledge_map.NO_ACCESS))) == 3


def test_a_failure_of_the_map_is_said_once_and_alone() -> None:
    notes = [
        *_withheld(2, knowledge_map.NO_ACCESS),
        knowledge_map.note("", "", knowledge_map.MAP_UNREACHABLE),
        knowledge_map.note("", "", knowledge_map.MAP_UNREACHABLE),
        knowledge_map.note("", "", knowledge_map.MAP_REFUSED),
    ]
    assert [n["reason"] for n in knowledge_map.finish_notes(notes)] == ["map_refused"]


def test_the_notes_of_the_choice_and_of_the_selection_are_cut_together() -> None:
    chosen = {"server_id": "a", "title": "A", "sign_in": False, "ask": False}
    merged = knowledge_map.with_notes(
        [chosen, *_withheld(2, knowledge_map.CLASS_TOO_HIGH)],
        _withheld(3, knowledge_map.NO_ACCESS, hand=True),
    )
    assert merged[0] == chosen
    assert [n["reason"] for n in merged[1:]] == ["no_access"] * 3 + ["more"]
    assert merged[-1]["count"] == 2


# --- where the binding meets the workplace's own limits ---------------------------------------


def _limits(server_id: str, limits: dict[str, str], **fields: Any) -> dict[str, Any]:
    """A candidate whose tools carry the map's class limits."""
    tools = [{"name": n, "effect": "read", "max_class": c} for n, c in limits.items()]
    fields = {"class_checked": True, "text": server_id, **fields}
    return {"server_id": server_id, "tools": tools, **fields}


def _person(*roles: str, sub: str = "dev-user") -> Any:
    from work_bff.auth.sessions import Principal

    return Principal("h", sub, "n", "e@example.org", roles, "c", None, None)  # type: ignore[arg-type]


def test_a_call_long_after_the_list_reads_the_map_again(
    mcp_client: Callable[..., TestClient], fake_map: FakeMap, issuer: FakeIssuer
) -> None:
    client = _bound(mcp_client)
    approve(client, "qdrant", ["search"])
    mcp = client.app.state.work.mcp  # type: ignore[attr-defined]

    async def token(principal: Any, audience: str) -> str:
        return issuer.sign({"aud": audience, "azp": "papaia-work", "sub": principal.sub})

    mcp.audience_token = token
    fake_map.serve(_with_tools("qdrant", "Dokumente", ["search"]))
    server_id = _id(client, "qdrant")

    async def run() -> None:
        gate = mcp.knowledge_map.gate(_person("work-user"), "internal")
        server = await mcp.server(server_id)
        assert (await gate.binding()).reason(server) is None
        assert await gate.refusal(server, "search") is None
        assert len(fake_map.calls) == 1
        # The step still runs when the answer's time is over and the map says no by now.
        fake_map.serve()
        _forget(client)
        assert await gate.refusal(server, "search") == "not_in_map"

    client.portal.call(run)  # type: ignore[union-attr]


def test_the_maps_class_limit_of_a_tool_holds_after_a_higher_result(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    servers: dict[str, FakeMcpServer],
) -> None:
    client = _bound(mcp_client, knowledge_map_require_class_check=True)
    approve(client, "crm", CRM[:2], max_class="confidential")
    fake_map.serve(_limits("crm", {CRM[0]: "confidential", CRM[1]: "internal"}))
    servers["crm-mcp"].result_class = "confidential"
    fake_llm.choice = '["crm"]'
    fake_llm.queue = [
        [test_mcp.tool_call("crm__crm_00", {"q": "Muster"}), "[DONE]"],
        # Named although it is no longer offered.
        [test_mcp.tool_call("crm__crm_01", {"q": "Muster"}, "call_2"), "[DONE]"],
        [test_mcp.delta("Fertig."), "[DONE]"],
    ]

    _say(client, _new_conversation(client))

    assert _offered(fake_llm.requests[0]) == ["crm__crm_00", "crm__crm_01"]
    assert _offered(fake_llm.requests[1]) == ["crm__crm_00"]
    assert [name for name, _ in servers["crm-mcp"].calls] == [CRM[0]]
    note = fake_llm.requests[-1]["messages"][-1]["content"]
    assert note.startswith("crm_01 of Crm is not offered")


def test_a_write_the_map_holds_lower_is_not_asked_for_after_a_higher_result(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    qdrant: FakeMcpServer,
) -> None:
    client = _bound(mcp_client, knowledge_map_require_class_check=True)
    cid = _conversation_with_qdrant(client)
    fake_map.serve(_limits("qdrant", {"search": "confidential", "delete_collection": "internal"}))
    qdrant.result_class = "confidential"
    delete = test_mcp.tool_call("qdrant__delete_collection", {"q": "alt"}, "call_2")
    delete["choices"][0]["delta"]["tool_calls"][0]["index"] = 1
    fake_llm.queue = [
        [test_mcp.tool_call("qdrant__search", {"q": "Vertrag"}), delete, "[DONE]"],
        [test_mcp.delta("Nicht gelöscht."), "[DONE]"],
    ]

    events = _say(client, cid)

    assert "confirm.requested" not in [name for name, _ in events]
    assert [name for name, _ in qdrant.calls] == ["search"]


def test_a_tool_the_map_holds_lower_gets_a_name_the_gateway_does_not_know(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    tmp_path: Path,
) -> None:
    key_file = tmp_path / "memory-key"
    key_file.write_text("5e" * 32, encoding="ascii")
    client = _bound(mcp_client, memory_key_file=str(key_file))
    cid = _conversation_with_qdrant(client)
    fake_map.serve(_limits("qdrant", {"search": "confidential", "delete_collection": "internal"}))

    _say(client, cid)

    assert _offered(fake_llm.requests[-1]) == [
        "qdrant__search",
        "x_qdrant__delete_collection",
    ]


def test_the_cache_knows_the_roles_and_ends_with_a_sign_out(
    mcp_client: Callable[..., TestClient],
) -> None:
    client = _bound(mcp_client)
    mcp = client.app.state.work.mcp  # type: ignore[attr-defined]
    km: KnowledgeMap = mcp.knowledge_map
    asked: list[tuple[str, tuple[str, ...]]] = []

    async def ask(principal: Any, data_class: str) -> MapAnswer:
        asked.append((principal.sub, principal.roles))
        return MapAnswer({}, {}, True, None, None)

    km._ask = ask  # type: ignore[method-assign]

    async def run() -> None:
        await km.binding(_person("work-user", "hr"), "internal")
        await km.binding(_person("hr", "work-user"), "internal")
        assert len(asked) == 1
        # A role taken away: the answer given for more roles is not reused.
        await km.binding(_person("work-user"), "internal")
        assert len(asked) == 2
        mcp.signed_out("dev-user")
        await km.binding(_person("work-user"), "internal")
        assert len(asked) == 3

    client.portal.call(run)  # type: ignore[union-attr]


def test_an_answer_that_is_too_large_is_not_read(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    fake_map.serve(("crm", "x" * (knowledge_map.MAX_ANSWER_BYTES + 1)))

    events = _say(client, _new_conversation(client))

    assert _notes(events) == [("", "map_unreachable")]
    assert fake_llm.choices == []


@pytest.mark.parametrize(("withheld", "reason"), [(0, "not_offered"), (2, "class_too_high")])
def test_a_server_of_which_the_map_lists_no_approved_tool_is_not_chosen(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    withheld: int,
    reason: str,
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    approve(client, "qdrant", ["search"])
    fake_map.serve(
        _with_tools("crm", CRM_TEXT, [CRM[5]], tools_withheld=withheld, class_checked=True),
        _with_tools("qdrant", "Dokumente", ["search"], class_checked=True),
    )
    fake_llm.choice = '["crm", "qdrant"]'
    cid = _new_conversation(client)

    events = _say(client, cid)

    assert _candidates(fake_llm) == {"qdrant"}
    assert _picks(events) == ["Vektorsuche"]
    assert _notes(events) == [("Crm", reason)]
    # Switched on by the person, it gives the same reason.
    _put(client, cid, ["crm"], auto=False)
    assert _notes(_say(client, cid)) == [("Crm", reason)]


def test_the_choice_reads_the_id_the_maps_texts_name() -> None:
    from work_bff.mcp import choice

    search = choice.Candidate(
        "1", "qdrant-collections", "Search", "", (), "text", "qdrant.collections"
    )
    other = choice.Candidate("2", "crm", "Crm", "", (), "text", "crm")

    assert choice.read('["qdrant.collections"]', [search, other]) == ["1"]
    assert choice.read('["qdrant-collections", "crm"]', [search, other]) == ["1", "2"]


@pytest.mark.parametrize("decision", ["confirm", "decline"])
def test_the_step_after_a_decision_says_what_holds_now(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    qdrant: FakeMcpServer,
    decision: str,
) -> None:
    client, cid, requested = _writing_client(mcp_client, fake_llm, fake_map)
    fake_map.status = 503
    _forget(client)
    fake_llm.queue = [[test_mcp.delta("Nichts getan."), "[DONE]"]]

    action = f"/api/v1/conversations/{cid}/actions/{requested['action_id']}"
    events = read_events(client.post(action, json={"decision": decision}))

    assert qdrant.calls == []
    status = "expired" if decision == "confirm" else "declined"
    assert ("confirm.resolved", {"id": requested["id"], "status": status}) in events
    assert _notes(events) == [("", "map_unreachable")]
    # A map that is back leaves no note behind from the step before.
    fake_map.status = 200
    _forget(client)
    fake_llm.queue = [[tool_call_delete(), "[DONE]"]]
    again = _say(client, cid, "nochmal")
    [second] = [data for name, data in again if name == "confirm.requested"]
    assert _notes(again) == []
    fake_llm.queue = [[test_mcp.delta("Erledigt."), "[DONE]"]]
    action = f"/api/v1/conversations/{cid}/actions/{second['action_id']}"
    assert _notes(read_events(client.post(action, json={"decision": decision}))) == []


def tool_call_delete() -> dict[str, Any]:
    return test_mcp.tool_call("qdrant__delete_collection", {"q": "alt"})  # type: ignore[no-any-return]


@pytest.mark.parametrize("setting", ["input_data_class", "text_data_class"])
def test_a_waiting_write_above_its_operation_keeps_the_workplaces_reason(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    qdrant: FakeMcpServer,
    setting: str,
) -> None:
    client, cid, requested = _writing_client(mcp_client, fake_llm, fake_map)
    client = mcp_client(**{**BOUND, "knowledge_map_require_class_check": False, setting: "special"})
    test_mcp.sign_in(client)
    fake_llm.queue = [[test_mcp.delta("Nichts getan."), "[DONE]"]]

    events = _decide(client, cid, requested)

    assert qdrant.calls == []
    assert ("confirm.resolved", {"id": requested["id"], "status": "expired"}) in events
    note = fake_llm.requests[-1]["messages"][-1]["content"]
    assert "above its data class" in note and "knowledge map" not in note


def test_a_waiting_write_the_map_holds_below_the_class_by_now_is_not_run(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    qdrant: FakeMcpServer,
) -> None:
    client, cid, requested = _writing_client(mcp_client, fake_llm, fake_map)
    # Listed still, but only up to a class below the one of the conversation.
    fake_map.serve(_limits("qdrant", {"search": "internal", "delete_collection": "public"}))
    _forget(client)
    calls = len(qdrant.calls)
    fake_llm.queue = [[test_mcp.delta("Nichts getan."), "[DONE]"]]

    events = _decide(client, cid, requested)

    assert len(qdrant.calls) == calls
    assert _notes(events) == [("Vektorsuche", "class_too_high")]


def test_a_server_chosen_for_the_question_and_withheld_since_is_named(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    qdrant: FakeMcpServer,
) -> None:
    client = _bound(mcp_client)
    approve(client, "qdrant", ["search", "delete_collection"])
    cid = _new_conversation(client)
    fake_map.serve(_with_tools("qdrant", "Dokumente", ["search", "delete_collection"]))
    fake_llm.choice = '["qdrant"]'
    requested = _waiting_write(client, fake_llm, cid)
    fake_map.serve()
    fake_map.excluded = [{"server_id": "qdrant", "reason": "class_too_high"}]
    _forget(client)
    fake_llm.queue = [[test_mcp.delta("Nichts getan."), "[DONE]"]]

    action = f"/api/v1/conversations/{cid}/actions/{requested['action_id']}"
    events = read_events(client.post(action, json={"decision": "decline"}))

    assert _notes(events) == [("Vektorsuche", "class_too_high")]


@pytest.mark.parametrize("own", [False, True])
def test_a_reason_of_a_newer_map_is_noted_also_for_a_default_server(
    mcp_client: Callable[..., TestClient],
    fake_llm: FakeLiteLLM,
    fake_map: FakeMap,
    own: bool,
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1], default_on=not own)
    cid = _new_conversation(client)
    if own:
        _put(client, cid, ["crm"], auto=False)
    fake_map.excluded = [{"server_id": "crm", "reason": "newer"}]

    assert _notes(_say(client, cid)) == [("Crm", "not_offered")]


def test_the_export_tells_a_note_from_a_chosen_server(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, fake_map: FakeMap
) -> None:
    client = _bound(mcp_client)
    approve(client, "crm", CRM[:1])
    approve(client, "qdrant", ["search"])
    fake_map.serve(("qdrant", "Dokumente"))
    fake_map.excluded = [{"server_id": "crm", "reason": "no_access"}]
    fake_llm.choice = '["qdrant"]'
    _say(client, _new_conversation(client))

    export = client.get("/api/v1/me/export").json()

    [answer] = [m for m in export["conversations"][0]["messages"] if m["role"] == "assistant"]
    assert answer["tool_picks"] == ["Vektorsuche"]
    assert answer["tools_not_offered"] == [{"title": "Crm", "reason": "no_access"}]
    schema = Path(me_data.__file__).with_name("work-export-1.json").read_text(encoding="utf-8")
    Draft202012Validator(json.loads(schema)).validate(export)
