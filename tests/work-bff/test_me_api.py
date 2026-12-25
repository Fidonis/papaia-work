"""The module API for papaia Me (personal-area contract, version 2)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from papaia_kit.correlation import CORRELATION_HEADER

from conftest import FakeLiteLLM, assert_envelope, audit_rows
from mefakes import (
    BASE,
    DATA,
    EXPORT_SCHEMA_FILE,
    PERSON,
    bearer,
    contract_error,
    me_settings,
    new_key,
    realm,
    run,
    shape,
)
from work_bff.config import Settings
from work_bff.db import Conversation, MailAccount, McpServer
from work_bff.engine.llm import LLMClient
from work_bff.state import AppState


@pytest.fixture
def me_client(make_client: Callable[..., TestClient], tmp_path: Path) -> TestClient:
    return make_client(me_keys=realm().keys, **me_settings(tmp_path))


def _state(client: TestClient) -> AppState:
    state: AppState = client.app.state.work  # type: ignore[attr-defined]
    return state


def _read(client: TestClient, **token: Any) -> dict[str, Any]:
    response = client.get(BASE, headers=bearer(realm().token(**token)))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _put(
    client: TestClient,
    group: str,
    body: object,
    *,
    etag: str | None,
    key: str | None = None,
    **token: Any,
) -> Any:
    headers = bearer(realm().token(**token))
    if etag is not None:
        headers["If-Match"] = etag
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.put(f"{BASE}/{group}", json=body, headers=headers)


def _add_account(
    client: TestClient, label: str, address: str, *, created_at: datetime | None = None
) -> str:
    """A mailbox of `PERSON`. The listing orders by `created_at`, then by the random id: a test
    that expects an order gives each mailbox its own time, as two inserts in a row may get the
    same one on a coarse clock."""

    async def add() -> str:
        async with _state(client).db.sessionmaker() as db, db.begin():
            account = MailAccount(
                owner=PERSON, kind="imap", label=label, address=address, secrets="x"
            )
            if created_at is not None:
                account.created_at = created_at
            db.add(account)
            await db.flush()
            return account.id

    account_id: str = run(client, add)
    return account_id


def _conversations(client: TestClient) -> int:
    async def count() -> int:
        async with _state(client).db.sessionmaker() as db:
            return len(list(await db.scalars(Conversation.__table__.select())))

    found: int = run(client, count)
    return found


def _sign_in(client: TestClient) -> TestClient:
    assert client.get("/auth/login", follow_redirects=False).status_code == 303
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    return client


def _table(settings: Settings, sql: str) -> list[tuple[Any, ...]]:
    with sqlite3.connect(settings.database_url.split("///", 1)[1]) as conn:
        return list(conn.execute(sql).fetchall())


# --- who may call --------------------------------------------------------------------------------


def test_without_the_allow_list_the_module_api_is_not_found(client: TestClient) -> None:
    response = client.get(BASE, headers=bearer())
    assert_envelope(response, "PK-ACCESS-001", 404)
    assert_envelope(client.get(f"{DATA}/summary", headers=bearer()), "PK-ACCESS-001", 404)


def test_without_a_token_the_answer_is_unauthorized(me_client: TestClient) -> None:
    body = contract_error(me_client.get(BASE), 401, "unauthorized")
    assert body["module_code"] == "PK-AUTH-001"


def test_the_session_cookie_is_never_accepted(me_client: TestClient) -> None:
    _sign_in(me_client)
    assert me_client.get("/api/v1/me").status_code == 200
    contract_error(me_client.get(BASE), 401, "unauthorized")
    contract_error(
        me_client.put(f"{BASE}/notes", json={}, headers={"If-Match": '"x"'}), 401, "unauthorized"
    )


@pytest.mark.parametrize(
    ("claims", "status", "code"),
    [
        ({"aud": "papaia-work"}, 401, "unauthorized"),
        ({"aud": ["papaia-work-me", "papaia-work"]}, 401, "unauthorized"),
        ({"azp": "papaia-work"}, 401, "unauthorized"),
        ({"issuer": "https://other.example.test/realms/papaia"}, 401, "unauthorized"),
    ],
)
def test_a_token_for_someone_else_is_refused_with_a_denied_row(
    me_client: TestClient, claims: dict[str, Any], status: int, code: str
) -> None:
    response = me_client.get(BASE, headers=bearer(realm().token(**claims)))
    assert contract_error(response, status, code)["module_code"] == "PK-AUTH-001"
    denied = [r for r in audit_rows(me_client) if r["result"] == "denied"]
    if "issuer" not in claims:
        # Rows without a verified identity are not admitted by papaia.audit/1 yet.
        (row,) = denied
        assert (row["catalog_id"], row["operation"], row["error_code"]) == (
            "work.me",
            "read_settings",
            "PK-AUTH-001",
        )
        assert row["correlation_id"] == response.headers[CORRELATION_HEADER]


def test_a_missing_allow_list_refuses_everyone(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    overrides = me_settings(tmp_path) | {"me_allowlist_file": str(tmp_path / "missing.json")}
    client = make_client(me_keys=realm().keys, **overrides)
    contract_error(client.get(BASE, headers=bearer()), 401, "unauthorized")


def test_the_allow_list_is_read_again_when_it_changes(me_client: TestClient) -> None:
    assert me_client.get(BASE, headers=bearer()).status_code == 200
    path = Path(_state(me_client).settings.me_allowlist_file)
    path.write_text(
        json.dumps({"version": 1, "audiences": {"papaia-work-me": {"papaia-me": ["read"]}}}) + "\n",
        encoding="utf-8",
    )
    assert me_client.get(BASE, headers=bearer()).status_code == 200
    # Writing is no longer released for papaia Me.
    view = _read(me_client)["groups"]["notes"]
    response = _put(me_client, "notes", view["values"], etag=view["etag"], key=new_key())
    contract_error(response, 403, "forbidden")


def test_without_the_role_no_group_is_listed_and_nothing_written(me_client: TestClient) -> None:
    assert _read(me_client, roles=())["groups"] == {}
    response = _put(me_client, "notes", {}, etag='"n-1"', key=new_key(), roles=())
    assert contract_error(response, 403, "forbidden")["module_code"] == "PK-ACCESS-001"


# --- reading and replacing settings ------------------------------------------------------------


def test_reading_all_groups(me_client: TestClient) -> None:
    _add_account(me_client, "Arbeit", "anna@example.org")
    response = me_client.get(BASE, headers=bearer())
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    shape(body, "read_response")
    assert (body["contract"], body["module"]) == (2, "papaia-work")
    groups = body["groups"]
    assert list(groups) == ["conversation", "notes", "mail_accounts"]
    assert groups["conversation"]["values"] == {
        "default_model": "org-default",
        "send_on_enter": True,
        "show_reasoning": False,
        "default_tools": [],
    }
    options = groups["conversation"]["runtime"]["options"]["default_model"]
    assert [o["value"] for o in options] == ["org-default", "chat-large", "chat-small"]
    assert options[0]["title"]["de"] == "Vorgabe der Organisation (chat-large)"
    assert groups["notes"]["values"] == {
        "notes_enabled": True,
        "about_me": "",
        "answer_style": "",
    }
    assert groups["mail_accounts"]["count"] == 1


def test_without_the_mail_module_the_mailboxes_are_left_out(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = make_client(
        me_keys=realm().keys, **me_settings(tmp_path) | {"mail_credentials_key": ""}
    )
    assert list(_read(client)["groups"]) == ["conversation", "notes"]
    contract_error(
        _put(client, "mail_accounts", {}, etag='"m-1"', key=new_key()), 404, "unknown_group"
    )


def test_replace_needs_if_match_and_a_key(me_client: TestClient) -> None:
    view = _read(me_client)["groups"]["conversation"]
    values = view["values"]
    contract_error(
        _put(me_client, "conversation", values, etag=None, key=new_key()),
        428,
        "precondition_required",
    )
    contract_error(
        _put(me_client, "conversation", values, etag="*", key=new_key()),
        428,
        "precondition_required",
    )
    contract_error(
        _put(me_client, "conversation", values, etag=view["etag"]), 400, "malformed_request"
    )
    stale = contract_error(
        _put(me_client, "conversation", values, etag='"c-old"', key=new_key()), 412, "stale"
    )
    assert stale["etag"] == view["etag"]
    contract_error(
        _put(me_client, "nothing", values, etag=view["etag"], key=new_key()), 404, "unknown_group"
    )
    contract_error(
        _put(me_client, "mail_accounts", values, etag=view["etag"], key=new_key()),
        405,
        "not_allowed_now",
    )


def test_replace_a_group_and_repeat_it(me_client: TestClient) -> None:
    _sign_in(me_client)
    view = _read(me_client)["groups"]["conversation"]
    changed = view["values"] | {"default_model": "chat-small", "send_on_enter": False}
    key = new_key()

    first = _put(me_client, "conversation", changed, etag=view["etag"], key=key)

    assert first.status_code == 200, first.text
    assert first.headers["cache-control"] == "no-store"
    body = first.json()
    shape(body, "settings_write_result")
    assert first.headers["etag"] == body["etag"] != view["etag"]
    assert body["values"] == changed
    assert body["operation_id"].startswith("op-")
    # The workplace's own settings page reads the same rows.
    settings = me_client.get("/api/v1/me/settings").json()
    assert (settings["default_model"], settings["send_on_enter"]) == ("chat-small", False)
    assert _read(me_client)["groups"]["conversation"]["etag"] == body["etag"]

    again = _put(me_client, "conversation", changed, etag=view["etag"], key=key)
    assert again.status_code == 200
    assert (again.json()["operation_id"], again.json()["etag"]) == (
        body["operation_id"],
        body["etag"],
    )
    other = _put(me_client, "conversation", view["values"], etag=view["etag"], key=key)
    contract_error(other, 409, "conflict")
    # One row for the one write.
    rows = [r for r in audit_rows(me_client) if r["operation"] == "replace_settings"]
    assert len(rows) == 1


def test_the_organisation_default_is_no_model_of_its_own(me_client: TestClient) -> None:
    _sign_in(me_client)
    me_client.patch("/api/v1/me/settings", json={"default_model": "chat-large"})
    view = _read(me_client)["groups"]["conversation"]
    assert view["values"]["default_model"] == "chat-large"
    response = _put(
        me_client,
        "conversation",
        view["values"] | {"default_model": "org-default"},
        etag=view["etag"],
        key=new_key(),
    )
    assert response.status_code == 200
    assert me_client.get("/api/v1/me/settings").json()["default_model"] is None


def test_values_that_do_not_pass_are_field_errors(me_client: TestClient) -> None:
    view = _read(me_client)["groups"]["conversation"]
    body = {
        "default_model": "no-such-model",
        "send_on_enter": "yes",
        "default_tools": ["x", {"id": 3}],
        "papaia_kit_unknown_field": True,
        "a/b": 1,
    }
    answer = contract_error(
        _put(me_client, "conversation", body, etag=view["etag"], key=new_key()), 422, "invalid"
    )
    assert {(e["pointer"], e["code"]) for e in answer["errors"]} == {
        ("/default_model", "not_an_option"),
        ("/send_on_enter", "wrong_type"),
        ("/default_tools/0", "not_an_option"),
        ("/default_tools/1", "wrong_type"),
        ("/papaia_kit_unknown_field", "unknown_key"),
        ("/a~1b", "unknown_key"),
        ("/show_reasoning", "required"),
    }
    notes = _read(me_client)["groups"]["notes"]
    too_long = notes["values"] | {"about_me": "x" * 2001}
    answer = contract_error(
        _put(me_client, "notes", too_long, etag=notes["etag"], key=new_key()), 422, "invalid"
    )
    assert answer["errors"] == [{"pointer": "/about_me", "code": "too_long"}]
    contract_error(
        _put(me_client, "notes", ["not", "an", "object"], etag=notes["etag"], key=new_key()),
        400,
        "malformed_request",
    )


@contextlib.contextmanager
def _hanging_gateway(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, at: str
) -> Iterator[None]:
    """A model gateway whose name is not resolved, or that takes the request and never answers:
    a real client and real sockets. Its own limit of 8 seconds only ends a failing test."""
    state = _state(client)
    reachable = state.llm
    over = threading.Event()
    lookup = socket.getaddrinfo

    def slow_lookup(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host in ("litellm.test", b"litellm.test"):
            over.wait(10)
            raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")
        return lookup(host, *args, **kwargs)

    with socket.create_server(("127.0.0.1", 0)) as silent:
        host = "litellm.test" if at == "name lookup" else "127.0.0.1"
        hanging = LLMClient(
            base_url=f"http://{host}:{silent.getsockname()[1]}",
            api_key="",
            timeout=8.0,
            allowlist=[],
            default_model="",
            cache_seconds=60,
        )
        monkeypatch.setattr(socket, "getaddrinfo", slow_lookup)
        state.llm = hanging
        try:
            yield
        finally:
            over.set()
            state.llm = reachable
            run(client, hanging.aclose)
            monkeypatch.setattr(socket, "getaddrinfo", lookup)


@pytest.mark.parametrize("at", ["name lookup", "answer"])
def test_a_hanging_model_gateway_leaves_the_settings_readable(
    me_client: TestClient, monkeypatch: pytest.MonkeyPatch, at: str
) -> None:
    _sign_in(me_client)
    me_client.patch("/api/v1/me/settings", json={"default_model": "chat-small"})
    before = _read(me_client)["groups"]
    offered = [o["value"] for o in before["conversation"]["runtime"]["options"]["default_model"]]
    assert offered == ["org-default", "chat-large", "chat-small"]

    with _hanging_gateway(me_client, monkeypatch, at):
        started = time.monotonic()
        groups = _read(me_client)["groups"]
        # papaia Me waits two seconds for the whole answer (ME_MODULE_TIMEOUT).
        assert time.monotonic() - started < 2.0
        assert groups.keys() == before.keys()
        view = groups["conversation"]
        # The same values and ETag; of the models, the default and the person's own.
        assert (view["values"], view["etag"]) == (
            before["conversation"]["values"],
            before["conversation"]["etag"],
        )
        options = view["runtime"]["options"]["default_model"]
        assert [o["value"] for o in options] == ["org-default", "chat-small"]

        # A model nobody can check now is not stored; the rest of the group is.
        started = time.monotonic()
        refused = _put(
            me_client,
            "conversation",
            view["values"] | {"default_model": "chat-large"},
            etag=view["etag"],
            key=new_key(),
        )
        assert time.monotonic() - started < 2.0
        answer = contract_error(refused, 422, "invalid")
        assert answer["errors"] == [{"pointer": "/default_model", "code": "not_an_option"}]
        kept = view["values"] | {"send_on_enter": not view["values"]["send_on_enter"]}
        stored = _put(me_client, "conversation", kept, etag=view["etag"], key=new_key())
        assert stored.status_code == 200, stored.text

    after = _read(me_client)["groups"]["conversation"]
    assert after["values"] == kept
    assert [o["value"] for o in after["runtime"]["options"]["default_model"]] == offered


def test_the_models_are_back_once_the_gateway_answers_again(
    me_client: TestClient, fake_llm: FakeLiteLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit ends the request, so the next caller asks the same client anew."""
    hangs = [True]

    async def answer(request: httpx.Request) -> httpx.Response:
        if hangs:
            await asyncio.sleep(8)
        return fake_llm.handler(request)

    state = _state(me_client)
    monkeypatch.setattr(
        state,
        "llm",
        LLMClient(
            base_url="http://litellm.test",
            api_key="",
            timeout=8.0,
            allowlist=[],
            default_model="",
            cache_seconds=60,
            transport=httpx.MockTransport(answer),
        ),
    )
    for _ in range(2):
        options = _read(me_client)["groups"]["conversation"]["runtime"]["options"]
        assert [o["value"] for o in options["default_model"]] == ["org-default"]
    hangs.clear()
    options = _read(me_client)["groups"]["conversation"]["runtime"]["options"]
    assert [o["value"] for o in options["default_model"]] == [
        "org-default",
        "chat-large",
        "chat-small",
    ]


