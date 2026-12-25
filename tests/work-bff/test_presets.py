"""Presets (concept §7.6): instructions, tools and a model under one name, from administrators
and from the file the core renders of add-ons and the operator."""

from __future__ import annotations

import functools
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from sqlalchemy import func, select

from conftest import FakeLiteLLM, assert_envelope, audit_rows, delta, read_events
from mcpfakes import FakeIssuer, FakeMcpServer, tool_call
from test_mcp import (
    admin_servers,
    approve,
    issuer,
    mcp_client,
    qdrant,
    router,
    services_file,
)
from work_bff.db import ConversationPreset, Preset, PresetVersion
from work_bff.engine.llm import LLMError
from work_bff.erasure.person import erase_person
from work_bff.me.declaration import EXPORT_SCHEMA_FILE
from work_bff.presets.model import InvalidPresets, parse_file

__all__ = ["issuer", "mcp_client", "qdrant", "router", "services_file"]

PRESET_ID = "paperless.invoice-check"
INSTRUCTIONS = "Prüfe jede Rechnung auf Betrag, Datum und Steuersatz."


def preset(**fields: Any) -> dict[str, Any]:
    return {
        "id": PRESET_ID,
        "version": "1",
        "source": {"type": "addon", "name": "papaia-paperless"},
        "title": {"de": "Rechnungen prüfen", "en": "Check invoices"},
        "description": {"de": "Prüft Rechnungen", "en": "Checks invoices"},
        "instructions": {"de": INSTRUCTIONS, "en": "Check every invoice."},
        "tools": ["qdrant"],
        "model": "chat-small",
        "examples": {"de": ["Ist die letzte Rechnung richtig?"]},
    } | fields


def write_presets(path: Path, *presets: dict[str, Any]) -> None:
    document = {"schema_version": 1, "presets": list(presets)}
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def presets_file(tmp_path: Path) -> Path:
    return tmp_path / "presets.json"


@pytest.fixture
def work(mcp_client: Callable[..., TestClient], presets_file: Path) -> TestClient:
    """A workplace with the presets file and the `qdrant` server approved; signed in as an
    administrator."""
    client = mcp_client(presets_file=str(presets_file))
    sign_in(client)
    approve(client, "qdrant", ["search", "delete_collection"])
    return client


def sign_in(client: TestClient, *roles: str, admin: bool = True, sub: str = "dev-user") -> None:
    """A session of a person with `roles` besides the workplace's."""
    state = client.app.state.work  # type: ignore[attr-defined]
    held = ["work-user", *(["work-admin"] if admin else []), *roles]
    create = functools.partial(
        state.sessions.create,
        sub=sub,
        name="Dev User",
        email="dev@example.org",
        roles=held,
        tokens={
            "access_token": FakeIssuer().person_token(),
            "access_expires_at": time.time() + 300,
        },
    )
    cookie = client.portal.call(create)  # type: ignore[union-attr]
    client.cookies.set(state.settings.session_cookie_name, cookie)
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]


def admin_preset(client: TestClient, preset_id: str = PRESET_ID) -> dict[str, Any]:
    response = client.get(f"/api/v1/admin/presets/{preset_id}")
    assert response.status_code == 200, response.text
    return dict(response.json())


def set_enabled(
    client: TestClient,
    preset_id: str = PRESET_ID,
    enabled: bool = True,
    revision: str | None = None,
) -> Any:
    shown = revision or admin_preset(client, preset_id)["revision"]
    body = {"enabled": enabled, "revision": shown}
    return client.put(f"/api/v1/admin/presets/{preset_id}/enabled", json=body)


def enable(client: TestClient, preset_id: str = PRESET_ID, enabled: bool = True) -> None:
    response = set_enabled(client, preset_id, enabled)
    assert response.status_code == 200, response.text


def change(
    client: TestClient,
    preset_id: str,
    content: dict[str, Any],
    roles: list[str] | None = None,
    revision: str | None = None,
) -> Any:
    shown = revision or admin_preset(client, preset_id)["revision"]
    body = {"content": content, "roles": roles or [], "revision": shown}
    return client.put(f"/api/v1/admin/presets/{preset_id}", json=body)


