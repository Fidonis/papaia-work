"""The erasure journal of the workplace on the kit's `papaia_kit.erasure`.

One `ErasureJournal` of the module `papaia-work` writes a line per deletion of a person's data
before the deletion commits; the deletion stores the line's `seq` as work-db's applied seq in
its own transaction. A `StartGate` compares the two: while work-db is behind the journal (a
restored database), work-bff refuses every request but `/healthz` until the core has replayed
the journal (`erasure-replay`, `POST /internal/lifecycle`).

The kit is synchronous and locks the journal with `fcntl` (Linux): its calls run in threads of
their own, and what it calls back (applied seq, the replay of one entry, audit rows) runs on the
event loop through `asyncio.run_coroutine_threadsafe`. Its audit rows go into work-db's audit
outbox in a transaction of their own, as they are written whether or not the deletion
commits.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar

from papaia_kit.erasure import (
    ErasureJournal,
    ErasureKey,
    JournalEntry,
    Kind,
    LifecycleHandler,
    ReplayTrigger,
    StartGate,
    erasure_replayed_event,
    replay,
)
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff import trace_mode
from work_bff.audit import WRITER, WorkAudit
from work_bff.config import Settings
from work_bff.db import MeReceipt, MeRequest, WebSession
from work_bff.erasure import applied, person
from work_bff.erasure.person import MODULE, Erased

logger = logging.getLogger(__name__)

T = TypeVar("T")

# A deletion of the person themself (papaia Me, the workplace) and the erasure of a person.
REASON = "user_request"
PERSON_REASON = "art17"
# Seconds a callback of the kit waits for the event loop.
_BRIDGE_TIMEOUT = 300.0


class WorkErasure:
    """The journal, its start gate and the lifecycle actions of papaia-work."""

    def __init__(
        self,
        settings: Settings,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        audit: WorkAudit,
        forget: Callable[[list[str]], None] | None = None,
        stop_traces: Callable[[], Awaitable[None]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._db = sessionmaker
        self._audit = audit
        # Drops what the mail module keeps in memory for removed mailboxes.
        self._forget = forget
        # Takes the traces of the running process off after a restore.
        self._stop_traces = stop_traces
        self._receiver = bool(settings.traces_url)
        self._loop: asyncio.AbstractEventLoop | None = None
        # subject_ref -> sub of the subjects in work-db, for the entries of one replay.
        self._subjects: dict[str, str] | None = None
        self.key = ErasureKey.from_file(Path(settings.erasure_key_file))
        self.journal = ErasureJournal(
            MODULE,
            key=self.key,
            target_dir=Path(settings.erasure_target_dir),
            local_dir=Path(settings.erasure_local_dir),
            mirror_dir=Path(settings.erasure_mirror_dir) if settings.erasure_mirror_dir else None,
            audit=self._sink,
            writer=WRITER,
            clock=clock,
        )
        self.gate = StartGate(self.journal, self._applied_seq, audit=self._sink, writer=WRITER)
        self.lifecycle = LifecycleHandler(
            journal=self.journal,
            gate=self.gate,
            applied_seq=self._applied_seq,
            apply_entry=self._apply,
            audit=self._sink,
            writer=WRITER,
            post_restore=self._post_restore,
        )

    # --- the bridge between the kit's threads and the event loop -----------------------------

    def _call(self, coro: Coroutine[Any, Any, T]) -> T:
        loop = self._loop
        if loop is None:
            coro.close()
            raise RuntimeError("the erasure journal is not open")
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            coro.close()
            raise RuntimeError("a callback of the journal ran on the event loop")
        return asyncio.run_coroutine_threadsafe(coro, loop).result(_BRIDGE_TIMEOUT)

    def _sink(self, row: dict[str, object]) -> None:
        self._call(self._audit.record_alone(row, self._db))

    def _applied_seq(self) -> int:
        return self._call(self.applied_seq())

    def _apply(self, entry: JournalEntry) -> None:
        removed = self._call(self._apply_entry(entry))
        if removed and self._forget is not None:
            self._forget(removed)

    def _post_restore(self) -> Mapping[str, int]:
        return self._call(self.post_restore())

    # --- start ---------------------------------------------------------------------------------

    async def bind(self) -> None:
        """Bind the kit's callbacks to the running loop and create the row of the applied seq."""
        self._loop = asyncio.get_running_loop()
        async with self._db() as db, db.begin():
            await applied.ensure_state(db)

    async def open(self) -> None:
        """Start of the service: bind, check the gate once and, where work-db is level with the
        journal, take over receipts of 0.1.0."""
        await self.bind()
        check = await asyncio.to_thread(self.gate.check)
        if check.ready:
            await self.migrate_receipts()
        else:
            logger.warning(
                "erasure journal: work-db is %s (applied seq %s, journal seq %s); requests are "
                "refused until the core replays the journal",
                check.state.value,
                check.applied_seq,
                check.journal_seq,
            )

    async def watch(self, stop: asyncio.Event, interval: float = 60.0) -> None:
        """Check the gate again whenever it asks for it, until `stop` is set."""
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                pass
            if stop.is_set():
                return
            try:
                await asyncio.to_thread(self.gate.check_if_due)
            except Exception:
                logger.exception("erasure journal: the start gate could not be checked")

    # --- writing -------------------------------------------------------------------------------

    async def record(
        self,
        object_ref: str,
        sub: str,
        *,
        correlation_id: object,
        kind: Kind = Kind.ERASE,
        reason: str = REASON,
    ) -> JournalEntry:
        """Write the line of a deletion. Call it before the deletion's transaction and store the
        entry's `seq` there with `applied.store_applied`; if it raises, nothing is deleted."""
        return await asyncio.to_thread(
            self.journal.record,
            kind,
            object_ref=object_ref,
            sub=sub,
            reason=reason,
            correlation_id=correlation_id,
        )

    async def applied_seq(self) -> int:
        async with self._db() as db:
            return await applied.applied_seq(db)

    # --- replay --------------------------------------------------------------------------------

    async def _subject_of(self, db: AsyncSession, subject_ref: str) -> str | None:
        if self._subjects is None:
            self._subjects = {self.key.subject_ref(sub): sub for sub in await person.subjects(db)}
        return self._subjects.get(subject_ref)

    async def _apply_entry(self, entry: JournalEntry) -> list[str]:
        """Apply one entry and store its seq in one transaction; idempotent. Returns the ids of
        mailboxes it removed."""
        async with self._db() as db, db.begin():
            sub = await self._subject_of(db, entry.subject_ref)
            erased = Erased()
            if sub is not None:
                erased = await person.apply_ref(db, entry.kind.value, entry.object_ref, sub)
            else:
                # Nothing of the person is left; the reference must still be one of ours.
                person.parse_ref(entry.object_ref)
            await applied.store_applied(db, entry.seq)
        return erased.mail_account_ids

    async def replay(
        self,
        trigger: ReplayTrigger,
        *,
        correlation_id: str,
        service_account: str | None = None,
    ) -> dict[str, object]:
        """`erasure-replay` as a command of the core: apply the journal, write and return the
        row `erasure_replayed`."""
        read = await asyncio.to_thread(self.journal.entries, correlation_id=correlation_id)
        applied = await self.applied_seq()
        self._subjects = None
        try:
            result = await asyncio.to_thread(
                replay, read.entries, applied_seq=applied, handler=self._apply, trigger=trigger
            )
        finally:
            self._subjects = None
        if not read.provisional:
            await asyncio.to_thread(
                self.journal.acknowledge_renumbering, correlation_id=correlation_id
            )
        row = erasure_replayed_event(
            result,
            module=MODULE,
            writer=WRITER,
            correlation_id=correlation_id,
            service_account=service_account,
        )
        await self._audit.record_alone(row, self._db)
        await asyncio.to_thread(self.gate.check)
        return row

    def handle_lifecycle(
        self, body: bytes, *, caller: str | None, correlation_id: str | None
    ) -> tuple[int, dict[str, Any], dict[str, str]]:
        """`POST /internal/lifecycle` (called from the listener's thread)."""
        self._subjects = None
        try:
            answer = self.lifecycle.handle(body, caller=caller, correlation_id=correlation_id)
        finally:
            self._subjects = None
        return answer.status, dict(answer.body), dict(answer.headers or {})

    async def post_restore(self) -> dict[str, int]:
        try:
            return await post_restore(self._db, receiver=self._receiver)
        finally:
            if self._stop_traces is not None:
                await self._stop_traces()

    # --- the erasure of a person ---------------------------------------------------------------

    async def erase_person(self, sub: str, *, correlation_id: str) -> tuple[Erased, JournalEntry]:
        """Journal and delete every row of the person (`person-erase`)."""
        entry = await self.record(
            person_ref(correlation_id),
            sub,
            correlation_id=correlation_id,
            kind=Kind.ERASE_SUBJECT,
            reason=PERSON_REASON,
        )
        async with self._db() as db, db.begin():
            erased = await person.erase_person(db, sub)
            await applied.store_applied(db, entry.seq)
        if erased.mail_account_ids and self._forget is not None:
            self._forget(erased.mail_account_ids)
        return erased, entry

    # --- receipts of version 0.1.0 -------------------------------------------------------------

    async def migrate_receipts(self) -> int:
        """Move the deletion receipts kept in work-db into the journal: one entry each, written
        before the receipt's row goes in the transaction that stores its seq. An interrupted
        run leaves work-db a line behind and goes on at the start after the replay; an entry
        written twice deletes nothing more. Never while work-db is behind the journal: the new
        line's seq would mark it as replayed."""
        async with self._db() as db:
            receipts = list(
                await db.scalars(
                    select(MeReceipt).order_by(MeReceipt.created_at, MeReceipt.receipt_id)
                )
            )
        moved = 0
        for receipt in receipts:
            ref = person.receipt_ref(receipt)
            if ref is None:
                logger.warning("erasure journal: a receipt of an unknown form stays in work-db")
                continue
            entry = await self.record(ref, receipt.sub, correlation_id=None)
            async with self._db() as db, db.begin():
                await db.execute(
                    delete(MeReceipt).where(MeReceipt.receipt_id == receipt.receipt_id)
                )
                await applied.store_applied(db, entry.seq)
            moved += 1
        if moved:
            logger.info("erasure journal: %d deletion receipts moved from work-db", moved)
        return moved


async def post_restore(
    sessionmaker: async_sessionmaker[AsyncSession], *, receiver: bool
) -> dict[str, int]:
    """After a restore every sign-in session of the backup ends (a session ended since would
    otherwise be valid again), and so do the stored answers to papaia Me. Then the traces go off
    (`trace_mode.after_restore`); should that fail, the sessions have ended all the same, and the
    step fails, so that the core repeats it before the workplace comes up."""
    async with sessionmaker() as db, db.begin():
        sessions = await db.scalar(select(func.count()).select_from(WebSession))
        await db.execute(delete(WebSession))
        await db.execute(delete(MeRequest))
    try:
        await trace_mode.after_restore(sessionmaker, receiver)
    except Exception:
        logger.error("after a restore: %d sessions ended, but debug did not", sessions or 0)
        raise
    return {"sessions": int(sessions or 0)}


def person_ref(correlation_id: str) -> str:
    """The object reference of the erasure of a person: its request's correlation id."""
    try:
        return person.person_ref(correlation_id)
    except ValueError:
        return person.person_ref(str(uuid.uuid4()))
