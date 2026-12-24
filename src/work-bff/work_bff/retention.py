"""Conversations deleted by their age: the retention period of the organisation
(`WORK_RETENTION_DAYS`) and the history of one account (`papaia-work-bff history-clear`).

The period takes every conversation, those of analyses (with the analysis) and mailboxes
included. Clearing an account takes its conversations, also those beside its mailboxes, and no
analysis: those are a category of their own, which the person deletes by itself.

The last activity of a conversation is its last change (a message, an answer, a new name or
model); for the conversation of an analysis also the analysis's last change (its view), and a
file that waits to be sent counts from its upload. Opening and reading is no activity. There is
one period for everything and no exemption a person could set: the organisation has to be able
to keep the period it states.

Both delete in steps of at most `GROUP_SIZE` conversations of one person, each in a transaction
of its own with its journal line, the applied seq and one audit row with a count; messages,
files, tool results and search entries go with their conversation. A step leaves out a
conversation whose answer is being written (a message `streaming`), which the server's process
and a command beside it both see.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from papaia_kit.correlation import new_correlation_id
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from work_bff.audit import WRITER, WorkAudit, service_deletion_event
from work_bff.db import Analysis, Conversation, Message, MessageFile, MessageTool, as_utc, utcnow
from work_bff.erasure import journaled
from work_bff.erasure.applied import store_applied
from work_bff.erasure.person import GROUP_SIZE, OWN_CONVERSATIONS, conversations_ref

if TYPE_CHECKING:
    # The journal imports the kit's erasure journal, which needs Linux.
    from work_bff.erasure.journal import WorkErasure

logger = logging.getLogger(__name__)

# The first run after a start, then one a day; a failed run is tried again sooner.
FIRST_RUN_SECONDS = 60.0
RUN_SECONDS = 24 * 3600.0
RETRY_SECONDS = 3600.0
# Pause between two steps at least; a slow step is followed by a pause of its own length, so
# the deletions of people get the journal in between.
STEP_PAUSE_SECONDS = 0.05
# Conversations counted by one statement of the preview.
_COUNT_CHUNK = 500


@dataclass(frozen=True, slots=True)
class Deletion:
    """Who deletes, for the journal line and the audit row."""

    account: str
    operation: str
    reason: str
    correlation_id: str


@dataclass(slots=True)
class Counts:
    """What goes, or went: `conversations` without those of analyses, which `analyses` counts.
    `skipped`: kept because in use, for example an answer is being written."""

    conversations: int = 0
    analyses: int = 0
    messages: int = 0
    files: int = 0
    tool_calls: int = 0
    skipped: int = 0

    def add(self, other: Counts) -> None:
        for name, value in asdict(other).items():
            setattr(self, name, getattr(self, name) + value)


def delete_after(days: int, *changes: datetime) -> datetime | None:
    """From when the retention period removes what last changed at `changes`; None: never."""
    if days <= 0:
        return None
    return max(as_utc(change) for change in changes) + timedelta(days=days)


def idle_since(moment: datetime) -> tuple[ColumnElement[bool], ...]:
    """The conversations without activity since `moment`."""
    return (
        Conversation.updated_at < moment,
        Conversation.id.not_in(
            select(Analysis.conversation_id).where(Analysis.updated_at >= moment)
        ),
        Conversation.id.not_in(
            select(MessageFile.conversation_id).where(
                MessageFile.message_id.is_(None), MessageFile.created_at >= moment
            )
        ),
    )


def _chunks(ids: Sequence[str], size: int) -> Iterator[Sequence[str]]:
    for start in range(0, len(ids), size):
        yield ids[start : start + size]


async def _idle_ids(db: AsyncSession, sub: str, before: datetime, *, analyses: bool) -> list[str]:
    """The person's idle conversations; with `analyses` also those of analyses."""
    query = (
        select(Conversation.id)
        .where(Conversation.owner == sub, *idle_since(before))
        .order_by(Conversation.updated_at, Conversation.id)
    )
    if not analyses:
        query = query.where(OWN_CONVERSATIONS)
    return list(await db.scalars(query))


async def _being_written(db: AsyncSession, ids: Sequence[str]) -> set[str]:
    query = select(Message.conversation_id).where(
        Message.conversation_id.in_(ids), Message.status == "streaming"
    )
    return set(await db.scalars(query))


async def _count(db: AsyncSession, ids: Sequence[str]) -> Counts:
    """What the deletion of these conversations removes."""
    if not ids:
        return Counts()
    analyses = await db.scalar(
        select(func.count()).select_from(Analysis).where(Analysis.conversation_id.in_(ids))
    )
    messages = await db.scalar(
        select(func.count()).select_from(Message).where(Message.conversation_id.in_(ids))
    )
    files = await db.scalar(
        select(func.count()).select_from(MessageFile).where(MessageFile.conversation_id.in_(ids))
    )
    tool_calls = await db.scalar(
        select(func.count())
        .select_from(MessageTool)
        .join(Message, Message.id == MessageTool.message_id)
        .where(Message.conversation_id.in_(ids))
    )
    return Counts(
        conversations=len(ids) - int(analyses or 0),
        analyses=int(analyses or 0),
        messages=int(messages or 0),
        files=int(files or 0),
        tool_calls=int(tool_calls or 0),
    )


