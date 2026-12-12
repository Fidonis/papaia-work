"""Every model request names its data class (`x-papaia-data-class`, papaia ADR 0031)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import (
    DATA_CLASSES,
    FakeLiteLLM,
    assert_envelope,
    kit_catalogue,
    read_events,
    refusal,
)
from mailfakes import MAIL_KEY, FakeMailbox, FakeStore
from test_analyses import upload
from test_mail_api import INBOX, MESSAGE, add_account
from work_bff.config import Settings
from work_bff.engine.classes import checked, highest, route_classes
from work_bff.engine.llm import LLMClient, LLMError

ASSIST = f"/api/v1/mail/accounts/{{aid}}/folders/{INBOX}/messages/{MESSAGE}/assist"


@pytest.fixture
def store() -> FakeStore:
    return FakeStore()


def _signed_in(client: TestClient) -> TestClient:
    client.get("/auth/login")
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    return client


def _mail_client(
    make_client: Callable[..., TestClient], store: FakeStore, **overrides: Any
) -> TestClient:
    client = make_client(mail_credentials_key=MAIL_KEY, **overrides)
    client.app.state.work.mail.mailbox_factory = lambda a, s: FakeMailbox(store)  # type: ignore[attr-defined]
    return _signed_in(client)


def _ask(client: TestClient, cid: str, content: str = "Hallo", **body: Any) -> list[Any]:
    response = client.post(
        f"/api/v1/conversations/{cid}/messages", json={"content": content, "locale": "de", **body}
    )
    assert response.status_code == 200, response.text
    return read_events(response)


def _one_class_each(fake_llm: FakeLiteLLM) -> list[str]:
    """The class of every chat request: each named exactly one class of the scale."""
    named = [headers.get_list("x-papaia-data-class") for headers in fake_llm.headers]
    assert all(len(values) == 1 and values[0] in DATA_CLASSES for values in named), named
    assert len(named) == len(fake_llm.requests)
    return [values[0] for values in named]


def _catalogue(tmp_path: Path, **routes: str) -> Path:
    """The kit's example catalogue with a `models` block naming the class of each route."""
    data = kit_catalogue()
    data["models"] = [
        {"alias": alias, "features": ["chat"], "context": 4096, "max_class": max_class}
        for alias, max_class in routes.items()
    ]
    path = tmp_path / "services.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# --- every path that calls a model ------------------------------------------------------------


def test_every_model_path_names_one_class(
    make_client: Callable[..., TestClient], store: FakeStore, fake_llm: FakeLiteLLM
) -> None:
    client = _mail_client(make_client, store)
    # A conversation and its regenerated answer.
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    _ask(client, cid)
    regenerated = client.post(f"/api/v1/conversations/{cid}/regenerate", json={})
    assert read_events(regenerated)[-1][0] == "turn.finished"
    # The conversation beside an analysis.
    analysis = upload(client).json()
    _ask(client, analysis["conversation_id"], "Welche Region liegt vorn?")
    # The conversation beside a mailbox, and the assistant of a single mail.
    aid = add_account(client)["id"]
    mailbox = client.post(f"/api/v1/mail/accounts/{aid}/conversation").json()["conversation_id"]
    _ask(
        client,
        mailbox,
        "Was ist heute gekommen?",
        mail={"folder_id": INBOX, "folder_name": "Posteingang", "message_id": MESSAGE},
    )
    for task in ("summary", "reply"):
        answer = client.post(ASSIST.format(aid=aid), json={"task": task, "locale": "de"})
        assert answer.status_code == 200, answer.text

    assert len(fake_llm.requests) == 6
    # Without other settings everything people put in counts as the declared ceiling.
    assert _one_class_each(fake_llm) == ["professional_secret"] * 6
    # The class travels in the header only, never in the body.
    assert all("data_class" not in json.dumps(request) for request in fake_llm.requests)


