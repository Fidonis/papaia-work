"""The erasure of a person (`work_bff.erasure.person`), the commands of the core without the
journal (`work_bff.cli`) and the export of the tool categories. Runs on every platform: none of
it needs the kit's journal."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator
from sqlalchemy import String, Text, select

from conftest import SECRET
from erasurefakes import ANNA, BEN, add_person, add_server, count, rows_naming
from mefakes import EXPORT_SCHEMA_FILE
from work_bff import cli
from work_bff.config import Settings
from work_bff.db import Base, Conversation, Database, Message, MessageTool
from work_bff.erasure import person
from work_bff.me.data import export_document

EXPOSES_FILE = EXPORT_SCHEMA_FILE.with_name("exposes.yaml")


def _database(settings: Settings) -> Path:
    return Path(settings.database_url.split("///", 1)[1])


async def _filled(settings: Settings) -> None:
    """Anna and Ben with a row in every table; Anna approved the server and decided for Ben."""
    db = Database(settings.database_url)
    try:
        await db.migrate()
        async with db.sessionmaker() as session, session.begin():
            server_id = await add_server(session, "crm", approved_by=ANNA)
            await add_person(session, ANNA, server_id, decided_by="sub-admin-c4e1")
            await add_person(session, BEN, server_id, decided_by=ANNA)
    finally:
        await db.dispose()


@pytest.fixture
def filled(settings: Settings) -> Iterator[Path]:
    asyncio.run(_filled(settings))
    yield _database(settings)


# --- references ----------------------------------------------------------------------------------


def test_object_references_name_the_object_never_content() -> None:
    moment = datetime(2026, 12, 12, 8, 30, 1, 123456, tzinfo=UTC)
    ref = person.category_ref("conversations", moment, "rcpt-0011223344556677")
    assert ref == "category:conversations:20261212T083001.123456Z:rcpt-0011223344556677"
    parsed = person.parse_ref(ref)
    assert (parsed.type, parsed.id, parsed.before, parsed.receipt_id) == (
        "category",
        "conversations",
        moment,
        "rcpt-0011223344556677",
    )
    assert person.parse_ref("mail_account:abc-1:rcpt-1").receipt_id == "rcpt-1"
    assert person.parse_ref("tool_sign_in:abc").type == "tool_sign_in"
    assert person.object_ref("preset", "abc") == "preset:abc"
    assert person.parse_ref("preset:abc").type == "preset"
    edited = person.message_ref("abc-1", moment)
    assert edited == "message:abc-1:20261212T083001.123456Z"
    parsed = person.parse_ref(edited)
    assert (parsed.type, parsed.id, parsed.before) == ("message", "abc-1", moment)
    assert person.person_ref("9b2f0c4e-1a2b-4c3d-8e9f-0a1b2c3d4e5f").startswith("person:")
    for wrong in (
        "category:conversations",
        "category:settings:20261212T083001.123456Z",
        "conversation:abc:20261212T083001.123456Z",
        "message:abc",
        "calendar:abc",
        "conversation:a b",
        "",
    ):
        with pytest.raises(ValueError):
            person.parse_ref(wrong)
    with pytest.raises(ValueError):
        person.object_ref("person", "x")
    with pytest.raises(ValueError):
        person.object_ref("message", "x")
    with pytest.raises(ValueError):
        person.category_ref("settings", moment)


def test_every_column_that_names_a_person_is_known() -> None:
    """A new table with a subject must join the erasure of a person."""
    known = {
        f"{c.class_.__tablename__}.{c.key}"
        for c in (*person.OWN_SUBJECT_COLUMNS, *person.ADMIN_SUBJECT_COLUMNS)
    }
    named = {
        f"{table.name}.{column.name}"
        for table in Base.metadata.sorted_tables
        for column in table.columns
        if isinstance(column.type, String | Text)
        and (column.name in ("sub", "owner") or column.name.endswith("_by"))
    }
    assert named == known


# --- the erasure of a person ---------------------------------------------------------------------


async def _erase(settings: Settings, sub: str) -> person.Erased:
    db = Database(settings.database_url)
    try:
        async with db.sessionmaker() as session, session.begin():
            return await person.erase_person(session, sub)
    finally:
        await db.dispose()


def test_the_erasure_of_a_person_leaves_no_row_of_the_person(
    settings: Settings, filled: Path
) -> None:
    before = rows_naming(filled, BEN)
    assert rows_naming(filled, ANNA)

    erased = asyncio.run(_erase(settings, ANNA))

    assert rows_naming(filled, ANNA) == []
    # Ben keeps everything; Anna's name on the decisions about Ben is gone, the decisions stay.
    assert rows_naming(filled, BEN) == before
    assert count(filled, "SELECT count(*) FROM mcp_access_grants WHERE sub = ?", BEN) == 1
    assert count(filled, "SELECT count(*) FROM mcp_servers WHERE approved_by IS NULL") == 1
    # Rows without a subject go with what they belong to.
    assert count(filled, "SELECT count(*) FROM conversation_classes") == 1
    assert erased.counts["conversations"] >= 1
    for category in ("analyses", "mail_accounts", "tool_sign_ins", "tool_choices"):
        assert erased.counts[category] == 1, category
    assert erased.counts["tool_access"] == 2
    assert erased.counts["presets"] == 1
    assert erased.counts["settings"] == 2
    assert erased.counts["sessions"] == 1
    assert erased.counts["me_requests"] == 1
    assert erased.counts["deletion_receipts"] == 1
    assert len(erased.mail_account_ids) == 1
    # Twice changes nothing more.
    assert asyncio.run(_erase(settings, ANNA)).total == 0


def _declared_categories() -> list[str]:
    document = yaml.safe_load(EXPOSES_FILE.read_text(encoding="utf-8"))
    categories: list[str] = []
    for entry in document["exposes"]:
        storage = entry.get("storage") or {}
        if storage.get("personal_data") is True:
            categories += [c["id"] for c in storage["categories"] if c["id"] not in categories]
    return categories


def _check_receipt(doc: dict[str, Any]) -> None:
    """The checks of the core's `papaia-ctl person erase` on a module's receipt."""
    assert set(doc) == {"categories", "journal"}
    seen = []
    for item in doc["categories"]:
        if item["state"] == "done":
            assert set(item) == {"id", "state", "deleted"}
            assert type(item["deleted"]) is int and item["deleted"] >= 0
        else:
            assert item["state"] == "kept"
            assert set(item) == {"id", "state", "until", "reason"}
            assert item["reason"] in ("legal_obligation", "legal_hold")
            datetime.strptime(item["until"], "%Y-%m-%d")
        seen.append(item["id"])
    assert seen == _declared_categories()
    for entry in doc["journal"]:
        assert set(entry) == {"id", "seq"}


def test_person_erase_prints_a_receipt_over_every_declared_category(
    settings: Settings, filled: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setenv("PAPAIA_PERSON_SUB", ANNA)
    monkeypatch.setenv("PAPAIA_CORRELATION_ID", "9b2f0c4e-1a2b-4c3d-8e9f-0a1b2c3d4e5f")

    assert cli.run("person-erase", settings) == 0

    out = capsys.readouterr().out
    assert out.count("\n") == 1
    receipt = json.loads(out)
    _check_receipt(receipt)
    # Without the journal's key the erasure is not journaled.
    assert receipt["journal"] == []
    states = {c["id"]: c for c in receipt["categories"]}
    assert states["audit_outbox"]["state"] == "kept"
    assert states["mail_accounts"] == {"id": "mail_accounts", "state": "done", "deleted": 1}
    assert rows_naming(filled, ANNA, skip=("audit_outbox",)) == []


def test_the_commands_refuse_without_a_person(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.delenv("PAPAIA_PERSON_SUB", raising=False)
    assert cli.run("person-erase", settings) == 2
    assert cli.run("person-export", settings) == 2
    # The replay needs the journal.
    assert cli.run("erasure-replay", settings) == 2
    assert capsys.readouterr().out == ""


# --- the export --------------------------------------------------------------------------------


def test_the_export_holds_the_tool_categories_without_secrets(
    settings: Settings, filled: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setenv("PAPAIA_PERSON_SUB", ANNA)
    assert cli.run("person-export", settings) == 0
    document = json.loads(capsys.readouterr().out)

    schema = json.loads(EXPORT_SCHEMA_FILE.read_text(encoding="utf-8"))
    assert list(Draft202012Validator(schema).iter_errors(document)) == []
    assert [c["data_class"] for c in document["conversations"]].count("confidential") == 1
    assert {c["data_class"] for c in document["conversations"]} == {"confidential", None}
    (call,) = document["tool_calls"]
    assert call["arguments"] == {"query": f"Angebote von {ANNA}"}
    assert call["result"] == f"Angebot 7 an {ANNA}"
    (sign_in,) = document["tool_sign_ins"]
    assert sign_in == {
        "server_id": sign_in["server_id"],
        "server": "Server crm",
        "kind": "oauth",
        "account": ANNA,
        "scopes": ["read"],
        "connected_at": sign_in["connected_at"],
        "last_used_at": None,
    }
    assert [d["on"] for d in document["tool_choices"]["defaults"]] == [True]
    assert len(document["tool_choices"]["conversations"]) == 1
    (request,) = document["tool_access"]["requests"]
    assert request["state"] == "granted"
    assert len(document["tool_access"]["grants"]) == 1
    (own,) = document["presets"]
    assert own["versions"][0]["instructions"] == {"de": f"Schreibe als {ANNA}."}
    # Who decided is not part of the person's export, nor any secret.
    text = json.dumps(document)
    assert BEN not in text
    assert "secrets" not in text


async def _export(settings: Settings, sub: str) -> dict[str, Any]:
    db = Database(settings.database_url)
    try:
        return await export_document(db.sessionmaker, sub, person={"sub": sub})
    finally:
        await db.dispose()


def test_an_export_without_tools_has_empty_tool_categories(settings: Settings) -> None:
    async def empty() -> dict[str, Any]:
        db = Database(settings.database_url)
        try:
            await db.migrate()
        finally:
            await db.dispose()
        return await _export(settings, ANNA)

    document = asyncio.run(empty())
    assert document["tool_calls"] == []
    assert document["tool_sign_ins"] == []
    assert document["tool_choices"] == {"defaults": [], "conversations": []}
    assert document["tool_access"] == {"requests": [], "grants": []}


def test_a_category_entry_deletes_only_what_was_there_at_its_time(settings: Settings) -> None:
    """The replay of "erase all conversations" leaves the conversations started after it."""
    moment = datetime(2026, 12, 12, 8, 30, tzinfo=UTC)

    async def replayed() -> list[str]:
        db = Database(settings.database_url)
        try:
            await db.migrate()
            async with db.sessionmaker() as session, session.begin():
                session.add_all(
                    [
                        Conversation(owner=ANNA, title="old", created_at=moment),
                        Conversation(owner=ANNA, title="new", created_at=moment.replace(hour=9)),
                        Conversation(owner=BEN, title="ben", created_at=moment),
                    ]
                )
            ref = person.category_ref("conversations", moment.replace(minute=45))
            async with db.sessionmaker() as session, session.begin():
                erased = await person.apply_ref(session, "erase", ref, ANNA)
                assert erased.counts == {"conversations": 1}
            async with db.sessionmaker() as session:
                return sorted(await session.scalars(select(Conversation.title)))
        finally:
            await db.dispose()

    assert asyncio.run(replayed()) == ["ben", "new"]


@pytest.mark.parametrize(
    ("title", "kept_title"), [("Alte Frage", ""), ("Von mir", "Von mir")], ids=["derived", "chosen"]
)
def test_a_message_entry_removes_from_the_message_on(
    settings: Settings, title: str, kept_title: str
) -> None:
    """The replay of an edit: the message and every later one go, with what hangs on them. A
    message edited at or after the entry holds newer text and stays."""
    moment = datetime(2026, 12, 12, 8, 30, tzinfo=UTC)

    async def replayed() -> None:
        db = Database(settings.database_url)
        try:
            await db.migrate()
            async with db.sessionmaker() as session, session.begin():
                conversation = Conversation(owner=ANNA, title=title)
                session.add(conversation)
                await session.flush()
                rows = [
                    Message(conversation_id=conversation.id, position=i, role=role, content=text)
                    for i, (role, text) in enumerate(
                        [("user", "Alte Frage"), ("assistant", "Antwort")]
                    )
                ]
                session.add_all(rows)
                await session.flush()
                session.add(
                    MessageTool(message_id=rows[1].id, position=0, tool="search", status="done")
                )
            ref = person.message_ref(rows[0].id, moment)

            async def apply(sub: str) -> tuple[str, int, int]:
                async with db.sessionmaker() as session, session.begin():
                    await person.apply_ref(session, "erase", ref, sub)
                async with db.sessionmaker() as session:
                    found = await session.get(Conversation, conversation.id)
                    assert found is not None
                    messages = list(await session.scalars(select(Message.id)))
                    tools = list(await session.scalars(select(MessageTool.id)))
                    return found.title, len(messages), len(tools)

            # Another person's entry, and an entry older than the text the message holds now.
            assert await apply(BEN) == (title, 2, 1)
            for edited_at in (moment, moment + timedelta(hours=1)):
                async with db.sessionmaker() as session, session.begin():
                    stored = await session.get(Message, rows[0].id)
                    assert stored is not None
                    stored.edited_at = edited_at
                assert await apply(ANNA) == (title, 2, 1)
            # Edited before the entry: the text the entry replaced is back.
            async with db.sessionmaker() as session, session.begin():
                stored = await session.get(Message, rows[0].id)
                assert stored is not None
                stored.edited_at = moment - timedelta(hours=1)
            assert await apply(ANNA) == (kept_title, 0, 0)
            assert await apply(ANNA) == (kept_title, 0, 0)
        finally:
            await db.dispose()

    asyncio.run(replayed())


def test_the_lifecycle_port_needs_the_journal_and_tls() -> None:
    with pytest.raises(ValueError, match="WORK_LIFECYCLE_PORT"):
        Settings(secret_key=SECRET, auth_mode="dev", lifecycle_port=8443)