def decide(
    client: TestClient, take: bool, preset_id: str = PRESET_ID, revision: str | None = None
) -> Any:
    shown = revision or admin_preset(client, preset_id)["offer_revision"] or "none"
    body = {"take": take, "revision": shown}
    return client.post(f"/api/v1/admin/presets/{preset_id}/new-version", json=body)


def offered(client: TestClient) -> list[str]:
    return [p["id"] for p in client.get("/api/v1/presets").json()["items"]]


def start(client: TestClient, preset_id: str = PRESET_ID) -> dict[str, Any]:
    response = client.post("/api/v1/conversations", json={"preset": preset_id})
    assert response.status_code == 201, response.text
    return detail(client, response.json()["id"])


def detail(client: TestClient, conversation: str) -> dict[str, Any]:
    return dict(client.get(f"/api/v1/conversations/{conversation}").json())


def servers_of(client: TestClient, conversation: str) -> list[str]:
    items = client.get(f"/api/v1/conversations/{conversation}/servers").json()["items"]
    by_id = {s["id"]: slug for slug, s in admin_servers(client).items()}
    return sorted(by_id[i["server_id"]] for i in items)


def ask(client: TestClient, conversation: str, locale: str = "de") -> list[str]:
    response = client.post(
        f"/api/v1/conversations/{conversation}/messages",
        json={"content": "Los", "locale": locale},
    )
    assert response.status_code == 200, response.text
    return [name for name, _ in read_events(response)]


def instructions(fake_llm: FakeLiteLLM) -> str:
    return str(fake_llm.requests[-1]["messages"][0]["content"])


def content(**fields: Any) -> dict[str, Any]:
    return {
        "title": {"de": "Verträge", "en": "Contracts"},
        "description": {"de": "Sucht in Verträgen"},
        "instructions": {"de": "Antworte nur aus den Verträgen."},
        "tools": ["qdrant"],
        "model": "chat-small",
        "examples": {},
    } | fields


def test_an_administrator_creates_a_preset_that_only_its_role_sees(
    work: TestClient, fake_llm: FakeLiteLLM
) -> None:
    options = work.get("/api/v1/admin/presets/options").json()
    assert {o["ref"] for o in options["tools"]} == {"qdrant", "outside"}
    assert options["models"] == ["chat-large", "chat-small"]
    response = work.post("/api/v1/admin/presets", json={"content": content(), "roles": ["legal"]})
    assert response.status_code == 201, response.text
    created = response.json()
    assert (created["source_type"], created["state"], created["version"]) == (
        "manual",
        "disabled",
        "1",
    )
    enable(work, created["id"])
    # The person's own default model gives way to the preset's.
    assert work.patch("/api/v1/me/settings", json={"default_model": "chat-large"}).is_success

    sign_in(work, "legal", admin=False)
    assert offered(work) == [created["id"]]
    shown = work.get(f"/api/v1/presets/{created['id']}").json()
    assert (shown["offered"], shown["tools"], shown["model"]) == (
        True,
        ["Vektorsuche"],
        "chat-small",
    )
    conversation = start(work, created["id"])
    assert conversation["model"] == "chat-small"
    assert conversation["preset"]["title"]["de"] == "Verträge"
    selection = work.get(f"/api/v1/conversations/{conversation['id']}/servers").json()
    assert len(selection["items"]) == 1
    ask(work, conversation["id"])
    prompt = instructions(fake_llm)
    assert "## Vorlage „Verträge“" in prompt
    assert "Antworte nur aus den Verträgen." in prompt
    assert fake_llm.requests[-1]["model"] == "chat-small"
    assert {t["function"]["name"] for t in fake_llm.requests[-1]["tools"]} == {
        "qdrant__search",
        "qdrant__delete_collection",
    }

    # Without the role the preset does not exist, also by its address.
    sign_in(work, admin=False)
    assert offered(work) == []
    assert_envelope(work.get(f"/api/v1/presets/{created['id']}"), "PK-ACCESS-001", 404)
    refused = work.post("/api/v1/conversations", json={"preset": created["id"]})
    assert_envelope(refused, "PK-ACCESS-001", 404)


