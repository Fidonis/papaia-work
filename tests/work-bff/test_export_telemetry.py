"""The export of a person's data and what the workplace keeps for the telemetry add-on: all of it is
named, nothing of other persons, and without the add-on the export is what it was."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from mefakes import EXPORT_SCHEMA_FILE
from work_bff.config import Settings
from work_bff.db import (
    Base,
    Conversation,
    ConversationTrace,
    Database,
    Message,
    TraceDebugCentral,
    TraceDebugOwn,
)
from work_bff.me import data

ANNA, BEN = "anna-sub", "ben-sub"
WHEN = datetime(2027, 1, 2, 8, 0, tzinfo=UTC)
# Made with the version before these fields (Conversation and Message alone, `_plain` below).
GOLDEN = Path(__file__).with_name("export-without-telemetry.json")
TRACES = ["0" * 31 + "1", "0" * 31 + "2"]


class _Clock(datetime):
    @classmethod
    def now(cls, tz: Any = None) -> datetime:
        return WHEN


def _plain(number: int, owner: str) -> list[Any]:
    conversation = Conversation(
        id=f"c-{number}", owner=owner, title="Angebot", created_at=WHEN, updated_at=WHEN
    )
    return [
        conversation,
        *(
            Message(
                id=f"m-{number}-{n}",
                conversation_id=conversation.id,
                position=n,
                role=role,
                content=f"Text {n}",
                created_at=WHEN + timedelta(seconds=n),
            )
            for n, role in enumerate(("user", "assistant"))
        ),
    ]


def _export(settings: Settings, rows: list[Any]) -> bytes:
    async def work() -> bytes:
        db = Database(settings.database_url)
        try:
            await db.migrate()
            async with db.sessionmaker() as session, session.begin():
                for row in rows:
                    session.add(row)
                    await session.flush()
            person = {"sub": ANNA, "name": None, "email": None}
            parts = await data.export_stream(db.sessionmaker, ANNA, person=person)
            return b"".join([part async for part in parts])
        finally:
            await db.dispose()

    return asyncio.run(work())


def test_without_the_add_on_the_export_is_the_same_byte_for_byte(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(data, "datetime", _Clock)
    assert _export(settings, _plain(1, ANNA)) == GOLDEN.read_bytes()


def _central(number: int, **persons: str) -> TraceDebugCentral:
    return TraceDebugCentral(
        id=f"r-{number}",
        requested_at=WHEN + timedelta(days=number),
        approved_at=WHEN + timedelta(days=number, hours=1),
        ended_at=WHEN + timedelta(days=number, hours=2),
        ended="hand",
        **persons,
    )


def test_it_names_what_is_kept_for_the_add_on_and_nobody_else(settings: Settings) -> None:
    anna, *messages = _plain(1, ANNA)
    anna.debug_excluded = True
    ends = int(WHEN.timestamp()) + 3600
    rows = [
        anna,
        *messages,
        *_plain(2, BEN),
        *(ConversationTrace(trace_id=t, conversation_id="c-1") for t in TRACES),
        ConversationTrace(trace_id="f" * 32, conversation_id="c-2"),
        ConversationTrace(trace_id="e" * 32, conversation_id=None),
        TraceDebugOwn(
            owner=ANNA,
            conversation_id="c-1",
            number="12345678",
            period=1,
            started_at=WHEN,
            expires_at=ends,
        ),
        TraceDebugOwn(
            owner=BEN, conversation_id="c-2", number="87654321", period=1, expires_at=ends
        ),
        _central(
            1,
            requested_by=ANNA,
            requested_by_name="Anna",
            reason="Antworten fehlen",
            approved_by=BEN,
            approved_by_name="Ben",
            ended_by=BEN,
        ),
        _central(
            2,
            requested_by=BEN,
            requested_by_name="Ben",
            reason="Grund von Ben",
            approved_by=ANNA,
            approved_by_name="Anna",
            ended_by=ANNA,
        ),
        _central(3, requested_by=BEN, reason="Grund von Ben", approved_by=BEN),
    ]
    text = _export(settings, rows).decode()
    document = json.loads(text)
    Draft202012Validator(json.loads(EXPORT_SCHEMA_FILE.read_text(encoding="utf-8"))).validate(
        document
    )
    (conversation,) = document["conversations"]
    assert (conversation["traces"], conversation["debug_excluded"]) == (TRACES, True)
    (own,) = document["debug"]
    assert (own["conversation_id"], own["number"], own["ended_at"]) == ("c-1", "12345678", None)

    def at(days: int, hours: int = 0) -> str:
        return (WHEN + timedelta(days=days, hours=hours)).isoformat()

    assert document["debug_of_all"] == [
        {"role": "requested", "at": at(1), "reason": "Antworten fehlen"},
        {"role": "released", "at": at(2, 1)},
        {"role": "ended", "at": at(2, 2)},
    ]
    # Neither who else took part, nor when somebody did, nor their reasons.
    for other in (BEN, "Ben", "87654321", "f" * 32, "e" * 32, at(1, 1), at(1, 2), at(2)):
        assert other not in text


# --- nothing is forgotten ------------------------------------------------------------------------

NOT_A_PERSON = "says nothing about a person"
TECHNICAL = "a technical mark without a meaning of its own"
# Column -> where the export names it, or why it does not.
TELEMETRY = {
    "conversations.debug_excluded": "conversations[].debug_excluded",
    "messages.rating": "conversations[].messages[].rating",
    "messages.trace_id": "conversations[].traces",
    "messages.trace_span_id": TECHNICAL,
    "messages.trace_started_ns": "the time of the answer, which the message names",
    "messages.trace_period": TECHNICAL,
    "messages.trace_debug_id": "the debug it began under: `debug`, or that of all",
    "messages.data_class": "a setting of the installation; the conversation names its class",
    "conversation_traces.trace_id": "conversations[].traces",
    "conversation_traces.conversation_id": "conversations[].traces",
    "conversation_traces.measures_only": TECHNICAL,
    "conversation_traces.step": TECHNICAL,
    "conversation_traces.tries": TECHNICAL,
    "conversation_traces.due_at": TECHNICAL,
    "trace_debug_own.id": TECHNICAL,
    "trace_debug_own.owner": "the person of the export",
    "trace_debug_own.conversation_id": "debug[].conversation_id",
    "trace_debug_own.all_id": TECHNICAL,
    "trace_debug_own.number": "debug[].number",
    "trace_debug_own.period": TECHNICAL,
    "trace_debug_own.started_at": "debug[].started_at",
    "trace_debug_own.expires_at": "debug[].expires_at",
    "trace_debug_own.ended_at": "debug[].ended_at",
    "trace_debug_central.id": TECHNICAL,
    "trace_debug_central.reason": "debug_of_all[].reason, to the person who wrote it",
    "trace_debug_central.requested_by": "debug_of_all[].role",
    "trace_debug_central.requested_by_name": "their own name is in `person`, others are not named",
    "trace_debug_central.requested_at": "debug_of_all[].at",
    "trace_debug_central.approved_by": "debug_of_all[].role",
    "trace_debug_central.approved_by_name": "their own name is in `person`, others are not named",
    "trace_debug_central.approved_at": "debug_of_all[].at",
    "trace_debug_central.self_approved": "two entries of `debug_of_all` say the same",
    "trace_debug_central.period": TECHNICAL,
    "trace_debug_central.expires_at": NOT_A_PERSON,
    "trace_debug_central.max_class": NOT_A_PERSON,
    "trace_debug_central.ended_at": "debug_of_all[].at, to the person who ended it",
    "trace_debug_central.ended": NOT_A_PERSON,
    "trace_debug_central.ended_by": "debug_of_all[].role",
}
WHOLE = ("conversation_traces", "trace_debug_own", "trace_debug_central")
# The columns of conversations and messages from before the telemetry; a new one is looked at here.
BEFORE = {
    "conversations": "id owner title model created_at updated_at tools_auto tools_own "
    "without_memory",
    "messages": "id conversation_id position role content reasoning status error model "
    "prompt_tokens completion_tokens created_at edited_at file_notes tool_picks",
}
TABLES = """message_files file_vectors conversation_classes analyses preferences dashboards
mail_accounts mail_conversations mail_seen mcp_servers mcp_tools mcp_access_grants
mcp_access_requests mcp_credentials mcp_oauth_clients conversation_servers mcp_person_defaults
message_tools message_tool_files pending_actions web_sessions me_requests me_receipts erasure_state
presets preset_versions conversation_presets projects project_files conversation_projects""".split()
# The setting of the whole installation.
WITHOUT_A_PERSON = ["trace_settings"]


def test_every_table_and_column_is_exported_or_left_out_for_a_reason() -> None:
    tables = {table.name: table for table in Base.metadata.sorted_tables}
    # A new table belongs into TELEMETRY or, looked at for the export, into TABLES.
    assert set(tables) - set(TABLES) - set(WITHOUT_A_PERSON) == {*WHOLE, *BEFORE}
    columns = {
        f"{name}.{column.name}"
        for name in (*WHOLE, *BEFORE)
        for column in tables[name].columns
        if column.name not in BEFORE.get(name, "").split()
    }
    assert columns == set(TELEMETRY)
    assert all(TELEMETRY.values())


def test_the_places_it_names_are_in_the_schema() -> None:
    schema = json.loads(EXPORT_SCHEMA_FILE.read_text(encoding="utf-8"))

    def has(path: str) -> bool:
        node = schema
        for part in path.split("."):
            node = node["properties"].get(part.removesuffix("[]"))
            if node is None:
                return False
            if part.endswith("[]"):
                node = node["items"]
        return True

    places = [where.split(",")[0] for where in TELEMETRY.values() if "[]" in where]
    assert places and [place for place in places if not has(place)] == []