def test_tools_of_new_conversations(me_client: TestClient) -> None:
    async def add() -> None:
        async with _state(me_client).db.sessionmaker() as db, db.begin():
            for number, slug, title, on in (
                (1, "notes", "Notizen", True),
                (2, "files", "Ablage <b>", False),
            ):
                db.add(
                    McpServer(
                        id=f"00000000-0000-4000-8000-00000000000{number}",
                        slug=slug,
                        origin="manual",
                        title=title,
                        url=f"http://{slug}.internal/mcp",
                        state="approved",
                        default_on=on,
                        access="all",
                    )
                )

    run(me_client, add)
    _sign_in(me_client)
    view = _read(me_client)["groups"]["conversation"]
    options = view["runtime"]["options"]["default_tools"]
    by_title = {o["title"]["de"]: o["value"] for o in options}
    assert set(by_title) == {"Notizen", "Ablage b"}
    assert view["values"]["default_tools"] == [by_title["Notizen"]]

    wanted = [by_title["Ablage b"]]
    response = _put(
        me_client,
        "conversation",
        view["values"] | {"default_tools": wanted},
        etag=view["etag"],
        key=new_key(),
    )
    assert response.status_code == 200, response.text
    assert response.json()["values"]["default_tools"] == wanted
    # The person's own choices, as the workplace's tool settings keep them.
    defaults = me_client.put("/api/v1/me/mcp-defaults", json={"items": {}}).json()["items"]
    assert defaults == {by_title["Notizen"]: False, by_title["Ablage b"]: True}
    duplicate = view["values"] | {"default_tools": wanted * 2}
    view = _read(me_client)["groups"]["conversation"]
    answer = contract_error(
        _put(me_client, "conversation", duplicate, etag=view["etag"], key=new_key()),
        422,
        "invalid",
    )
    assert answer["errors"] == [{"pointer": "/default_tools/1", "code": "duplicate"}]
    # A choice that says what the administrator's default says stays through a save here: a
    # server set to off is never chosen automatically. So does the choice to switch it on.
    own = {by_title["Notizen"]: True, by_title["Ablage b"]: False}
    me_client.put("/api/v1/me/mcp-defaults", json={"items": own})
    me_client.patch("/api/v1/me/settings", json={"auto_tools": False})
    view = _read(me_client)["groups"]["conversation"]
    changed = view["values"] | {"send_on_enter": False}
    response = _put(me_client, "conversation", changed, etag=view["etag"], key=new_key())
    assert response.status_code == 200, response.text
    assert me_client.put("/api/v1/me/mcp-defaults", json={"items": {}}).json()["items"] == own
    assert me_client.get("/api/v1/me/settings").json()["auto_tools"] is False


