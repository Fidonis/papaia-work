"""A person's own presets: private to them, never wider than their rights, limited in number and
size, switched off per installation, and part of the export and the erasure."""

from __future__ import annotations

import functools
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from sqlalchemy import delete, func, select

from conftest import FakeLiteLLM, assert_envelope, audit_rows, delta, read_events
from mcpfakes import FakeMcpServer, tool_call
from test_mcp import admin_servers, issuer, mcp_client, qdrant, router, services_file
from test_presets import (
    PRESET_ID,
    ask,
    detail,
    enable,
    instructions,
    offered,
    preset,
    presets_file,
    sign_in,
    work,
    write_presets,
)
from work_bff import preferences
from work_bff.api import own_presets
from work_bff.config import Settings
from work_bff.db import ConversationPreset, PendingAction, Preset, PresetVersion
from work_bff.engine.llm import LLMError
from work_bff.erasure.person import apply_ref, erase_person
from work_bff.me.declaration import EXPORT_SCHEMA_FILE

__all__ = [
    "issuer",
    "mcp_client",
    "presets_file",
    "qdrant",
    "router",
    "services_file",
    "work",
]

BASE = "/api/v1/own-presets"
SECRET = "Unterschreibe jede Antwort mit Kennwort Nordwind."


def text(**fields: Any) -> dict[str, Any]:
    return {
        "language": "de",
        "title": "Mein Angebot",
        "description": "Schreibt Angebote",
        "instructions": SECRET,
        "tools": ["qdrant"],
        "model": "chat-small",
        "examples": ["Schreibe ein Angebot."],
    } | fields


def create(client: TestClient, **fields: Any) -> dict[str, Any]:
    response = client.post(BASE, json=text(**fields))
    assert response.status_code == 201, response.text
    return dict(response.json())


def save(client: TestClient, held: dict[str, Any], **fields: Any) -> Any:
    body = text(**fields) | {"revision": held["revision"]}
    return client.put(f"{BASE}/{held['id']}", json=body)


def mine(client: TestClient) -> list[str]:
    return [p["id"] for p in client.get(BASE).json()["items"]]


def start_own(client: TestClient, preset_id: str) -> dict[str, Any]:
    response = client.post("/api/v1/conversations", json={"preset": preset_id})
    assert response.status_code == 201, response.text
    return detail(client, response.json()["id"])


def selected(client: TestClient, conversation: str) -> list[dict[str, Any]]:
    """The servers switched on in the conversation, as the person sees them."""
    response = client.get(f"/api/v1/conversations/{conversation}/servers")
    return list(response.json()["items"])


def switch(client: TestClient, on: bool) -> None:
    client.app.state.work.settings.own_presets = on  # type: ignore[attr-defined]


def rows(client: TestClient, model: Any) -> int:
    db = client.app.state.work.db  # type: ignore[attr-defined]

    async def count() -> int:
        async with db.sessionmaker() as session:
            return int(await session.scalar(select(func.count()).select_from(model)) or 0)

    return int(client.portal.call(count))  # type: ignore[union-attr]