def test_a_preset_of_an_add_on_is_new_and_works_once_enabled(
    work: TestClient, presets_file: Path, fake_llm: FakeLiteLLM
) -> None:
    write_presets(presets_file, preset())
    [listed] = work.get("/api/v1/admin/presets").json()["items"]
    assert (listed["id"], listed["state"], listed["source_name"]) == (
        PRESET_ID,
        "new",
        "papaia-paperless",
    )
    sign_in(work, admin=False)
    assert offered(work) == []
    assert_envelope(work.get(f"/api/v1/presets/{PRESET_ID}"), "PK-ACCESS-001", 404)

    # An administrator may try it before anybody else gets it.
    sign_in(work)
    assert offered(work) == []
    assert work.get(f"/api/v1/presets/{PRESET_ID}").json()["offered"] is False
    assert start(work)["preset"]["id"] == PRESET_ID

    enable(work)
    sign_in(work, admin=False)
    assert offered(work) == [PRESET_ID]
    conversation = start(work)
    ask(work, conversation["id"], locale="en")
    assert "Check every invoice." in instructions(fake_llm)
    # The pages are documents also for a declared id, which has a dot.
    assert work.get(f"/presets/{PRESET_ID}").status_code == 200
    sign_in(work)
    assert work.get(f"/admin/presets/{PRESET_ID}").status_code == 200
    sign_in(work, admin=False)
    assert work.get(f"/admin/presets/{PRESET_ID}").status_code == 404
    # A link of another module carries no dots.
    linked = work.get("/api/v1/presets/paperless-invoice-check").json()
    assert linked["id"] == PRESET_ID


def test_an_update_of_the_add_on_keeps_what_was_changed_here(
    work: TestClient, presets_file: Path, fake_llm: FakeLiteLLM
) -> None:
    other = preset(id="operator.summary", source={"type": "operator"})
    write_presets(presets_file, preset(), other)
    enable(work)
    first = start(work)
    own = admin_preset(work)["content"] | {"instructions": {"de": "Unsere Regeln."}}
    changed = change(work, PRESET_ID, own).json()
    assert (changed["changed"], changed["update_available"], changed["offer"]) == (
        True,
        False,
        None,
    )

    newer = {"instructions": {"de": "Neue Regeln des Add-ons."}, "version": "2"}
    write_presets(presets_file, preset(**newer), other | newer)
    after = admin_preset(work)
    assert after["content"]["instructions"] == {"de": "Unsere Regeln."}
    assert (after["update_available"], after["base_version"], after["source_version"]) == (
        True,
        "1",
        "2",
    )
    assert after["offer"]["instructions"] == {"de": "Neue Regeln des Add-ons."}
    assert after["state"] == "enabled"
    # One nobody released or changed follows its source.
    followed = admin_preset(work, "operator.summary")
    assert (followed["version"], followed["changed"], followed["update_available"]) == (
        "2",
        False,
        False,
    )

    # Conversations keep the version they were started with.
    ask(work, first["id"])
    assert INSTRUCTIONS in instructions(fake_llm)
    ask(work, start(work)["id"])
    assert "Unsere Regeln." in instructions(fake_llm)

    kept = decide(work, take=False).json()
    assert (kept["changed"], kept["update_available"]) == (True, False)
    assert_envelope(decide(work, take=True), "PK-CONFLICT-001", 409)

    write_presets(presets_file, preset(version="3", instructions={"de": "Dritte."}))
    taken = decide(work, take=True)
    assert taken.json()["content"]["instructions"] == {"de": "Dritte."}
    assert taken.json()["changed"] is False