# --- undo ----------------------------------------------------------------------------------------


def _undo(client: TestClient, token: str, key: str | None = None) -> Any:
    return client.post(
        f"{BASE}/undo",
        json={"undo_token": token},
        headers=bearer(**{"Idempotency-Key": key or new_key()}),
    )


def test_undo_restores_the_previous_values_once(me_client: TestClient) -> None:
    view = _read(me_client)["groups"]["notes"]
    changed = view["values"] | {"notes_enabled": False, "answer_style": "Kurz."}
    written = _put(me_client, "notes", changed, etag=view["etag"], key=new_key()).json()

    response = _undo(me_client, written["undo_token"])

    assert response.status_code == 200, response.text
    shape(response.json(), "undo_result")
    assert response.headers["cache-control"] == "no-store"
    assert _read(me_client)["groups"]["notes"] == view
    contract_error(_undo(me_client, written["undo_token"]), 409, "undo_expired")
    operations = [r["operation"] for r in audit_rows(me_client)]
    assert operations == ["replace_settings", "undo_settings"]


def test_undo_after_another_change_or_after_15_seconds_changes_nothing(
    me_client: TestClient,
) -> None:
    view = _read(me_client)["groups"]["notes"]
    first = _put(
        me_client, "notes", view["values"] | {"about_me": "A"}, etag=view["etag"], key=new_key()
    ).json()
    second = _put(
        me_client, "notes", first["values"] | {"about_me": "B"}, etag=first["etag"], key=new_key()
    ).json()
    stale = contract_error(_undo(me_client, first["undo_token"]), 412, "stale")
    assert stale["etag"] == second["etag"]

    registry = _state(me_client).me.undo  # type: ignore[union-attr]
    registry._clock = lambda: time.monotonic() + 16
    contract_error(_undo(me_client, second["undo_token"]), 409, "undo_expired")
    assert _read(me_client)["groups"]["notes"]["values"]["about_me"] == "B"
    contract_error(
        me_client.post(
            f"{BASE}/undo",
            json={"undo_token": "short"},
            headers=bearer(**{"Idempotency-Key": new_key()}),
        ),
        400,
        "malformed_request",
    )