async def preview(
    sessionmaker: async_sessionmaker[AsyncSession], *, sub: str, before: datetime, analyses: bool
) -> Counts:
    """What `delete_idle` would remove now; nothing is changed."""
    total = Counts()
    async with sessionmaker() as db:
        ids = await _idle_ids(db, sub, before, analyses=analyses)
        for chunk in _chunks(ids, _COUNT_CHUNK):
            writing = await _being_written(db, chunk)
            part = await _count(db, [i for i in chunk if i not in writing])
            part.skipped = len(writing)
            total.add(part)
    return total


async def _step(
    sessionmaker: async_sessionmaker[AsyncSession],
    chunk: Sequence[str],
    *,
    sub: str,
    before: datetime,
    by: Deletion,
    erasure: WorkErasure | None,
    audit: WorkAudit,
) -> Counts:
    """Delete the conversations of `chunk` that are still idle and not being written."""
    async with sessionmaker() as db, db.begin():
        of_chunk = (Conversation.id.in_(chunk), Conversation.owner == sub)
        # Locked before the journal line: what the line names is what goes. A new message
        # waits for the lock and then finds no conversation (`engine/turns.py`).
        locked = list(
            await db.scalars(
                select(Conversation.id)
                .where(*of_chunk, *idle_since(before))
                .with_for_update(skip_locked=True)
            )
        )
        # Statements of their own: they see what was committed until the lock was held, an
        # answer that started and also what leaves the locked row as it is (an upload, a view),
        # which PostgreSQL does not look at again for the locking statement.
        idle = list(
            await db.scalars(
                select(Conversation.id).where(Conversation.id.in_(locked), *idle_since(before))
            )
        )
        writing = await _being_written(db, locked)
        ids = sorted(i for i in idle if i not in writing)
        present = await db.scalar(select(func.count()).select_from(Conversation).where(*of_chunk))
        counts = await _count(db, ids)
        counts.skipped = int(present or 0) - len(ids)
        if not ids:
            return counts
        journal_seq = await journaled(
            erasure,
            conversations_ref(ids),
            sub,
            correlation_id=by.correlation_id,
            reason=by.reason,
        )
        await db.execute(delete(Conversation).where(Conversation.id.in_(ids)))
        await store_applied(db, journal_seq)
        event = service_deletion_event(
            by.account,
            operation=by.operation,
            correlation_id=by.correlation_id,
            person=sub,
            count=len(ids),
        )
        await audit.record(db, event)
    return counts


async def delete_idle(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    sub: str,
    before: datetime,
    analyses: bool,
    by: Deletion,
    erasure: WorkErasure | None,
    audit: WorkAudit,
    may_go_on: Callable[[], bool] = lambda: True,
) -> Counts:
    """Delete the person's conversations without activity since `before`, in steps; with
    `analyses` also analyses as old. `may_go_on` is asked before each step; once it says no,
    the rest stays."""
    async with sessionmaker() as db:
        ids = await _idle_ids(db, sub, before, analyses=analyses)
    total = Counts()
    for chunk in _chunks(ids, GROUP_SIZE):
        if not may_go_on():
            break
        began = time.monotonic()
        total.add(
            await _step(
                sessionmaker,
                chunk,
                sub=sub,
                before=before,
                by=by,
                erasure=erasure,
                audit=audit,
            )
        )
        await asyncio.sleep(max(STEP_PAUSE_SECONDS, time.monotonic() - began))
    return total


async def expire(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    days: int,
    erasure: WorkErasure | None,
    audit: WorkAudit,
    may_go_on: Callable[[], bool] = lambda: True,
) -> Counts:
    """One run of the retention period over every account."""
    total = Counts()
    if days <= 0:
        return total
    before = utcnow() - timedelta(days=days)
    async with sessionmaker() as db:
        owners = list(
            await db.scalars(select(Conversation.owner).where(*idle_since(before)).distinct())
        )
    by = Deletion(WRITER, "retention_delete", "retention", new_correlation_id())
    for sub in owners:
        if not may_go_on():
            break
        total.add(
            await delete_idle(
                sessionmaker,
                sub=sub,
                before=before,
                analyses=True,
                by=by,
                erasure=erasure,
                audit=audit,
                may_go_on=may_go_on,
            )
        )
    return total


async def watch(run: Callable[[], Awaitable[Counts]], stop: asyncio.Event) -> None:
    """`run` shortly after the start and then once a day, until `stop` is set."""
    wait = FIRST_RUN_SECONDS
    while True:
        try:
            await asyncio.wait_for(stop.wait(), timeout=wait)
            return
        except TimeoutError:
            pass
        wait = RUN_SECONDS
        try:
            counts = await run()
        except Exception:
            logger.exception("retention: the run failed and is tried again")
            wait = RETRY_SECONDS
            continue
        if counts.conversations or counts.analyses:
            logger.info(
                "retention: %d conversations and %d analyses deleted",
                counts.conversations,
                counts.analyses,
            )