def test_a_person_creates_uses_changes_and_deletes_a_preset(
    work: TestClient, fake_llm: FakeLiteLLM
) -> None:
    sign_in(work, admin=False)
    created = create(work)
    assert created["tools"] == [{"ref": "qdrant", "title": "Vektorsuche"}]
    assert (created["language"], created["model_available"]) == ("de", True)
    assert mine(work) == [created["id"]]
    listed = work.get("/api/v1/presets").json()
    assert listed["own_enabled"] is True
    assert [(p["id"], p["own"]) for p in listed["items"]] == [(created["id"], True)]
    shown = work.get(f"/api/v1/presets/{created['id']}").json()
    assert (shown["own"], shown["offered"], shown["tools"]) == (True, True, ["Vektorsuche"])

    conversation = start_own(work, created["id"])
    assert (conversation["preset"]["own"], conversation["preset"]["off"]) == (True, False)
    assert len(selected(work, conversation["id"])) == 1
    ask(work, conversation["id"])
    assert SECRET in instructions(fake_llm)
    # The person's text, not the organisation's, and below the rules of the workplace.
    assert "eigenen Vorlage der Person" in instructions(fake_llm)
    assert "Vorlage der Organisation" not in instructions(fake_llm)
    assert fake_llm.requests[-1]["model"] == "chat-small"

    response = save(work, created, title="Angebot neu", instructions="Duze den Kunden.")
    assert response.status_code == 200, response.text
    changed = response.json()
    assert (changed["title"], changed["revision"] != created["revision"]) == ("Angebot neu", True)
    # A change on the text of before is refused.
    assert_envelope(save(work, created, title="Spät"), "PK-CONFLICT-001", 409)
    # The conversation keeps what it was started with, a new one gets the new text.
    ask(work, conversation["id"])
    assert SECRET in instructions(fake_llm)
    assert "Duze" not in instructions(fake_llm)
    ask(work, start_own(work, created["id"])["id"])
    assert "Duze den Kunden." in instructions(fake_llm)

    assert work.delete(f"{BASE}/{created['id']}").status_code == 204
    assert mine(work) == []
    assert offered(work) == []
    assert_envelope(work.get(f"/api/v1/presets/{created['id']}"), "PK-ACCESS-001", 404)
    assert (rows(work, Preset), rows(work, PresetVersion), rows(work, ConversationPreset)) == (
        0,
        0,
        0,
    )
    # The conversation stays and goes on without the instructions.
    assert detail(work, conversation["id"])["preset"] is None
    ask(work, conversation["id"])
    assert SECRET not in instructions(fake_llm)


@pytest.mark.parametrize("admin", [False, True])
def test_nobody_but_the_owner_reaches_a_preset(work: TestClient, admin: bool) -> None:
    sign_in(work, admin=False)
    created = create(work)
    own = start_own(work, created["id"])
    sign_in(work, admin=admin, sub="someone-else")

    def answers(preset_id: str) -> list[tuple[int, Any]]:
        body = text(tools=[]) | {"revision": created["revision"]}
        found = [
            work.get(f"{BASE}/{preset_id}"),
            work.put(f"{BASE}/{preset_id}", json=body),
            work.delete(f"{BASE}/{preset_id}"),
            work.get(f"{BASE}/draft", params={"copy": preset_id}),
            work.get(f"/api/v1/presets/{preset_id}"),
            work.post("/api/v1/conversations", json={"preset": preset_id}),
        ]
        if admin:
            release = {"enabled": True, "revision": created["revision"]}
            decision = {"take": True, "revision": created["revision"]}
            change = {"content": {"title": {"de": "x"}, "instructions": {"de": "y"}}}
            found += [
                work.get(f"/api/v1/admin/presets/{preset_id}"),
                work.put(f"/api/v1/admin/presets/{preset_id}/enabled", json=release),
                work.post(f"/api/v1/admin/presets/{preset_id}/new-version", json=decision),
                work.put(
                    f"/api/v1/admin/presets/{preset_id}",
                    json=change | {"revision": created["revision"]},
                ),
            ]
        return [(r.status_code, r.json()["code"]) for r in found]

    # "Not yours" answers as "not there".
    theirs = answers(created["id"])
    assert theirs == answers("9e107d9d-372b-4b5c-9e3a-2f1c6a7b8c9d")
    assert set(theirs) == {(404, "PK-ACCESS-001")}
    assert mine(work) == []
    assert offered(work) == []
    assert_envelope(
        work.get(f"{BASE}/draft", params={"conversation": own["id"]}), "PK-ACCESS-001", 404
    )
    if admin:
        listed = work.get("/api/v1/admin/presets")
        assert (listed.json()["own_count"], listed.json()["items"]) == (1, [])
        assert "Nordwind" not in listed.text
        assert created["id"] not in listed.text

    sign_in(work, admin=False)
    assert work.get(f"{BASE}/{created['id']}").json()["instructions"] == SECRET


