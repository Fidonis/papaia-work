from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from papaia_kit.authz import KeyProvider
from papaia_kit.catalog import content_hash
from papaia_kit.errors import class_for_code
from papaia_kit.ui.prefs import JsonTransport

from work_bff.config import Settings
from work_bff.main import create_app

SECRET = "test-secret-key-with-at-least-32-characters"
KIT_CATALOGUE = "_data/contract/examples/platform-services.example.json"
# The manager's surface with the targets the kit's administration map links.
MANAGER_UI: dict[str, Any] = {
    "id": "manager",
    "title": {"de": "Manager", "en": "Manager"},
    "icon": "manager",
    "order": 90,
    "public_url": "https://manager.example.org/",
    "visible_for_roles": ["papaia-admin", "papaia-auditor"],
    "targets": {"audit": {"pattern": "/audit"}, "users": {"pattern": "/users"}},
    "opens_in": "same_tab",
}
# A Vite manifest as the build writes it: the entry with its stylesheet and one shared chunk.
MANIFEST: dict[str, Any] = {
    "src/main.tsx": {
        "file": "assets/main-AbC123.js",
        "name": "main",
        "src": "src/main.tsx",
        "isEntry": True,
        "imports": ["_vendor-XyZ789.js"],
        "css": ["assets/main-Def456.css"],
        "assets": ["assets/font-Gh1.woff2"],
    },
    "_vendor-XyZ789.js": {
        "file": "assets/vendor-XyZ789.js",
        "name": "vendor",
        "css": ["assets/vendor-Jk2.css"],
    },
}


def ui_service(entry_id: str, provider: str, ui: list[dict[str, Any]]) -> dict[str, Any]:
    """A running catalogue entry of kind `ui` with the given surfaces."""
    return {
        "id": entry_id,
        "provider": provider,
        "version": "1.0.0",
        "kind": "ui",
        "state": "running",
        "trust": "platform",
        "title": dict(ui[0]["title"]),
        "identity": ["person"],
        "ui": ui,
    }


def kit_catalogue(
    *services: dict[str, Any], states: dict[str, str] | None = None
) -> dict[str, Any]:
    """The kit's example catalogue with further entries and changed run states; every entry's
    content_hash is computed again."""
    from importlib.resources import files

    data: dict[str, Any] = json.loads(
        (files("papaia_kit") / KIT_CATALOGUE).read_text(encoding="utf-8")
    )
    data["services"].extend(services)
    for entry in data["services"]:
        if states and entry["id"] in states:
            entry["state"] = states[entry["id"]]
        entry["content_hash"] = content_hash(entry)
    return data


def sse_body(*events: dict[str, Any] | str) -> bytes:
    lines = []
    for event in events:
        data = event if isinstance(event, str) else json.dumps(event)
        lines.append(f"data: {data}\n\n")
    return "".join(lines).encode()


def delta(content: str = "", reasoning: str = "") -> dict[str, Any]:
    d: dict[str, Any] = {}
    if content:
        d["content"] = content
    if reasoning:
        d["reasoning_content"] = reasoning
    return {"choices": [{"index": 0, "delta": d}]}


DATA_CLASSES = (
    "public",
    "internal",
    "partner_contact",
    "personal",
    "employee",
    "confidential",
    "special",
    "professional_secret",
)


def refusal(code: str, status: int) -> httpx.Response:
    """A refusal of the model gateway's class guard as the pinned LiteLLM answers it."""
    body = {
        "error": {
            "message": "Die Datenklasse ... The data class ...",
            "type": "None",
            "param": "None",
            "code": str(status),
            "provider_specific_fields": {"error": {"code": code, "message": "..."}},
        }
    }
    return httpx.Response(status, json=body, headers={"x-papaia-error-code": code})


# How the request of the automatic choice of tool servers opens, in German and English.
CHOICE_OPENINGS = ("Wählen Sie aus, welche Werkzeug-Server", "Choose which tool servers")