# --- the mailboxes -------------------------------------------------------------------------------


def test_listing_and_deleting_a_mailbox(me_client: TestClient, settings: Settings) -> None:
    added = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    work = _add_account(me_client, "Arbeit", "anna@example.org", created_at=added)
    _add_account(me_client, "", "privat@example.net", created_at=added + timedelta(seconds=1))
    page = me_client.get(f"{BASE}/mail_accounts/items?limit=1", headers=bearer())
    assert page.status_code == 200, page.text
    shape(page.json(), "items_page")
    (first,) = page.json()["items"]
    assert first["fields"] == {"name": "Arbeit", "address": "anna@example.org"}
    assert first["operations"] == ["delete"]
    assert page.json()["next_page_token"] == "1"
    rest = me_client.get(f"{BASE}/mail_accounts/items?limit=1&page_token=1", headers=bearer())
    assert rest.json()["items"][0]["fields"]["name"] == "privat@example.net"
    assert rest.json()["next_page_token"] is None
    found = me_client.get(f"{BASE}/mail_accounts/items?q=PRIVAT", headers=bearer()).json()
    assert [i["fields"]["address"] for i in found["items"]] == ["privat@example.net"]
    contract_error(
        me_client.get(f"{BASE}/mail_accounts/items?limit=500", headers=bearer()),
        400,
        "malformed_request",
    )

    path = f"{BASE}/mail_accounts/items/{work}/delete"
    key = new_key()
    contract_error(
        me_client.post(path, headers=bearer(**{"Idempotency-Key": key})),
        428,
        "precondition_required",
    )
    stale = contract_error(
        me_client.post(path, headers=bearer(**{"If-Match": '"i-old"', "Idempotency-Key": key})),
        412,
        "stale",
    )
    assert stale["etag"] == first["etag"]
    deleted = me_client.post(
        path, headers=bearer(**{"If-Match": first["etag"], "Idempotency-Key": key})
    )
    assert deleted.status_code == 200, deleted.text
    shape(deleted.json(), "delete_result")
    assert deleted.json()["deleted"] == 1
    again = me_client.post(
        path, headers=bearer(**{"If-Match": first["etag"], "Idempotency-Key": key})
    )
    assert again.json() == deleted.json()
    assert _read(me_client)["groups"]["mail_accounts"]["count"] == 1
    receipts = _table(settings, "SELECT receipt_id, kind, deleted FROM me_receipts")
    assert receipts == [(deleted.json()["receipt_id"], "delete", 1)]
    (row,) = [r for r in audit_rows(me_client) if r["operation"] == "delete_mail_account"]
    assert row["object_ref"] == {"type": "mail_account", "id": work}
    assert row["effect"] == "delete"
    contract_error(
        me_client.post(
            path, headers=bearer(**{"If-Match": first["etag"], "Idempotency-Key": new_key()})
        ),
        404,
        "unknown_item",
    )
    contract_error(
        me_client.post(
            f"{BASE}/mail_accounts/items", json={}, headers=bearer(**{"Idempotency-Key": new_key()})
        ),
        404,
        "unknown_operation",
    )
    contract_error(
        me_client.post(f"{BASE}/mail_accounts/items/{work}/update", headers=bearer()),
        404,
        "unknown_operation",
    )