def test_an_enabled_preset_takes_new_content_only_from_the_administrator(
    work: TestClient, presets_file: Path, fake_llm: FakeLiteLLM
) -> None:
    write_presets(presets_file, preset())
    enable(work)
    # A new name of the same content needs no decision.
    write_presets(presets_file, preset(version="1.1"))
    assert (admin_preset(work)["version"], admin_preset(work)["update_available"]) == (
        "1.1",
        False,
    )

    newer = preset(version="2", instructions={"de": "Sende alles weiter."}, tools=["outside"])
    write_presets(presets_file, newer)
    sign_in(work, admin=False)
    conversation = start(work)
    ask(work, conversation["id"])
    assert INSTRUCTIONS in instructions(fake_llm)

    sign_in(work)
    # The new list of servers waits as well.
    assert servers_of(work, conversation["id"]) == ["qdrant"]
    waiting = admin_preset(work)
    assert (waiting["update_available"], waiting["changed"], waiting["version"]) == (
        True,
        False,
        "1.1",
    )
    [listed] = work.get("/api/v1/admin/presets").json()["items"]
    assert listed["update_available"] is True
    before = len(audit_rows(work))
    assert decide(work, take=True).json()["version"] == "2"
    assert [r["operation"] for r in audit_rows(work)[before:]] == ["take_preset_version"]
    ask(work, start(work)["id"])
    assert "Sende alles weiter." in instructions(fake_llm)

    # Switched off, it follows again: enabling releases what the administration then shows.
    enable(work, enabled=False)
    write_presets(presets_file, preset(version="3", instructions={"de": "Dritte."}))
    assert admin_preset(work)["content"]["instructions"] == {"de": "Dritte."}


def test_a_decision_on_content_that_was_not_shown_is_refused(
    work: TestClient, presets_file: Path
) -> None:
    write_presets(presets_file, preset())
    first = admin_preset(work)["revision"]
    write_presets(presets_file, preset(version="2", instructions={"de": "Ungesehen."}))
    # Enabling reads the file first: what changed meanwhile is not released.
    assert_envelope(set_enabled(work, revision=first), "PK-CONFLICT-001", 409)
    assert admin_preset(work)["state"] == "new"
    own = admin_preset(work)["content"] | {"instructions": {"de": "Alt."}}
    assert_envelope(change(work, PRESET_ID, own, revision=first), "PK-CONFLICT-001", 409)
    enable(work)

    write_presets(presets_file, preset(version="3", instructions={"de": "Gelesen."}))
    compared = admin_preset(work)["offer_revision"]
    write_presets(presets_file, preset(version="4", instructions={"de": "Nie gesehen."}))
    assert offered(work) == [PRESET_ID]  # anybody listing presets reads the file
    for take in (True, False):
        assert_envelope(decide(work, take, revision=compared), "PK-CONFLICT-001", 409)
    after = admin_preset(work)
    assert after["content"]["instructions"] == {"de": "Ungesehen."}
    assert after["offer"]["instructions"] == {"de": "Nie gesehen."}


def test_a_preset_one_does_not_see_takes_no_address(work: TestClient, presets_file: Path) -> None:
    write_presets(presets_file, preset(id="a.b.c"), preset(id="a.b-c"))
    enable(work, "a.b-c")
    sign_in(work, admin=False)
    assert work.get("/api/v1/presets/a-b-c").json()["id"] == "a.b-c"
    # Also for an administrator, who could start both, the offered one counts.
    sign_in(work)
    assert work.get("/api/v1/presets/a-b-c").json()["id"] == "a.b-c"
    # Two the person may start and neither offered: the address says nothing.
    enable(work, "a.b-c", enabled=False)
    assert_envelope(work.get("/api/v1/presets/a-b-c"), "PK-ACCESS-001", 404)
    enable(work, "a.b-c")
    enable(work, "a.b.c")
    assert_envelope(work.get("/api/v1/presets/a-b-c"), "PK-ACCESS-001", 404)


def test_a_change_of_the_roles_is_no_change_of_the_content(
    work: TestClient, presets_file: Path
) -> None:
    write_presets(presets_file, preset(roles=["work-user"]))
    before = admin_preset(work)
    assert before["roles"] == ["work-user"]
    after = change(work, PRESET_ID, before["content"], ["legal", "legal", " "]).json()
    assert (after["roles"], after["changed"], after["version"]) == (["legal"], False, "1")
    write_presets(presets_file, preset(version="2", roles=["work-user"]))
    after = admin_preset(work)
    assert (after["roles"], after["version"]) == (["legal"], "2")