class FakeLiteLLM:
    """Stands in for LiteLLM's chat completions API behind the core's model gateway.

    Like the gateway's class guard, every chat request must name exactly one class of the
    scale in `x-papaia-data-class` (else 400 `invalid_data_class`), and a request above the
    class of its route (`routes`, alias to class) is refused with 403 `class_exceeded`.
    """

    def __init__(self) -> None:
        self.model_info: list[dict[str, Any]] = [
            {"model_name": "chat-large", "model_info": {"mode": "chat"}},
            {"model_name": "chat-small", "model_info": {"mode": "chat"}},
            {"model_name": "embed", "model_info": {"mode": "embedding"}},
        ]
        # Whether the key may read `/v1/model/info`. A module key of the core may not.
        self.info_allowed = True
        self.answer: list[dict[str, Any] | str] = [
            delta("Hallo"),
            delta(", wie kann ich helfen?"),
            {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 7}},
            "[DONE]",
        ]
        self.status = 200
        self.requests: list[dict[str, Any]] = []
        self.headers: list[httpx.Headers] = []
        # Answers for the next requests, in order; `answer` once the queue is empty.
        self.queue: list[list[dict[str, Any] | str]] = []
        # The class of each model's route, as the gateway's route file has it; unlisted: any.
        self.routes: dict[str, str] = {}
        # The class each chat request named, in order (refused ones included).
        self.classes: list[str] = []
        # The embedding requests: their body and the class they named. `vector` makes the vector
        # of a text; `embed_statuses` are answered first, in order.
        self.embedded: list[tuple[dict[str, Any], str]] = []
        self.vector: Callable[[str], list[float]] = lambda text: [1.0, 0.0]
        self.embed_statuses: list[int] = []
        # The automatic choice of tool servers asks in a request of its own, kept apart from
        # the answers': its requests, the classes they named, the reply and the status.
        self.choices: list[dict[str, Any]] = []
        self.choice_classes: list[str] = []
        self.choice = "[]"
        self.choice_status = 200
        # The tokens the model reports for the choice; None: none.
        self.choice_usage: dict[str, int] | None = None

    def embeddings(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        named = request.headers.get_list("x-papaia-data-class")
        if len(named) != 1 or named[0] not in DATA_CLASSES:
            return refusal("invalid_data_class", 400)
        self.embedded.append((body, named[0]))
        route = self.routes.get(body.get("model", ""))
        if route is not None and DATA_CLASSES.index(named[0]) > DATA_CLASSES.index(route):
            return refusal("class_exceeded", 403)
        if self.embed_statuses:
            status = self.embed_statuses.pop(0)
            return httpx.Response(status, json={"error": {"message": "upstream broke"}})
        data = [{"index": i, "embedding": self.vector(t)} for i, t in enumerate(body["input"])]
        return httpx.Response(200, json={"data": data})

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(
                200, json={"data": [{"id": entry["model_name"]} for entry in self.model_info]}
            )
        if request.url.path == "/v1/model/info":
            if not self.info_allowed:
                return httpx.Response(403, json={"detail": "not allowed to call this route"})
            return httpx.Response(200, json={"data": self.model_info})
        if request.url.path == "/v1/embeddings":
            return self.embeddings(request)
        if request.url.path == "/v1/chat/completions":
            body = json.loads(request.content)
            if str(body["messages"][0]["content"]).startswith(CHOICE_OPENINGS):
                return self._choose(body, request)
            self.requests.append(json.loads(request.content))
            self.headers.append(request.headers)
            named = request.headers.get_list("x-papaia-data-class")
            if len(named) != 1 or named[0] not in DATA_CLASSES:
                return refusal("invalid_data_class", 400)
            self.classes.append(named[0])
            route = self.routes.get(self.requests[-1].get("model", ""))
            if route is not None and DATA_CLASSES.index(named[0]) > DATA_CLASSES.index(route):
                return refusal("class_exceeded", 403)
            if self.status != 200:
                return httpx.Response(self.status, json={"error": {"message": "upstream broke"}})
            answer = self.queue.pop(0) if self.queue else self.answer
            return httpx.Response(
                200,
                content=sse_body(*answer),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(404)

    def _choose(self, body: dict[str, Any], request: httpx.Request) -> httpx.Response:
        self.choices.append(body)
        self.choice_classes.append(request.headers["x-papaia-data-class"])
        if self.choice_status != 200:
            return httpx.Response(self.choice_status, json={"error": {"message": "broke"}})
        usage = [] if self.choice_usage is None else [{"choices": [], "usage": self.choice_usage}]
        return httpx.Response(
            200,
            content=sse_body(delta(self.choice), *usage, "[DONE]"),
            headers={"content-type": "text/event-stream"},
        )


@pytest.fixture
def fake_llm() -> FakeLiteLLM:
    return FakeLiteLLM()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(MANIFEST), encoding="utf-8")
    return Settings(
        secret_key=SECRET,
        web_manifest=str(manifest),
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'work.db'}",
        auth_mode="dev",
        cookie_secure=False,
        litellm_url="http://litellm.test",
        litellm_api_key="sk-test",
        public_url="http://testserver",
        # On by default in the product: the tests of the tool servers and of the model requests
        # look at those alone, and `test_calculation_tools.py` switches the tools on.
        calculation_tools="off",
        # Likewise the search in attached files (`test_file_search.py`).
        file_search="off",
        # The dev person is an administrator only where a test asks for it.
        dev_user_roles="",
    )


