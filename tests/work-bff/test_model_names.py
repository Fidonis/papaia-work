"""The names persons read for the aliases of the gateway (`work_bff/engine/names.py`)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import FakeLiteLLM, assert_envelope, read_events
from work_bff.engine import llm as llm_module
from work_bff.engine import names
from work_bff.engine.llm import LLMClient, LLMError
from work_bff.engine.names import Behind


def names_file(tmp_path: Path, **models: Any) -> Path:
    path = tmp_path / "model-names.json"
    entries = {
        alias.replace("_", "-"): value
        if isinstance(value, dict)
        else {"models": value, "vision": False}
        for alias, value in models.items()
    }
    path.write_text(json.dumps({"format": names.FORMAT, "models": entries}), encoding="utf-8")
    return path


@pytest.fixture
def stack(
    make_client: Callable[..., TestClient], fake_llm: FakeLiteLLM
) -> Callable[..., TestClient]:
    """The workplace beside a gateway of the core: its key lists aliases, and the information
    route is closed to it."""

    def factory(path: Path, *aliases: str, **settings: Any) -> TestClient:
        fake_llm.info_allowed = False
        fake_llm.model_info = [{"model_name": alias} for alias in aliases or ("papaia-chat",)]
        client = make_client(model_names_file=str(path), models_cache_seconds=0, **settings)
        client.get("/auth/login")
        client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
        return client

    return factory


def test_an_answer_keeps_the_name_of_its_model(
    stack: Callable[..., TestClient], fake_llm: FakeLiteLLM, tmp_path: Path
) -> None:
    client = stack(names_file(tmp_path, papaia_chat=["model-one"]))
    listed = client.get("/api/v1/models").json()
    assert (listed["models"], listed["names"]) == (["papaia-chat"], {"papaia-chat": "model-one"})

    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    url = f"/api/v1/conversations/{cid}/messages"
    events = read_events(client.post(url, json={"content": "Hallo", "locale": "de"}))
    assert next(data for name, data in events if name == "turn.started")["model"] == "model-one"

    names_file(tmp_path, papaia_chat=["model-two"])
    client.post(url, json={"content": "Und jetzt?", "locale": "de"})

    stored = client.get(f"/api/v1/conversations/{cid}").json()
    answers = [m["model"] for m in stored["messages"] if m["role"] == "assistant"]
    assert answers == ["model-one", "model-two"]
    # Requests and the conversation go on naming the alias.
    assert stored["model"] == "papaia-chat"
    assert [request["model"] for request in fake_llm.requests] == ["papaia-chat"] * 2


def test_without_the_file_people_read_the_alias(
    stack: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = stack(tmp_path / "missing.json")
    assert client.get("/api/v1/models").json()["names"] == {}
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Hallo", "locale": "de"})
    stored = client.get(f"/api/v1/conversations/{cid}").json()
    assert stored["messages"][-1]["model"] == "papaia-chat"


def test_the_file_says_which_model_sees_pictures(
    stack: Callable[..., TestClient], tmp_path: Path
) -> None:
    path = names_file(
        tmp_path, papaia_chat=["blind"], papaia_big={"models": ["seeing"], "vision": True}
    )
    body = stack(path, "papaia-chat", "papaia-big").get("/api/v1/models").json()
    assert body["vision"] == ["papaia-big"]


async def test_the_file_names_the_model_behind_an_embedding_alias(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/model/info":
            return httpx.Response(403)
        return httpx.Response(200, json={"data": [{"id": "papaia-chat"}, {"id": "papaia-embed"}]})

    path = names_file(tmp_path, papaia_embed=["vectors-one"])
    llm = LLMClient(
        base_url="http://x",
        api_key="k",
        timeout=5,
        allowlist=[],
        default_model="",
        cache_seconds=0,
        transport=httpx.MockTransport(handler),
        not_chat=("papaia-embed",),
        names_file=str(path),
    )
    assert await llm.model_behind("papaia-embed") == "vectors-one"
    names_file(tmp_path, papaia_embed=["vectors-two"])
    assert await llm.model_behind("papaia-embed") == "vectors-two"
    # Not offered for conversations, so not named there either.
    assert await llm.shown() == {}
    await llm.aclose()


def test_a_stored_choice_that_is_no_longer_offered_counts_as_none(
    stack: Callable[..., TestClient], fake_llm: FakeLiteLLM, tmp_path: Path
) -> None:
    both = ("papaia-chat", "papaia-structured")
    client = stack(names_file(tmp_path, papaia_chat=["one"]), *both)
    old = "papaia-structured"
    cid = client.post("/api/v1/conversations", json={"model": old}).json()["id"]
    client.patch("/api/v1/me/settings", json={"default_model": old})

    # The core takes the alias off the key of the workplace.
    fake_llm.model_info = [{"model_name": "papaia-chat"}]
    created = client.post("/api/v1/conversations", json={"model": old})
    assert created.status_code == 201, created.text
    for conversation in (cid, created.json()["id"]):
        url = f"/api/v1/conversations/{conversation}/messages"
        body = {"content": "Hallo", "locale": "de", "model": old}
        read_events(client.post(url, json=body))
        stored = client.get(f"/api/v1/conversations/{conversation}").json()
        assert stored["model"] == "papaia-chat"
    assert [request["model"] for request in fake_llm.requests] == ["papaia-chat"] * 2
    # A model nobody stored is still refused.
    refused = client.post("/api/v1/conversations", json={"model": "papaia-other"})
    assert_envelope(refused, "WORK-CHAT-001", 422)


async def test_the_file_takes_a_name_back(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/model/info":
            return httpx.Response(403)
        return httpx.Response(200, json={"data": [{"id": "papaia-chat"}, {"id": "papaia-embed"}]})

    path = names_file(tmp_path, papaia_chat=["org/one"], papaia_embed=["vectors-one"])
    llm = LLMClient(
        base_url="http://x",
        api_key="k",
        timeout=5,
        allowlist=[],
        default_model="",
        cache_seconds=0,
        transport=httpx.MockTransport(handler),
        not_chat=("papaia-embed",),
        names_file=str(path),
    )
    assert await llm.shown() == {"papaia-chat": "org/one"}
    # While the file cannot be read, what it last said stays.
    path.write_text("{", encoding="utf-8")
    assert await llm.shown() == {"papaia-chat": "org/one"}
    assert await llm.model_behind("papaia-embed") == "vectors-one"
    # The core leaves an alias out whose model has no name it may pass on: another model may
    # stand behind it, so neither the name nor the mark of the vectors stays.
    names_file(tmp_path)
    assert await llm.shown() == {}
    assert await llm.model_behind("papaia-embed") == ""
    await llm.aclose()


async def test_a_failing_information_route_keeps_what_it_said() -> None:
    answers = [200, 500]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/model/info":
            entry = {"model_name": "papaia-embed", "litellm_params": {"model": "p/vectors"}}
            return httpx.Response(answers.pop(0), json={"data": [entry]})
        return httpx.Response(200, json={"data": [{"id": "papaia-embed"}]})

    llm = LLMClient(
        base_url="http://x",
        api_key="k",
        timeout=5,
        allowlist=[],
        default_model="",
        cache_seconds=0,
        transport=httpx.MockTransport(handler),
    )
    assert await llm.model_behind("papaia-embed") == "p/vectors"
    # Another value here would have the vectors of all files made anew.
    assert await llm.model_behind("papaia-embed") == "p/vectors"
    assert answers == []
    await llm.aclose()


def test_a_gateway_that_tells_needs_no_file(
    make_client: Callable[..., TestClient], fake_llm: FakeLiteLLM
) -> None:
    fake_llm.model_info = [
        {"model_name": "papaia-chat", "litellm_params": {"model": "provider/org/large"}}
    ]
    client = make_client()
    client.get("/auth/login")
    assert client.get("/api/v1/models").json()["names"] == {"papaia-chat": "org/large"}


@pytest.mark.parametrize(
    ("offered", "behind", "expected"),
    [
        (["papaia-chat"], {"papaia-chat": ("one",)}, {"papaia-chat": "one"}),
        # Several models: which one answers is not known in advance.
        (["papaia-chat"], {"papaia-chat": ("one", "two")}, {}),
        # A model's own name stays, whatever its route calls.
        (["own-name"], {"own-name": ("one",)}, {}),
        # One model under two names, or under an alias and its own name.
        (
            ["papaia-chat", "papaia-fast"],
            {"papaia-chat": ("one",), "papaia-fast": ("one",)},
            {"papaia-chat": "one (papaia-chat)", "papaia-fast": "one (papaia-fast)"},
        ),
        (["papaia-chat", "one"], {"papaia-chat": ("one",)}, {"papaia-chat": "one (papaia-chat)"}),
    ],
)
def test_shown_names(
    offered: list[str], behind: dict[str, tuple[str, ...]], expected: dict[str, str]
) -> None:
    assert names.shown(offered, behind) == expected


@pytest.mark.parametrize(
    "text", ["{", "[]", '{"format": "other/1", "models": {}}', '{"format": "papaia.model-names/1"}']
)
def test_a_file_that_cannot_be_read_counts_as_missing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, text: str
) -> None:
    path = tmp_path / "model-names.json"
    path.write_text(text, encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        assert names.read(str(path)) is None
    assert "model names" in caplog.text


def test_entries_without_a_model_are_left_out(tmp_path: Path) -> None:
    path = names_file(
        tmp_path, papaia_chat=["one"], papaia_a=[], papaia_b=[1], papaia_c=["a\nb"], papaia_d={}
    )
    assert names.read(str(path)) == {"papaia-chat": Behind(("one",))}


@pytest.mark.parametrize("status", [401, 403])
async def test_a_closed_information_route_is_not_asked_again_for_a_day(
    status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    now = [1000.0]
    # What the gateway answers on the information route and on the list.
    answers = {"/v1/model/info": status, "/v1/models": status}
    data = [{"id": "a", "model_name": "a", "model_info": {"supports_vision": True}}]

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(answers[request.url.path], json={"data": data})

    monkeypatch.setattr(llm_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    llm = LLMClient(
        base_url="http://x",
        api_key="k",
        timeout=5,
        allowlist=[],
        default_model="",
        cache_seconds=60,
        transport=httpx.MockTransport(handler),
    )
    # A key that is refused altogether says nothing about the route.
    with pytest.raises(LLMError):
        await llm.models()
    answers["/v1/models"] = 200
    for _ in range(5):
        now[0] += 61
        assert await llm.models() == ["a"]
        assert not await llm.vision("a")
    assert asked.count("/v1/model/info") == 2
    assert asked.count("/v1/models") == 6

    answers["/v1/model/info"] = 200
    now[0] += 24 * 3600
    assert await llm.vision("a")
    now[0] += 61
    assert await llm.vision("a")
    assert asked.count("/v1/model/info") == 4
    await llm.aclose()