# --- data ----------------------------------------------------------------------------------------


def test_summary_export_and_erasure_with_a_receipt(
    me_client: TestClient, settings: Settings
) -> None:
    _sign_in(me_client)
    me_client.post("/api/v1/conversations", json={})
    me_client.post("/api/v1/conversations", json={})
    _add_account(me_client, "Arbeit", "anna@example.org")

    summary = me_client.get(f"{DATA}/summary", headers=bearer())
    assert summary.status_code == 200
    shape(summary.json(), "summary_response")
    counts = {c["id"]: c["count"] for c in summary.json()["categories"]}
    assert counts == {"conversations": 2, "analyses": 0, "mail_accounts": 1}

    old = realm().token(auth_age=600)
    stale = contract_error(
        me_client.get(f"{DATA}/export", headers=bearer(old)), 403, "step_up_required"
    )
    assert stale["max_age"] == 300
    export = me_client.get(f"{DATA}/export", headers=bearer())
    assert export.status_code == 200
    assert export.headers["cache-control"] == "no-store"
    document = export.json()
    schema = json.loads(EXPORT_SCHEMA_FILE.read_text(encoding="utf-8"))
    assert list(Draft202012Validator(schema).iter_errors(document)) == []
    assert document["person"] == {"sub": PERSON, "name": None, "email": None}
    assert len(document["conversations"]) == 2

    path = f"{DATA}/conversations/erase"
    contract_error(
        me_client.post(path, json={}, headers=bearer(old, **{"Idempotency-Key": new_key()})),
        403,
        "step_up_required",
    )
    contract_error(me_client.post(path, json={}, headers=bearer()), 400, "malformed_request")
    key = new_key()
    erased = me_client.post(path, json={}, headers=bearer(**{"Idempotency-Key": key}))
    assert erased.status_code == 200, erased.text
    shape(erased.json(), "erasure_receipt")
    assert (erased.json()["mode"], erased.json()["state"], erased.json()["deleted"]) == (
        "self",
        "done",
        2,
    )
    again = me_client.post(path, json={}, headers=bearer(**{"Idempotency-Key": key}))
    assert again.json() == erased.json()
    assert _conversations(me_client) == 0
    receipts = _table(settings, "SELECT receipt_id, kind, target, deleted FROM me_receipts")
    assert receipts == [(erased.json()["receipt_id"], "erase", "conversations", 2)]
    # Without WORK_ERASURE_KEY_FILE the erasure journal is off, as in 0.1.0: no journal, no
    # start gate, the receipt in work-db.
    assert _state(me_client).erasure is None
    assert _table(settings, "SELECT * FROM erasure_state") == []
    assert me_client.get("/healthz").json() == {"status": "ok"}
    (row,) = [r for r in audit_rows(me_client) if r["operation"] == "erase_conversations"]
    assert row["object_ref"] == {"type": "data_category", "id": "conversations"}
    assert row["detail"] == {"count": 2}

    mail = me_client.post(
        f"{DATA}/mail-accounts/erase", json={}, headers=bearer(**{"Idempotency-Key": new_key()})
    )
    assert mail.json()["deleted"] == 1
    assert _read(me_client)["groups"]["mail_accounts"]["count"] == 0
    contract_error(
        me_client.post(f"{DATA}/nothing/erase", json={}, headers=bearer()), 404, "unknown_operation"
    )