@pytest.fixture
def make_client(settings: Settings, fake_llm: FakeLiteLLM) -> Iterator[Callable[..., TestClient]]:
    clients: list[TestClient] = []

    def factory(
        oidc_transport: httpx.AsyncBaseTransport | None = None,
        mail_transport: httpx.AsyncBaseTransport | None = None,
        mcp_transport: httpx.AsyncBaseTransport | None = None,
        mcp_resolver: Callable[[str, int], list[str]] | None = None,
        exchange_transport: httpx.BaseTransport | None = None,
        me_keys: KeyProvider | None = None,
        prefs_transport: JsonTransport | None = None,
        extract_transport: httpx.AsyncBaseTransport | None = None,
        traces_transport: httpx.AsyncBaseTransport | None = None,
        raise_server_exceptions: bool = True,
        **overrides: Any,
    ) -> TestClient:
        app = create_app(
            settings.model_copy(update=overrides),
            llm_transport=httpx.MockTransport(fake_llm.handler),
            oidc_transport=oidc_transport,
            mail_transport=mail_transport,
            mcp_transport=mcp_transport,
            mcp_resolver=mcp_resolver,
            exchange_transport=exchange_transport,
            me_keys=me_keys,
            prefs_transport=prefs_transport,
            extract_transport=extract_transport,
            traces_transport=traces_transport,
        )
        client = TestClient(app, raise_server_exceptions=raise_server_exceptions)
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client()


@pytest.fixture
def signed_in(client: TestClient) -> TestClient:
    response = client.get("/auth/login", follow_redirects=False)
    assert response.status_code == 303
    me = client.get("/api/v1/me").json()
    client.headers["X-CSRF-Token"] = me["csrf_token"]
    return client


def read_events(response: httpx.Response) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in response.text.split("\n\n"):
        # A block that starts with a colon is a comment, the keep-alive of an upload.
        if not block.strip() or block.startswith(":"):
            continue
        name = ""
        data = ""
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data = line[6:]
        events.append((name, json.loads(data)))
    return events


def assert_envelope(response: httpx.Response, code: str, status: int) -> dict[str, Any]:
    """The answer is the kit's error envelope with `code` and `status`, the class of the code and
    the correlation id of the request; no internal code or received text travels with it."""
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    assert (body["code"], body["status"]) == (code, status), body
    assert body["class"] == class_for_code(code).value
    assert body["correlation_id"] == response.headers["X-Papaia-Correlation-Id"]
    assert "detail" not in body
    return body


def assert_redirect_failure(response: httpx.Response, param: str, code: str) -> None:
    """A sign-in at a provider that did not complete returns to the workplace with the envelope
    code in `param` and the request's correlation id in `ref`."""
    assert response.status_code == 303
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query[param] == [code], response.headers["location"]
    assert query["ref"] == [response.headers["X-Papaia-Correlation-Id"]]


def audit_rows(client: TestClient) -> list[dict[str, Any]]:
    """The audit rows in the outbox of the test database, oldest first."""
    import sqlite3

    url = client.app.state.work.settings.database_url  # type: ignore[attr-defined]
    with sqlite3.connect(url.split("///", 1)[1]) as conn:
        bodies = conn.execute("SELECT body FROM audit_outbox ORDER BY source_seq").fetchall()
    return [json.loads(body) for (body,) in bodies]


@pytest.fixture
def postgres_url() -> Iterator[str]:
    """A fresh database on the PostgreSQL of `WORK_TEST_POSTGRES_URL` (the PostgreSQL the CI
    job `test` starts), dropped afterwards. Skipped only when the variable is unset; when it is set
    and the server does not answer, the test fails, so a broken database in CI does not pass."""
    import asyncio
    import os
    import uuid

    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import create_async_engine

    server = os.environ.get("WORK_TEST_POSTGRES_URL", "")
    if not server:
        pytest.skip("WORK_TEST_POSTGRES_URL is not set")
    name = f"work_test_{uuid.uuid4().hex[:12]}"

    async def run(statement: str) -> None:
        engine = create_async_engine(server, isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as conn:
                await conn.execute(text(statement))
        finally:
            await engine.dispose()

    try:
        asyncio.run(run(f'CREATE DATABASE "{name}"'))
    except (OSError, ConnectionError) as exc:
        pytest.fail(f"no PostgreSQL answers at WORK_TEST_POSTGRES_URL: {exc}")
    try:
        yield make_url(server).set(database=name).render_as_string(hide_password=False)
    finally:
        asyncio.run(run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