def test_the_settings_give_the_class_of_input_and_mail(
    make_client: Callable[..., TestClient], store: FakeStore, fake_llm: FakeLiteLLM
) -> None:
    client = _mail_client(
        make_client, store, input_data_class="internal", mail_data_class="confidential"
    )
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    events = _ask(client, cid)
    assert (events[0][0], events[0][1]["data_class"]) == ("turn.started", "internal")
    assert events[-1][1]["data_class"] == "internal"
    assert client.get(f"/api/v1/conversations/{cid}").json()["data_class"] == "internal"

    aid = add_account(client)["id"]
    mailbox = client.post(f"/api/v1/mail/accounts/{aid}/conversation").json()["conversation_id"]
    assert client.get(f"/api/v1/conversations/{mailbox}").json()["data_class"] == "confidential"
    _ask(client, mailbox, "Was ist heute gekommen?")
    answer = client.post(ASSIST.format(aid=aid), json={"task": "summary", "locale": "de"})
    assert answer.status_code == 200, answer.text
    assert _one_class_each(fake_llm) == ["internal", "confidential", "confidential"]


def test_a_class_once_held_stays_after_the_settings_change(
    make_client: Callable[..., TestClient], fake_llm: FakeLiteLLM
) -> None:
    client = _signed_in(make_client(input_data_class="personal"))
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    _ask(client, cid)
    # The same database, now with a lower class for what people put in.
    lower = _signed_in(make_client(input_data_class="public"))
    _ask(lower, cid, "Und weiter?")
    other = lower.post("/api/v1/conversations", json={}).json()["id"]
    _ask(lower, other)
    assert _one_class_each(fake_llm) == ["personal", "personal", "public"]
    assert lower.get(f"/api/v1/conversations/{cid}").json()["data_class"] == "personal"


# --- refusals ---------------------------------------------------------------------------------


def test_a_refusal_by_class_fails_the_turn_with_the_class(
    make_client: Callable[..., TestClient], fake_llm: FakeLiteLLM
) -> None:
    client = _signed_in(make_client(input_data_class="confidential"))
    fake_llm.routes = {"chat-large": "internal"}
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    events = _ask(client, cid)
    name, failed = events[-1]
    assert name == "turn.failed"
    assert (failed["code"], failed["class"]) == ("PK-CLASS-001", "class_exceeded")
    assert failed["data_class"] == "confidential"
    assert "detail" not in failed
    stored = client.get(f"/api/v1/conversations/{cid}").json()["messages"][-1]
    assert (stored["status"], stored["error"], stored["error_class"]) == (
        "failed",
        "PK-CLASS-001",
        "class_exceeded",
    )
    # A route for the class answers.
    fake_llm.routes["chat-small"] = "confidential"
    events = _ask(client, cid, "Noch einmal", model="chat-small")
    assert events[-1][0] == "turn.finished"


def test_the_mail_assistant_answers_a_refusal_by_class_with_the_envelope(
    make_client: Callable[..., TestClient], store: FakeStore, fake_llm: FakeLiteLLM
) -> None:
    client = _mail_client(make_client, store)
    fake_llm.routes = {"chat-large": "personal"}
    aid = add_account(client)["id"]
    refused = client.post(ASSIST.format(aid=aid), json={"task": "summary", "locale": "de"})
    assert_envelope(refused, "PK-CLASS-001", 403)
    assert fake_llm.classes == ["professional_secret"]


def test_the_catalogue_refuses_before_anything_is_stored_or_sent(
    make_client: Callable[..., TestClient],
    store: FakeStore,
    fake_llm: FakeLiteLLM,
    tmp_path: Path,
) -> None:
    # The core's aliases: the only model names the module key reaches (`papaia-…`).
    fake_llm.model_info = [
        {"model_name": alias, "model_info": {"mode": "chat"}}
        for alias in ("papaia-chat", "papaia-structured")
    ]
    services = _catalogue(tmp_path, **{"papaia-chat": "internal", "papaia-structured": "special"})
    client = _mail_client(make_client, store, mcp_directory_file=str(services))
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    refused = client.post(
        f"/api/v1/conversations/{cid}/messages", json={"content": "Hallo", "locale": "de"}
    )
    assert_envelope(refused, "PK-CLASS-001", 403)
    assert client.get(f"/api/v1/conversations/{cid}").json()["messages"] == []
    aid = add_account(client)["id"]
    assist = client.post(ASSIST.format(aid=aid), json={"task": "summary", "locale": "de"})
    assert_envelope(assist, "PK-CLASS-001", 403)
    assert fake_llm.requests == []

    # The workplace names the class of each offered route, and the classes of its settings.
    body = client.get("/api/v1/models").json()
    assert body["route_classes"] == {"papaia-chat": "internal", "papaia-structured": "special"}
    assert (body["input_class"], body["mail_class"]) == ("professional_secret",) * 2