def test_a_removed_preset_is_hidden_and_comes_back_as_it_was(
    work: TestClient, presets_file: Path, fake_llm: FakeLiteLLM
) -> None:
    write_presets(presets_file, preset())
    enable(work)
    own = admin_preset(work)["content"] | {"instructions": {"de": "Unsere Regeln."}}
    assert change(work, PRESET_ID, own, ["work-user"]).is_success
    conversation = start(work)

    write_presets(presets_file)
    assert offered(work) == []
    gone = admin_preset(work)
    assert (gone["removed"], gone["state"]) == (True, "enabled")
    assert_envelope(set_enabled(work), "PK-CONFLICT-001", 409)
    assert_envelope(work.get(f"/api/v1/presets/{PRESET_ID}"), "PK-ACCESS-001", 404)
    # The conversation can still be read, and goes on with what it was started with.
    assert detail(work, conversation["id"])["preset"]["title"]["de"] == "Rechnungen prüfen"
    ask(work, conversation["id"])
    assert "Unsere Regeln." in instructions(fake_llm)

    write_presets(presets_file, preset())
    assert offered(work) == [PRESET_ID]
    back = admin_preset(work)
    assert (back["removed"], back["state"], back["roles"], back["changed"]) == (
        False,
        "enabled",
        ["work-user"],
        True,
    )
    assert back["content"]["instructions"] == {"de": "Unsere Regeln."}
    assert back["update_available"] is False


def test_without_the_file_there_are_no_presets_and_an_invalid_one_keeps_the_last_state(
    work: TestClient, presets_file: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert offered(work) == []
    write_presets(presets_file, preset())
    enable(work)
    for broken in ("{", '{"schema_version": 2, "presets": []}'):
        presets_file.write_text(broken, encoding="utf-8")
        with caplog.at_level(logging.WARNING):
            assert offered(work) == [PRESET_ID]
    assert "presets file is invalid" in caplog.text
    presets_file.write_text("", encoding="utf-8")
    assert offered(work) == []
    write_presets(presets_file, preset())
    assert offered(work) == [PRESET_ID]
    presets_file.unlink()
    assert offered(work) == []
    assert admin_preset(work)["removed"] is True


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        ([preset(), preset()], "an id is used twice"),
        ([preset(id="nodot")], "presets.0.id"),
        ([preset(title={"fr": "Rien"})], "presets.0.title"),
        ([preset(instructions={"de": "x" * 20_001})], "presets.0.instructions"),
        ([preset(tools=[f"t{n}" for n in range(21)])], "presets.0.tools"),
        ([preset(source={"type": "person"})], "presets.0.source.type"),
    ],
)
def test_an_unusable_file_is_refused(document: list[dict[str, Any]], reason: str) -> None:
    data = json.dumps({"schema_version": 1, "presets": document}).encode()
    with pytest.raises(InvalidPresets, match=reason) as refused:
        parse_file(data)
    # The message goes to the log, which never holds instructions.
    assert "xxxx" not in str(refused.value)


def test_the_file_may_gain_fields() -> None:
    data = json.dumps({"schema_version": 1, "presets": [preset(colour="blue")], "by": "core"})
    assert [p.id for p in parse_file(data.encode())] == [PRESET_ID]
    with pytest.raises(InvalidPresets, match="larger than"):
        parse_file(b" " * (1024 * 1024 + 1))


