"""The retention period and the clearing of one account's history (`work_bff.retention`): what
goes with a conversation idle too long, what stays, the commands `history-count` and
`history-clear`, the daily run of the service and what the workplace says about it. The journal
lines of these deletions are tested in `test_erasure_journal.py`."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from papaia_kit.audit import validate_event
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erasurefakes import ANNA, BEN
from retentionfakes import add_analysis, add_conversation, add_mailbox, days_ago
from work_bff import cli, retention
from work_bff.analysis.views import ViewSpec
from work_bff.api.analyses import patch_analysis
from work_bff.api.schemas import AnalysisPatch
from work_bff.audit import WorkAudit
from work_bff.config import Settings
from work_bff.db import (
    Analysis,
    Conversation,
    ConversationClass,
    ConversationPreset,
    Database,
    MailAccount,
    MailConversation,
    McpCredential,
    Message,
    MessageFile,
    MessageTool,
    PendingAction,
    Preference,
    Preset,
    PresetVersion,
    as_utc,
    utcnow,
)
from work_bff.engine.turns import TurnError, prepare_turn
from work_bff.erasure.person import conversations_ref, parse_ref

Work = tuple[Database, WorkAudit]


async def conversations(db: Database) -> set[str]:
    async with db.sessionmaker() as session:
        return set(await session.scalars(select(Conversation.id)))


async def amount(db: Database, model: Any) -> int:
    async with db.sessionmaker() as session:
        return int(await session.scalar(select(func.count()).select_from(model)) or 0)


def outbox(settings: Settings) -> list[dict[str, Any]]:
    with sqlite3.connect(settings.database_url.split("///", 1)[1]) as conn:
        rows = conn.execute("SELECT body FROM audit_outbox ORDER BY source_seq").fetchall()
    return [json.loads(body) for (body,) in rows]


async def _open(settings: Settings) -> Work:
    db = Database(settings.database_url)
    await db.migrate()
    audit = WorkAudit(settings, db.engine)
    await audit.start(deliver=False)
    return db, audit


@pytest.fixture
async def work(settings: Settings) -> AsyncIterator[Work]:
    db, audit = await _open(settings)
    yield db, audit
    await db.dispose()


async def _expire(work: Work, days: int = 30, **kwargs: Any) -> retention.Counts:
    db, audit = work
    return await retention.expire(db.sessionmaker, days=days, erasure=None, audit=audit, **kwargs)


async def _clear(work: Work, sub: str) -> retention.Counts:
    db, audit = work
    by = retention.Deletion("papaia-ctl", "clear_history", "operator_request", "c-1")
    return await retention.delete_idle(
        db.sessionmaker,
        sub=sub,
        before=utcnow(),
        analyses=False,
        by=by,
        erasure=None,
        audit=audit,
    )


# --- the retention period ----------------------------------------------------------------------


async def test_a_period_deletes_what_was_idle_longer_with_all_that_belongs_to_it(
    work: Work, settings: Settings
) -> None:
    db, _ = work
    async with db.sessionmaker() as session, session.begin():
        old = await add_conversation(session, ANNA, idle=31)
        # Started with a preset, a data class and a write that waits for its confirmation.
        session.add(Preset(id="p-1", source_type="manual", current_version_id="v-1"))
        await session.flush()
        session.add(PresetVersion(id="v-1", preset_id="p-1", number=1, label="1", content={}))
        await session.flush()
        session.add(ConversationPreset(conversation_id=old, preset_id="p-1", version_id="v-1"))
        session.add(ConversationClass(conversation_id=old, data_class="internal"))
        call = await session.scalar(
            select(MessageTool.id)
            .join(Message, Message.id == MessageTool.message_id)
            .where(Message.conversation_id == old)
        )
        session.add(
            PendingAction(
                conversation_id=old,
                owner=ANNA,
                message_tool_id=call,
                server_id="s-1",
                tool="create",
                call_id="call-1",
                model="chat-small",
            )
        )
        young = await add_conversation(session, ANNA, idle=29)
        await add_conversation(session, BEN, idle=31)
        await add_analysis(session, ANNA, idle=31, view_idle=31)
        # Its view was changed since: still in use.
        used = await add_analysis(session, ANNA, idle=31, view_idle=2)
        await add_mailbox(session, ANNA, idle=31)
        # A file waits to be sent: the person is at work in it.
        waiting = await add_conversation(session, ANNA, idle=31)
        session.add(
            MessageFile(
                conversation_id=waiting,
                name="neu.txt",
                media_type="text/plain",
                size=1,
                text="n",
                data=b"n",
            )
        )

    counts = await _expire(work)

    assert counts == retention.Counts(
        conversations=3, analyses=1, messages=8, files=4, tool_calls=4
    )
    assert await conversations(db) == {young, used, waiting}
    assert await amount(db, Message) == 6
    assert await amount(db, MessageFile) == 4
    assert await amount(db, MessageTool) == 3
    assert await amount(db, Analysis) == 1
    # What the conversation had of a preset goes with it; the preset stays.
    for model in (ConversationPreset, ConversationClass, PendingAction):
        assert await amount(db, model) == 0, model.__name__
    assert [await amount(db, m) for m in (Preset, PresetVersion)] == [1, 1]
    # The mailbox stays; only the conversation beside it went.
    assert await amount(db, MailAccount) == 1
    assert await amount(db, MailConversation) == 0

    rows = outbox(settings)
    for row in rows:
        validate_event(row)
    assert {(r["operation"], r["effect"], r["result"]) for r in rows} == {
        ("retention_delete", "delete", "allowed")
    }
    assert {(r["identity_kind"], r["service_account"]) for r in rows} == {
        ("service", "papaia-work")
    }
    deleted = {r["object_ref"]["id"]: r["detail"]["count"] for r in rows}
    assert deleted == {ANNA: 3, BEN: 1}
    # No title and no content.
    text = json.dumps(rows)
    assert not any(word in text for word in ("Meier", "Frage", "Antwort", "Treffer", "notiz"))


async def test_without_a_period_nothing_is_deleted(work: Work) -> None:
    db, _ = work
    async with db.sessionmaker() as session, session.begin():
        await add_conversation(session, ANNA, idle=4000)
    assert await _expire(work, days=0) == retention.Counts()
    assert await amount(db, Conversation) == 1


async def test_an_answer_being_written_is_not_cut_off(work: Work) -> None:
    db, _ = work
    async with db.sessionmaker() as session, session.begin():
        written = await add_conversation(session, ANNA, idle=31, status="streaming")
        await add_conversation(session, ANNA, idle=31)

    before = utcnow()
    preview = await retention.preview(db.sessionmaker, sub=ANNA, before=before, analyses=False)
    assert (preview.conversations, preview.skipped) == (1, 1)
    counts = await _clear(work, ANNA)
    assert (counts.conversations, counts.skipped) == (1, 1)
    assert await conversations(db) == {written}
    assert await amount(db, Message) == 2

    async with db.sessionmaker() as session, session.begin():
        await session.execute(update(Message).values(status="complete"))
    assert (await _expire(work)).conversations == 1
    assert await conversations(db) == set()


async def test_a_step_holds_up_to_six_conversations_of_one_person(
    work: Work, settings: Settings
) -> None:
    db, _ = work
    async with db.sessionmaker() as session, session.begin():
        for _number in range(7):
            await add_conversation(session, ANNA, idle=31)
        await add_conversation(session, BEN, idle=31)
    await _expire(work)
    steps = sorted((r["object_ref"]["id"], r["detail"]["count"]) for r in outbox(settings))
    assert steps == [(ANNA, 1), (ANNA, 6), (BEN, 1)]


async def test_a_run_that_may_not_go_on_deletes_nothing(work: Work) -> None:
    db, _ = work
    async with db.sessionmaker() as session, session.begin():
        await add_conversation(session, ANNA, idle=31)
    assert await _expire(work, may_go_on=lambda: False) == retention.Counts()
    assert await amount(db, Conversation) == 1


def test_a_reference_names_up_to_six_conversations() -> None:
    ids = [f"00000000-0000-4000-8000-{number:012d}" for number in range(7)]
    ref = conversations_ref(ids[:6])
    assert len(ref) <= 256
    parsed = parse_ref(ref)
    assert (parsed.type, parsed.ids) == ("conversations", tuple(ids[:6]))
    for wrong in (ids, [], ["c-1"], [ids[0] + "."]):
        with pytest.raises(ValueError, match="not conversation ids"):
            conversations_ref(wrong)
    with pytest.raises(ValueError, match="unknown object reference"):
        parse_ref("conversations:" + ".".join(ids))


# --- the history of one account ----------------------------------------------------------------


def _seed(settings: Settings, fill: Callable[[AsyncSession], Any]) -> Any:
    async def run() -> Any:
        db, _ = await _open(settings)
        try:
            async with db.sessionmaker() as session, session.begin():
                return await fill(session)
        finally:
            await db.dispose()

    return asyncio.run(run())


def _amounts(settings: Settings, *models: Any) -> list[int]:
    async def run() -> list[int]:
        db = Database(settings.database_url)
        try:
            return [await amount(db, model) for model in models]
        finally:
            await db.dispose()

    return asyncio.run(run())


def _command(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
    **env: str,
) -> tuple[int, dict[str, Any] | None]:
    """Run a command of the core; its exit status and JSON line."""
    for name in ("PAPAIA_PERSON_SUB", "PAPAIA_HISTORY_BEFORE"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    capsys.readouterr()
    code = cli.run(command, settings)
    out = capsys.readouterr().out
    return code, json.loads(out) if out else None


def test_the_count_names_what_the_clearing_removes_from_that_account_alone(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fill(db: AsyncSession) -> str:
        await add_conversation(db, ANNA, idle=40)
        await add_conversation(db, ANNA, idle=0)
        await add_analysis(db, ANNA, idle=3, view_idle=3)
        await add_mailbox(db, ANNA, idle=3)
        db.add(Preference(sub=ANNA, data={}))
        db.add(McpCredential(sub=ANNA, server_id="s-1", kind="key", secrets="x"))
        return await add_conversation(db, BEN, idle=40)

    async def server(db: AsyncSession) -> None:
        from work_bff.db import McpServer

        db.add(McpServer(id="s-1", slug="crm", origin="manual", url="http://crm.test"))

    _seed(settings, server)
    bens = _seed(settings, fill)
    tables = (Conversation, Message, MessageFile, MessageTool, Analysis)
    stays = (Preference, McpCredential, MailAccount)

    code, counted = _command(settings, monkeypatch, capsys, "history-count", PAPAIA_PERSON_SUB=ANNA)
    assert code == 0
    assert counted == {
        "conversations": 3,
        "messages": 6,
        "files": 3,
        "tool_calls": 3,
        "skipped": 0,
        "dry_run": True,
        "journaled": False,
    }
    assert _amounts(settings, *tables) == [5, 10, 5, 5, 1]

    code, cleared = _command(settings, monkeypatch, capsys, "history-clear", PAPAIA_PERSON_SUB=ANNA)
    assert code == 0
    assert cleared == {**counted, "dry_run": False}
    # The analysis stays with its conversation, as do the settings, the sign-in and the mailbox.
    assert _amounts(settings, *tables) == [2, 4, 2, 2, 1]
    assert _amounts(settings, *stays) == [1, 1, 1]
    rows = outbox(settings)
    for row in rows:
        validate_event(row)
    assert {(r["operation"], r["service_account"], r["object_ref"]["id"]) for r in rows} == {
        ("clear_history", "papaia-ctl", ANNA)
    }

    async def left(db: AsyncSession) -> set[str]:
        return set(await db.scalars(select(Conversation.id)))

    async def analysed(db: AsyncSession) -> set[str]:
        return set(await db.scalars(select(Analysis.conversation_id)))

    assert _seed(settings, left) == {bens} | _seed(settings, analysed)


def test_a_date_keeps_what_was_used_since(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fill(db: AsyncSession) -> str:
        await add_conversation(db, ANNA, idle=10)
        return await add_conversation(db, ANNA, idle=1)

    recent = _seed(settings, fill)
    env = {
        "PAPAIA_PERSON_SUB": ANNA,
        "PAPAIA_HISTORY_BEFORE": days_ago(5).date().isoformat(),
    }
    _, counted = _command(settings, monkeypatch, capsys, "history-count", **env)
    assert counted is not None and counted["conversations"] == 1
    _, cleared = _command(settings, monkeypatch, capsys, "history-clear", **env)
    assert cleared is not None and cleared["conversations"] == 1

    async def left(db: AsyncSession) -> list[str]:
        return list(await db.scalars(select(Conversation.id)))

    assert _seed(settings, left) == [recent]


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"PAPAIA_PERSON_SUB": ANNA, "PAPAIA_HISTORY_BEFORE": ""},
        {"PAPAIA_PERSON_SUB": ANNA, "PAPAIA_HISTORY_BEFORE": "2026-13-01"},
        {"PAPAIA_PERSON_SUB": ANNA, "PAPAIA_HISTORY_BEFORE": "20260101"},
    ],
)
def test_a_request_the_command_does_not_understand_deletes_nothing(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    env: dict[str, str],
) -> None:
    _seed(settings, lambda db: add_conversation(db, ANNA, idle=10))
    for command in ("history-count", "history-clear"):
        assert _command(settings, monkeypatch, capsys, command, **env) == (2, None)
    assert _amounts(settings, Conversation) == [1]


# --- the service -------------------------------------------------------------------------------


def _wait_until(done: Callable[[], bool], seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if done():
            return True
        time.sleep(0.05)
    return False


def _halt(folder: Path) -> None:
    folder.mkdir(exist_ok=True)
    document = {"active": True, "by": "host:ops", "reason": "test", "since": 1790000000}
    (folder / "halt.json").write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.parametrize(
    ("days", "halted", "deleted"), [(30, False, True), (0, False, False), (30, True, False)]
)
def test_the_service_applies_the_period_shortly_after_its_start(
    settings: Settings,
    make_client: Callable[..., TestClient],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    days: int,
    halted: bool,
    deleted: bool,
) -> None:
    monkeypatch.setattr(retention, "FIRST_RUN_SECONDS", 0.05)
    if halted:
        _halt(tmp_path / "state")
        monkeypatch.setenv("PAPAIA_HALT_DIR", str(tmp_path / "state"))
    _seed(settings, lambda db: add_conversation(db, ANNA, idle=31))

    make_client(retention_days=days)

    gone = _wait_until(lambda: _amounts(settings, Conversation) == [0], 10.0 if deleted else 1.0)
    assert gone is deleted


def test_the_workplace_says_when_a_conversation_goes(
    make_client: Callable[..., TestClient],
) -> None:
    for days in (30, 0):
        client = make_client(retention_days=days)
        client.get("/auth/login")
        me = client.get("/api/v1/me").json()
        client.headers["X-CSRF-Token"] = me["csrf_token"]
        assert me["retention_days"] == days
        created = client.post("/api/v1/conversations", json={}).json()
        client.post(
            "/api/v1/analyses",
            params={"filename": "a.csv"},
            content=b"a;b\n1;2\n",
            headers={"Content-Type": "text/csv"},
        )
        listed = client.get("/api/v1/conversations").json()["items"][0]
        detail = client.get(f"/api/v1/conversations/{created['id']}").json()
        analysis = client.get("/api/v1/analyses").json()["items"][0]
        for item in (created, listed, detail, analysis):
            if not days:
                assert item["delete_after"] is None
                continue
            changed = datetime.fromisoformat(item["updated_at"])
            assert datetime.fromisoformat(item["delete_after"]) == changed + timedelta(days=30)


# --- PostgreSQL --------------------------------------------------------------------------------


async def test_a_locked_conversation_is_kept_and_a_send_into_a_deleted_one_finds_none(
    settings: Settings, postgres_url: str
) -> None:
    db, audit = await _open(settings.model_copy(update={"database_url": postgres_url}))
    try:
        async with db.sessionmaker() as session, session.begin():
            held = await add_conversation(session, ANNA, idle=31)
            gone = await add_conversation(session, ANNA, idle=31)
            written = await add_conversation(session, ANNA, idle=31, status="streaming")
            await add_analysis(session, ANNA, idle=31, view_idle=31)
            used = await add_analysis(session, ANNA, idle=31, view_idle=2)

        async with db.sessionmaker() as other, other.begin():
            await other.execute(
                select(Conversation.id).where(Conversation.id == held).with_for_update()
            )
            counts = await _expire((db, audit))
        assert (counts.conversations, counts.analyses, counts.skipped) == (1, 1, 2)
        assert await conversations(db) == {held, written, used}
        assert gone not in await conversations(db)

        # A message sent while its conversation is being deleted waits for the deletion.
        async with db.sessionmaker() as deleting:
            await deleting.begin()
            await deleting.execute(delete(Conversation).where(Conversation.id == held))
            sending = asyncio.create_task(
                prepare_turn(
                    db.sessionmaker,
                    conversation_id=held,
                    owner=ANNA,
                    model="chat-small",
                    content="Noch eine Frage",
                    system=lambda **_kw: "",
                    char_budget=1_000,
                    result_budget=0,
                    send_results=False,
                    data_class="internal",
                )
            )
            await asyncio.sleep(0.3)
            assert not sending.done()
            await deleting.commit()
        with pytest.raises(TurnError) as refused:
            await sending
        assert refused.value.status == 404
    finally:
        await db.dispose()


class _MeanwhileJournal:
    """A journal whose line takes long enough for something else to happen before the step
    deletes."""

    def __init__(self, happening: Callable[[], Any]) -> None:
        self._happening = happening
        self.task: asyncio.Task[Any] | None = None
        self.done_during_the_step = False

    async def record(self, object_ref: str, sub: str, **_kw: Any) -> SimpleNamespace:
        self.task = asyncio.create_task(self._happening())
        await asyncio.sleep(0.5)
        self.done_during_the_step = self.task.done()
        return SimpleNamespace(seq=1)


async def test_a_view_changed_while_its_analysis_is_being_deleted_is_not_reported_saved(
    settings: Settings, postgres_url: str
) -> None:
    db, audit = await _open(settings.model_copy(update={"database_url": postgres_url}))
    try:
        async with db.sessionmaker() as session, session.begin():
            await add_analysis(session, ANNA, idle=31, view_idle=31)
        async with db.sessionmaker() as session:
            analysis_id = await session.scalar(select(Analysis.id))

        async def change_view() -> Any:
            return await patch_analysis(
                analysis_id,
                AnalysisPatch(view=ViewSpec()),
                SimpleNamespace(sub=ANNA),
                SimpleNamespace(db=db),
            )

        journal = _MeanwhileJournal(change_view)
        counts = await retention.expire(db.sessionmaker, days=30, erasure=journal, audit=audit)
        assert counts.analyses == 1
        # The change waits for the deletion and then finds nothing to change.
        assert not journal.done_during_the_step
        assert journal.task is not None
        with pytest.raises(HTTPException) as refused:
            await journal.task
        assert refused.value.status_code == 404
    finally:
        await db.dispose()


async def test_a_file_uploaded_while_a_step_takes_its_lock_keeps_the_conversation(
    settings: Settings, postgres_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, audit = await _open(settings.model_copy(update={"database_url": postgres_url}))
    try:
        async with db.sessionmaker() as session, session.begin():
            conversation_id = await add_conversation(session, ANNA, idle=31)
        idle_since = retention.idle_since

        def slowly(moment: datetime) -> Any:
            # Holds the locking statement open after it has taken its snapshot.
            return (func.pg_sleep(1).is_not(None), *idle_since(moment))

        async def upload() -> None:
            await asyncio.sleep(0.3)
            async with db.sessionmaker() as session, session.begin():
                await session.execute(
                    select(Conversation.id)
                    .where(Conversation.id == conversation_id)
                    .with_for_update()
                )
                session.add(
                    MessageFile(
                        conversation_id=conversation_id,
                        name="neu.txt",
                        media_type="text/plain",
                        size=1,
                        text="n",
                        text_chars=1,
                        data=b"n",
                    )
                )

        before = utcnow() - timedelta(days=30)
        monkeypatch.setattr(retention, "idle_since", slowly)
        counts, _ = await asyncio.gather(
            retention._step(
                db.sessionmaker,
                [conversation_id],
                sub=ANNA,
                before=before,
                by=retention.Deletion("papaia-work", "retention_delete", "retention", "c-1"),
                erasure=None,
                audit=audit,
            ),
            upload(),
        )
        assert (counts.conversations, counts.skipped) == (0, 1)
        assert await conversations(db) == {conversation_id}
    finally:
        await db.dispose()


def test_the_time_of_deletion_counts_from_the_newest_change() -> None:
    old, new = days_ago(10), days_ago(1)
    assert retention.delete_after(30, old, new) == as_utc(new) + timedelta(days=30)
    assert retention.delete_after(0, old) is None