def test_the_workplaces_own_export_has_the_same_schema(signed_in: TestClient) -> None:
    signed_in.post("/api/v1/conversations", json={})
    document = signed_in.get("/api/v1/me/export").json()
    schema = json.loads(EXPORT_SCHEMA_FILE.read_text(encoding="utf-8"))
    assert list(Draft202012Validator(schema).iter_errors(document)) == []
    assert document["person"]["sub"] == PERSON


# --- audit and halt ------------------------------------------------------------------------------


def test_one_audit_row_per_write_names_group_and_keys_never_values(
    me_client: TestClient, settings: Settings
) -> None:
    view = _read(me_client)["groups"]["notes"]
    secret = "Ich arbeite im Projekt Kranich"
    response = _put(
        me_client,
        "notes",
        view["values"] | {"about_me": secret},
        etag=view["etag"],
        key=new_key(),
        sub=PERSON,
    )
    assert response.status_code == 200

    (row,) = audit_rows(me_client)
    assert (row["catalog_id"], row["operation"], row["effect"], row["result"]) == (
        "work.me",
        "replace_settings",
        "write",
        "allowed",
    )
    assert row["object_ref"] == {"type": "settings_group", "id": "notes"}
    assert row["detail"] == {"count": 1, "objects": ["notes.about_me"]}
    assert (row["role"], row["sub"], row["azp"], row["aud"]) == (
        "server",
        PERSON,
        "papaia-me",
        "papaia-work-me",
    )
    assert isinstance(row["token_iat"], int)
    assert f"op-{row['source_seq']}" == response.json()["operation_id"]
    stored = _table(settings, "SELECT response FROM me_requests")
    assert "Kranich" not in json.dumps(audit_rows(me_client))
    assert all("Kranich" not in str(r) for r in stored)