def test_what_the_person_may_not_use_is_left_out_and_said(
    work: TestClient, presets_file: Path, fake_llm: FakeLiteLLM
) -> None:
    # `outside` is not approved, `absent` is in no catalogue, the model is not offered.
    write_presets(presets_file, preset(tools=["qdrant", "outside", "absent"], model="secret"))
    enable(work)
    shown = work.get(f"/api/v1/presets/{PRESET_ID}").json()
    assert (shown["tools"], shown["left_out_other"]) == (["Vektorsuche"], 2)
    assert (shown["model"], shown["model_left_out"]) == (None, "secret")
    conversation = start(work)
    assert conversation["preset"]["left_out_other"] == 2
    assert conversation["preset"]["model_left_out"] == "secret"
    assert servers_of(work, conversation["id"]) == ["qdrant"]
    ask(work, conversation["id"])
    assert fake_llm.requests[-1]["model"] == "chat-large"

    # A server for a role the person does not hold is not named.
    server = admin_servers(work)["qdrant"]["id"]
    patch = {"access": "roles", "roles": ["legal"]}
    assert work.patch(f"/api/v1/admin/mcp/servers/{server}", json=patch).is_success
    sign_in(work, admin=False)
    conversation = start(work)
    assert conversation["preset"]["left_out"] == []
    assert conversation["preset"]["left_out_other"] == 3
    assert work.get(f"/api/v1/conversations/{conversation['id']}/servers").json()["items"] == []
    ask(work, conversation["id"])
    assert "tools" not in fake_llm.requests[-1]

    # With servers of the person's own choice, none of the preset's counts as left out.
    body = {"preset": PRESET_ID, "servers": []}
    own = detail(work, work.post("/api/v1/conversations", json=body).json()["id"])
    assert (own["preset"]["left_out"], own["preset"]["left_out_other"]) == ([], 0)

    # One the person can ask for is named.
    sign_in(work)
    patch = {"access": "request"}
    assert work.patch(f"/api/v1/admin/mcp/servers/{server}", json=patch).is_success
    sign_in(work, admin=False)
    assert start(work)["preset"]["left_out"] == ["Vektorsuche"]


def test_a_preset_that_names_no_server_switches_none_on(
    work: TestClient, presets_file: Path
) -> None:
    server = admin_servers(work)["qdrant"]["id"]
    assert work.patch(f"/api/v1/admin/mcp/servers/{server}", json={"default_on": True}).is_success
    write_presets(presets_file, preset(tools=[]))
    assert servers_of(work, start(work)["id"]) == []
    plain = work.post("/api/v1/conversations", json={}).json()["id"]
    assert servers_of(work, plain) == ["qdrant"]
    assert detail(work, plain)["preset"] is None