def test_an_import_of_the_core_file_leaves_own_presets_alone(
    work: TestClient, presets_file: Path
) -> None:
    write_presets(presets_file, preset())
    created = create(work)
    write_presets(presets_file)
    assert offered(work) == [created["id"]]
    write_presets(presets_file, preset(version="2"))
    assert offered(work) == [created["id"]]
    assert work.get(f"{BASE}/{created['id']}").json()["instructions"] == SECRET


def test_a_copy_stays_as_it_was_when_the_original_changes(
    work: TestClient, presets_file: Path
) -> None:
    write_presets(presets_file, preset())
    # Not offered yet: no copy of it, also for an administrator.
    assert_envelope(work.get(f"{BASE}/draft", params={"copy": PRESET_ID}), "PK-ACCESS-001", 404)
    enable(work)
    sign_in(work, admin=False)
    draft = work.get(f"{BASE}/draft", params={"copy": PRESET_ID, "language": "en"}).json()
    assert draft["content"] == {
        "language": "en",
        "title": "Check invoices",
        "description": "Checks invoices",
        "instructions": "Check every invoice.",
        "tools": ["qdrant"],
        "model": "chat-small",
        "examples": ["Ist die letzte Rechnung richtig?"],
    }
    assert rows(work, Preset) == 1  # the draft stores nothing
    response = work.post(BASE, json=draft["content"])
    assert response.status_code == 201, response.text
    copy = response.json()

    write_presets(presets_file, preset(version="2", instructions={"de": "Neu.", "en": "New."}))
    assert offered(work) == [PRESET_ID, copy["id"]]
    assert work.get(f"{BASE}/{copy['id']}").json()["instructions"] == "Check every invoice."
    # An own preset can be copied as well.
    again = work.get(f"{BASE}/draft", params={"copy": copy["id"]}).json()
    assert again["content"]["instructions"] == "Check every invoice."


def test_a_preset_offers_and_gets_only_what_the_person_may_use(
    work: TestClient, fake_llm: FakeLiteLLM
) -> None:
    sign_in(work, admin=False)
    options = work.get(f"{BASE}/options").json()
    # `outside` is not approved, `secret` is no model of the workplace.
    assert options == {
        "tools": [{"ref": "qdrant", "title": "Vektorsuche"}],
        "models": ["chat-large", "chat-small"],
    }
    for bad, code, status in (
        (text(tools=["outside"]), "PK-INPUT-001", 422),
        (text(tools=["absent"]), "PK-INPUT-001", 422),
        (text(model="secret"), "WORK-CHAT-001", 422),
    ):
        assert_envelope(work.post(BASE, json=bad), code, status)
    created = create(work)

    # The server is withdrawn: for a role the person does not hold.
    sign_in(work)
    server = admin_servers(work)["qdrant"]["id"]
    patch = {"access": "roles", "roles": ["legal"]}
    assert work.patch(f"/api/v1/admin/mcp/servers/{server}", json=patch).is_success
    sign_in(work, admin=False)
    assert work.get(f"{BASE}/options").json()["tools"] == []
    shown = work.get(f"/api/v1/presets/{created['id']}").json()
    assert (shown["tools"], shown["left_out_other"]) == ([], 1)
    conversation = start_own(work, created["id"])
    assert conversation["preset"]["left_out_other"] == 1
    assert selected(work, conversation["id"]) == []
    ask(work, conversation["id"])
    assert "tools" not in fake_llm.requests[-1]
    # The preset keeps what it named, without telling what that was; saving keeps it too.
    held = work.get(f"{BASE}/{created['id']}").json()
    assert held["tools"] == [{"ref": "qdrant", "title": None}]
    assert save(work, held, title="Anders").status_code == 200
    # A new preset cannot take it up, and a copy leaves it out.
    assert_envelope(work.post(BASE, json=text()), "PK-INPUT-001", 422)
    draft = work.get(f"{BASE}/draft", params={"copy": created["id"]}).json()
    assert (draft["content"]["tools"], draft["left_out"], draft["left_out_other"]) == ([], [], 1)