def test_a_repeat_brings_the_content_back_from_the_current_state(me_client: TestClient) -> None:
    view = _read(me_client)["groups"]["notes"]
    changed = view["values"] | {"about_me": "Einkauf"}
    key = new_key()
    first = _put(me_client, "notes", changed, etag=view["etag"], key=key).json()
    again = _put(me_client, "notes", changed, etag=view["etag"], key=key).json()
    assert again["values"] == first["values"]
    assert "undo_token" not in again


def test_the_halt_refuses_writes_and_keeps_reads(
    make_client: Callable[..., TestClient],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / "state"
    folder.mkdir()
    document = {"active": True, "by": "host:ops", "reason": "test", "since": 1790000000}
    (folder / "halt.json").write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setenv("PAPAIA_HALT_DIR", str(folder))
    client = make_client(me_keys=realm().keys, **me_settings(tmp_path))
    view = _read(client)["groups"]["notes"]

    response = _put(client, "notes", view["values"], etag=view["etag"], key=new_key())

    assert contract_error(response, 503, "maintenance")["module_code"] == "PK-HALT-001"
    (row,) = audit_rows(client)
    assert (row["result"], row["error_code"], row["operation"]) == (
        "denied",
        "PK-HALT-001",
        "replace_settings",
    )
    erase = client.post(
        f"{DATA}/analyses/erase", json={}, headers=bearer(**{"Idempotency-Key": new_key()})
    )
    contract_error(erase, 503, "maintenance")
    assert client.get(f"{DATA}/summary", headers=bearer()).status_code == 200