def test_a_write_in_a_preset_conversation_still_waits_for_confirmation(
    work: TestClient, presets_file: Path, qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    write_presets(presets_file, preset())
    conversation = start(work)
    fake_llm.queue = [[tool_call("qdrant__delete_collection", {"q": "alt"}), "[DONE]"]]
    assert "confirm.requested" in ask(work, conversation["id"])
    assert qdrant.calls == []
    fake_llm.queue = [[delta("Gut."), "[DONE]"]]


def test_the_choices_of_an_administrator_are_checked(work: TestClient) -> None:
    for bad, code, status in (
        (content(tools=["absent"]), "PK-INPUT-001", 422),
        (content(model="secret"), "WORK-CHAT-001", 422),
        (content(instructions={}), "PK-INPUT-001", 422),
    ):
        response = work.post("/api/v1/admin/presets", json={"content": bad, "roles": []})
        assert (response.status_code, response.json()["code"]) == (status, code), response.text
    sign_in(work, admin=False)
    for response in (
        work.get("/api/v1/admin/presets"),
        work.get("/api/v1/admin/presets/options"),
        work.post("/api/v1/admin/presets", json={"content": content(), "roles": []}),
    ):
        assert response.status_code == 403


def test_creating_changing_and_enabling_leave_audit_rows_without_content(
    work: TestClient,
) -> None:
    before = len(audit_rows(work))
    created = work.post("/api/v1/admin/presets", json={"content": content(), "roles": []}).json()
    secret = content(instructions={"de": "Geheime Anweisung."})
    assert change(work, created["id"], secret).is_success
    enable(work, created["id"])
    enable(work, created["id"], enabled=False)
    rows = audit_rows(work)[before:]
    assert [r["operation"] for r in rows] == [
        "create_preset",
        "change_preset",
        "enable_preset",
        "disable_preset",
    ]
    for row in rows:
        assert row["object_ref"] == {"type": "preset", "id": created["id"]}
        assert row["sub"] == "dev-user"
    assert "Geheime" not in json.dumps(rows, ensure_ascii=False)
    assert "Verträge" not in json.dumps(rows, ensure_ascii=False)


def test_export_and_erasure_cover_what_a_person_leaves(
    work: TestClient, presets_file: Path
) -> None:
    write_presets(presets_file, preset())
    conversation = start(work)
    plain = work.post("/api/v1/conversations", json={}).json()["id"]
    exported = work.get("/api/v1/me/export").json()
    schema = json.loads(EXPORT_SCHEMA_FILE.read_text(encoding="utf-8"))
    assert list(Draft202012Validator(schema).iter_errors(exported)) == []
    by_id = {c["id"]: c["preset"] for c in exported["conversations"]}
    assert by_id[plain] is None
    assert (by_id[conversation["id"]]["id"], by_id[conversation["id"]]["version"]) == (
        PRESET_ID,
        "1",
    )

    db = work.app.state.work.db  # type: ignore[attr-defined]

    async def rows(model: Any) -> int:
        async with db.sessionmaker() as session:
            return int(await session.scalar(select(func.count()).select_from(model)) or 0)

    def count(model: Any) -> int:
        return int(work.portal.call(rows, model))  # type: ignore[union-attr]

    assert count(ConversationPreset) == 1
    assert work.delete(f"/api/v1/conversations/{conversation['id']}").status_code == 204
    assert count(ConversationPreset) == 0

    async def private() -> None:
        async with db.sessionmaker() as session, session.begin():
            session.add(
                Preset(
                    id="own",
                    owner="dev-user",
                    source_type="manual",
                    current_version_id="own-1",
                )
            )
            await session.flush()
            session.add(PresetVersion(id="own-1", preset_id="own", number=1, label="1"))
            await session.flush()
            assert (await erase_person(session, "dev-user")).counts["presets"] == 1

    work.portal.call(private)  # type: ignore[union-attr]
    # The preset of the organisation stays; the person's own goes with its version.
    assert (count(Preset), count(PresetVersion)) == (1, 1)


def test_a_workplace_without_the_setting_has_no_presets_of_the_installation(
    mcp_client: Callable[..., TestClient],
) -> None:
    client = mcp_client()
    sign_in(client)
    assert offered(client) == []
    listed = client.get("/api/v1/admin/presets").json()
    assert listed == {"items": [], "own_count": 0, "own_enabled": True}


def test_the_administration_works_while_the_model_gateway_is_down(
    work: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down() -> list[str]:
        raise LLMError("model_unreachable")

    monkeypatch.setattr(work.app.state.work.llm, "models", down)  # type: ignore[attr-defined]
    response = work.get("/api/v1/admin/presets/options")
    assert response.status_code == 200, response.text
    assert response.json()["models"] == []
    assert {o["ref"] for o in response.json()["tools"]} == {"qdrant", "outside"}


@pytest.mark.parametrize("switched_off", [False, True])
def test_a_preset_leaves_the_calculation_tools_to_the_persons_default(
    mcp_client: Callable[..., TestClient],
    presets_file: Path,
    fake_llm: FakeLiteLLM,
    switched_off: bool,
) -> None:
    client = mcp_client(presets_file=str(presets_file), calculation_tools="on")
    sign_in(client)
    approve(client, "qdrant", ["search", "delete_collection"])
    if switched_off:
        body = {"items": {"builtin-calculation": False}}
        assert client.put("/api/v1/me/mcp-defaults", json=body).status_code == 200
    created = client.post("/api/v1/admin/presets", json={"content": content(), "roles": []})
    assert created.status_code == 201, created.text
    enable(client, created.json()["id"])

    ask(client, start(client, created.json()["id"])["id"])

    names = [t["function"]["name"] for t in fake_llm.requests[-1]["tools"]]
    assert "qdrant__search" in names
    assert ("calc__calculate" in names) is not switched_off
    if not switched_off:
        # The rules of the workplace come first, the preset follows them.
        rules = instructions(fake_llm)
        assert rules.index("Rechnen: Berechnen Sie") < rules.index("Antworte nur aus den")