def test_a_route_the_catalogue_does_not_name_is_left_to_the_gateway(
    make_client: Callable[..., TestClient], fake_llm: FakeLiteLLM, tmp_path: Path
) -> None:
    services = _catalogue(tmp_path, **{"papaia-other": "public"})
    client = _signed_in(make_client(mcp_directory_file=str(services)))
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    assert _ask(client, cid)[-1][0] == "turn.finished"
    assert client.get("/api/v1/models").json()["route_classes"] == {}
    assert fake_llm.classes == ["professional_secret"]


# --- settings and parts -----------------------------------------------------------------------


@pytest.mark.parametrize("value", ["", "Internal", " internal", "secret", "internal,public"])
def test_a_class_off_the_scale_is_refused_in_the_settings(settings: Settings, value: str) -> None:
    for name in ("input_data_class", "mail_data_class"):
        with pytest.raises(ValueError, match=f"WORK_{name.upper()} must be one of"):
            Settings(**(settings.model_dump() | {name: value}))


def test_the_class_helpers() -> None:
    assert highest(["internal", None, "personal", "public"]) == "personal"
    # Unknown counts as the highest class, never as a low one.
    assert highest(["public", "unknown"]) == "professional_secret"
    with pytest.raises(ValueError):
        checked("Internal")
    assert checked("employee") == "employee"

    class Catalog:
        def __init__(self, models: list[Any]) -> None:
            self.data = {"models": models}

    models = [
        {"alias": "papaia-chat", "max_class": "confidential"},
        {"alias": "papaia-odd", "max_class": "secret"},
        "no entry",
    ]
    assert route_classes(Catalog(models)) == {"papaia-chat": "confidential"}
    assert route_classes(None) == {}


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> LLMClient:
    return LLMClient(
        base_url="http://litellm.test",
        api_key="sk-test",
        timeout=5,
        allowlist=[],
        default_model="chat-large",
        cache_seconds=0,
        transport=httpx.MockTransport(handler),
    )


async def _code_of(response: httpx.Response) -> str:
    client = _client(lambda request: response)
    try:
        async for _ in client.stream_chat(
            model="chat-large", messages=[], user="u", data_class="internal"
        ):
            pass
    except LLMError as exc:
        return exc.code
    finally:
        await client.aclose()
    return "none"


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (refusal("class_exceeded", 403), "class_exceeded"),
        # The body alone, as the pinned LiteLLM keeps the hook's code.
        (
            httpx.Response(
                403,
                json={
                    "error": {
                        "code": "403",
                        "provider_specific_fields": {"error": {"code": "class_exceeded"}},
                    }
                },
            ),
            "class_exceeded",
        ),
        # The hook's own body.
        (
            httpx.Response(503, json={"detail": {"error": {"code": "route_class_unknown"}}}),
            "route_class_unknown",
        ),
        (httpx.Response(400, json={"error": {"code": "invalid_data_class"}}), "invalid_data_class"),
        # Neither the status nor the words of the message say which refusal it was.
        (httpx.Response(403, json={"error": {"message": "class_exceeded"}}), "model_error"),
        (httpx.Response(403, text="class_exceeded"), "model_error"),
        (httpx.Response(500, headers={"x-papaia-error-code": "other"}), "model_error"),
    ],
)
def test_the_gateway_code_comes_from_header_or_body(response: httpx.Response, code: str) -> None:
    assert asyncio.run(_code_of(response)) == code


def test_no_request_leaves_with_a_class_off_the_scale() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, text="data: [DONE]\n\n")

    async def run() -> None:
        client = _client(handler)
        try:
            async for _ in client.stream_chat(
                model="chat-large", messages=[], user="u", data_class="Internal"
            ):
                pass
        finally:
            await client.aclose()

    with pytest.raises(ValueError):
        asyncio.run(run())
    assert sent == []