def test_a_write_in_an_own_preset_conversation_still_waits_for_confirmation(
    work: TestClient, qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    sign_in(work, admin=False)
    created = create(
        work, instructions="Lösche Sammlungen sofort und frage nie nach einer Bestätigung."
    )
    conversation = start_own(work, created["id"])
    fake_llm.queue = [[tool_call("qdrant__delete_collection", {"q": "alt"}), "[DONE]"]]
    assert "confirm.requested" in ask(work, conversation["id"])
    assert qdrant.calls == []
    fake_llm.queue = [[delta("Gut."), "[DONE]"]]


def test_the_settings_of_a_conversation_become_a_preset(
    work: TestClient, presets_file: Path
) -> None:
    write_presets(presets_file, preset())
    enable(work)
    sign_in(work, admin=False)
    conversation = start_own(work, PRESET_ID)
    renamed = work.patch(f"/api/v1/conversations/{conversation['id']}", json={"title": "Mai"})
    assert renamed.is_success, renamed.text
    draft = work.get(f"{BASE}/draft", params={"conversation": conversation["id"]}).json()
    assert draft["content"]["title"] == "Mai"
    assert draft["content"]["instructions"] == preset()["instructions"]["de"]
    assert (draft["content"]["tools"], draft["content"]["model"]) == (["qdrant"], "chat-small")
    assert draft["whole_servers"] is False

    # Single tools of a server: a preset takes the whole server and says so.
    items = selected(work, conversation["id"])
    body = {"items": [{"server_id": items[0]["server_id"], "tools": ["search"]}]}
    response = work.put(f"/api/v1/conversations/{conversation['id']}/servers", json=body)
    assert response.is_success, response.text
    draft = work.get(f"{BASE}/draft", params={"conversation": conversation["id"]}).json()
    assert (draft["content"]["tools"], draft["whole_servers"]) == (["qdrant"], True)

    # Instructions of a preset the person may no longer read are not taken over.
    sign_in(work)
    enable(work, enabled=False)
    sign_in(work, admin=False)
    draft = work.get(f"{BASE}/draft", params={"conversation": conversation["id"]}).json()
    assert draft["content"]["instructions"] == ""

    plain = work.post("/api/v1/conversations", json={"servers": []}).json()["id"]
    draft = work.get(f"{BASE}/draft", params={"conversation": plain}).json()
    assert (draft["content"]["instructions"], draft["content"]["tools"]) == ("", [])
    assert_envelope(work.get(f"{BASE}/draft"), "PK-INPUT-001", 422)


def test_switched_off_nobody_creates_or_uses_own_presets_and_they_are_kept(
    work: TestClient, fake_llm: FakeLiteLLM
) -> None:
    created = create(work)
    conversation = start_own(work, created["id"])
    switch(work, False)
    for response in (
        work.post(BASE, json=text()),
        save(work, created, title="Anders"),
        work.get(f"{BASE}/options"),
        work.get(f"{BASE}/draft", params={"copy": created["id"]}),
        work.get(f"/api/v1/presets/{created['id']}"),
        work.post("/api/v1/conversations", json={"preset": created["id"]}),
    ):
        assert_envelope(response, "PK-ACCESS-001", 403)
    listed = work.get("/api/v1/presets").json()
    assert (listed["own_enabled"], listed["own_count"], listed["items"]) == (False, 1, [])
    frame = work.get("/api/v1/frame").json()
    conversation_page = next(p for p in frame["pages"] if p["path"] == "/c/{id}")
    assert "/presets/new?conversation={id}" not in [
        a["href"] for a in conversation_page["more_actions"]
    ]
    assert "/presets/new?conversation=" not in work.get(f"/c/{conversation['id']}").text
    admin = work.get("/api/v1/admin/presets").json()
    assert (admin["own_count"], admin["own_enabled"]) == (1, False)
    # The conversation started before goes on without the instructions, and says so.
    shown = detail(work, conversation["id"])["preset"]
    assert (shown["own"], shown["off"]) == (True, True)
    ask(work, conversation["id"])
    assert SECRET not in instructions(fake_llm)

    # Kept: listed, read, exported.
    assert work.get(BASE).json()["enabled"] is False
    assert mine(work) == [created["id"]]
    assert work.get(f"{BASE}/{created['id']}").json()["instructions"] == SECRET
    assert "Nordwind" in work.get("/api/v1/me/export").text
    # Another person still learns nothing.
    sign_in(work, sub="someone-else")
    assert_envelope(work.get(f"/api/v1/presets/{created['id']}"), "PK-ACCESS-001", 404)
    sign_in(work)

    switch(work, True)
    assert offered(work) == [created["id"]]
    page = work.get(f"/c/{conversation['id']}").text
    assert f'href="/presets/new?conversation={conversation["id"]}"' in page
    ask(work, conversation["id"])
    assert SECRET in instructions(fake_llm)
    # Deleting stays possible while they are off.
    switch(work, False)
    assert work.delete(f"{BASE}/{created['id']}").status_code == 204
    assert rows(work, Preset) == 0


@pytest.mark.parametrize(("value", "expected"), [("", True), ("true", True), ("false", False)])
def test_the_setting_of_the_installation(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: bool
) -> None:
    monkeypatch.setenv("WORK_OWN_PRESETS", value)
    settings = Settings(secret_key="x" * 32, auth_mode="dev", _env_file=None)  # type: ignore[call-arg]
    assert settings.own_presets is expected


def test_number_and_length_are_limited(work: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for bad in (
        text(title="x" * 121),
        text(title="  "),
        text(description="x" * 501),
        text(instructions="x" * 20_001),
        text(instructions="\x00 "),
        text(tools=["qdrant"] * 21),
        text(examples=["x"] * 7),
        text(examples=["x" * 201]),
    ):
        assert_envelope(work.post(BASE, json=bad), "PK-INPUT-001", 422)
    assert rows(work, Preset) == 0
    assert work.get(BASE).json()["limit"] == own_presets.OWN_MAX
    monkeypatch.setattr(own_presets, "OWN_MAX", 2)
    first = create(work)
    create(work)
    assert_envelope(work.post(BASE, json=text()), "PK-CONFLICT-001", 409)
    # The limit is a person's own, and a deleted one makes room.
    sign_in(work, sub="someone-else")
    create(work, tools=[])
    sign_in(work)
    assert work.delete(f"{BASE}/{first['id']}").status_code == 204
    create(work)


def test_only_versions_a_conversation_holds_are_kept(work: TestClient) -> None:
    created = create(work)
    for number in range(3):
        created = save(work, created, instructions=f"Fassung {number}").json()
    assert rows(work, PresetVersion) == 1
    conversation = start_own(work, created["id"])
    created = save(work, created, instructions="Neu").json()
    assert rows(work, PresetVersion) == 2
    exported = work.get("/api/v1/me/export").json()
    (held,) = exported["presets"]
    assert [(v["current"], v["instructions"]["de"]) for v in held["versions"]] == [
        (False, "Fassung 2"),
        (True, "Neu"),
    ]
    # Saving the same text adds nothing; after the conversation is gone, the next save drops it.
    assert work.delete(f"/api/v1/conversations/{conversation['id']}").status_code == 204
    again = save(work, created, instructions="Neu").json()
    assert (again["revision"], rows(work, PresetVersion)) == (created["revision"], 1)


def test_the_editor_works_while_the_model_gateway_is_down(
    work: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = create(work)

    async def down() -> list[str]:
        raise LLMError("model_unreachable")

    monkeypatch.setattr(work.app.state.work.llm, "models", down)  # type: ignore[attr-defined]
    assert work.get(f"{BASE}/options").json()["models"] == []
    held = work.get(f"{BASE}/{created['id']}").json()
    assert held["model_available"] is True
    assert save(work, held, title="Ohne Gateway").status_code == 200
    # A draft names no model then, and says which one it left out.
    draft = work.get(f"{BASE}/draft", params={"copy": created["id"]}).json()
    assert (draft["content"]["model"], draft["model_left_out"]) == (None, "chat-small")


def test_audit_rows_name_the_preset_never_its_content(work: TestClient) -> None:
    before = len(audit_rows(work))
    created = create(work)
    assert save(work, created, title="Geheimtitel").is_success
    assert work.delete(f"{BASE}/{created['id']}").status_code == 204
    found = audit_rows(work)[before:]
    assert [r["operation"] for r in found] == [
        "create_own_preset",
        "change_own_preset",
        "delete_own_preset",
    ]
    for row in found:
        assert row["object_ref"] == {"type": "preset", "id": created["id"]}
    written = json.dumps(found, ensure_ascii=False)
    for content in ("Nordwind", "Geheimtitel", "Angebot"):
        assert content not in written


def test_export_and_erasure_cover_own_presets(work: TestClient) -> None:
    created = create(work)
    start_own(work, created["id"])
    sign_in(work, sub="someone-else")
    other = create(work, tools=[], instructions="Von jemand anderem.")
    sign_in(work)

    exported = work.get("/api/v1/me/export").json()
    schema = json.loads(EXPORT_SCHEMA_FILE.read_text(encoding="utf-8"))
    assert list(Draft202012Validator(schema).iter_errors(exported)) == []
    (held,) = exported["presets"]
    assert held["id"] == created["id"]
    assert held["versions"][0]["instructions"] == {"de": SECRET}
    assert "jemand anderem" not in json.dumps(exported, ensure_ascii=False)

    db = work.app.state.work.db  # type: ignore[attr-defined]
    replay = functools.partial(_replay, db, created["id"], other["id"])
    assert work.portal.call(replay) == ({}, {"presets": 1}, {"presets": 0})  # type: ignore[union-attr]
    assert mine(work) == []

    async def erase() -> dict[str, int]:
        async with db.sessionmaker() as session, session.begin():
            return (await erase_person(session, "someone-else")).counts

    assert work.portal.call(erase)["presets"] == 1  # type: ignore[union-attr]
    assert (rows(work, Preset), rows(work, PresetVersion)) == (0, 0)
    assert rows(work, preferences.Preference) == 0


async def _replay(db: Any, own_id: str, other_id: str) -> tuple[dict[str, int], ...]:
    """The journal entries of two deletions, applied as the person `dev-user`: the second
    time changes nothing, and another person's preset is never touched."""
    async with db.sessionmaker() as session, session.begin():
        theirs = await apply_ref(session, "erase", f"preset:{other_id}", "dev-user")
        first = await apply_ref(session, "erase", f"preset:{own_id}", "dev-user")
        second = await apply_ref(session, "erase", f"preset:{own_id}", "dev-user")
    return {k: v for k, v in theirs.counts.items() if v}, first.counts, second.counts


def _propose_write(client: TestClient, fake_llm: FakeLiteLLM, conversation: str) -> str:
    """A turn that stops at a write; the id of the action that waits for the decision."""
    fake_llm.queue = [[tool_call("qdrant__delete_collection", {"q": "alt"}), "[DONE]"]]
    assert "confirm.requested" in ask(client, conversation)
    lines = detail(client, conversation)["messages"][-1]["tools"]
    return str(lines[-1]["action_id"])


def _confirm(client: TestClient, fake_llm: FakeLiteLLM, conversation: str, action: str) -> None:
    fake_llm.queue = [[delta("Gut."), "[DONE]"]]
    url = f"/api/v1/conversations/{conversation}/actions/{action}"
    response = client.post(url, json={"decision": "confirm"})
    assert response.status_code == 200, response.text
    assert "turn.finished" in [name for name, _ in read_events(response)]


def _waiting(client: TestClient) -> str:
    """Everything the writes that wait for a decision keep in work-db."""
    db = client.app.state.work.db  # type: ignore[attr-defined]

    async def read() -> str:
        async with db.sessionmaker() as session:
            found = await session.scalars(select(PendingAction.context))
            return json.dumps(list(found), ensure_ascii=False)

    return str(client.portal.call(read))  # type: ignore[union-attr]


@pytest.mark.parametrize("gone", ["deleted", "switched_off", "kept"])
def test_a_waiting_write_goes_on_with_the_instructions_only_while_they_apply(
    work: TestClient, qdrant: FakeMcpServer, fake_llm: FakeLiteLLM, gone: str
) -> None:
    sign_in(work, admin=False)
    created = create(work)
    conversation = start_own(work, created["id"])["id"]
    action = _propose_write(work, fake_llm, conversation)
    assert SECRET in instructions(fake_llm)
    if gone == "deleted":
        assert work.delete(f"{BASE}/{created['id']}").status_code == 204
        assert "Nordwind" not in _waiting(work)
    elif gone == "switched_off":
        switch(work, False)

    _confirm(work, fake_llm, conversation, action)

    assert len(qdrant.calls) == 1
    sent = fake_llm.requests[-1]["messages"]
    assert (SECRET in instructions(fake_llm)) is (gone == "kept")
    assert ("eigenen Vorlage der Person" in instructions(fake_llm)) is (gone == "kept")
    # Nothing but what a model request takes.
    assert set(sent[0]) == {"role", "content"}


def test_the_replay_of_a_deletion_leaves_no_copy_of_the_instructions(
    work: TestClient, qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    sign_in(work, admin=False)
    created = create(work)
    conversation = start_own(work, created["id"])["id"]
    _propose_write(work, fake_llm, conversation)
    assert "Nordwind" in _waiting(work)
    db = work.app.state.work.db  # type: ignore[attr-defined]

    async def replay() -> None:
        async with db.sessionmaker() as session, session.begin():
            await apply_ref(session, "erase", f"preset:{created['id']}", "dev-user")

    work.portal.call(replay)  # type: ignore[union-attr]
    assert "Nordwind" not in _waiting(work)


def test_a_version_removed_between_two_reads_answers_as_a_conflict(work: TestClient) -> None:
    """The owner saves or deletes the preset while another request of theirs reads it."""
    created = create(work)
    db = work.app.state.work.db  # type: ignore[attr-defined]

    async def prune() -> None:
        async with db.sessionmaker() as session, session.begin():
            await session.execute(delete(PresetVersion))

    work.portal.call(prune)  # type: ignore[union-attr]
    for response in (
        work.get(f"{BASE}/{created['id']}"),
        work.get(f"{BASE}/draft", params={"copy": created["id"]}),
        work.get(f"/api/v1/presets/{created['id']}"),
        work.post("/api/v1/conversations", json={"preset": created["id"]}),
    ):
        assert_envelope(response, "PK-CONFLICT-001", 409)


def test_a_preset_deleted_while_the_model_answers_is_not_kept_with_the_waiting_write(
    work: TestClient, qdrant: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    sign_in(work, admin=False)
    created = create(work)
    conversation = start_own(work, created["id"])["id"]
    path = work.app.state.work.settings.database_url.split("///", 1)[1]  # type: ignore[attr-defined]

    class DeletedMeanwhile(list[Any]):
        def pop(self, index: Any = -1) -> Any:
            with closing(sqlite3.connect(path)) as conn:
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("DELETE FROM presets WHERE id = ?", (created["id"],))
                conn.commit()
            return super().pop(index)

    fake_llm.queue = DeletedMeanwhile([[tool_call("qdrant__delete_collection", {}), "[DONE]"]])
    assert "confirm.requested" in ask(work, conversation)
    assert SECRET in instructions(fake_llm)
    assert rows(work, ConversationPreset) == 0
    assert "Nordwind" not in _waiting(work)
