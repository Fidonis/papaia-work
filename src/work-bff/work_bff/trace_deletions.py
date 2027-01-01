"""Deletes traces at the receiver of the telemetry add-on (trace contract, version 1), and takes a
conversation out of debug of all.

**What is to be deleted** stands in `conversation_traces`: a row for each trace, written with its
answer. When the conversation goes, the database itself empties `conversation_id`, in the same
transaction and whoever deletes it: the person, the erasure of a person, the retention period, the
mail module or a command of the core. So no id is lost, and a deletion in the workplace neither
waits for the receiver nor fails with it. Nothing of such a trace leaves any more, neither spans
nor a rating (`wanted`), also of an answer that is still being written.

**Two times.** As the contract wants it, each deletion is sent until the answer is 200, and some
minutes later once more in the same way, for a receiver that was killed while a batch was on its
way. Only then the row goes. The step stands in work-db and outlives a restart.

**The mode** of the traces does not matter here: what was sent before `off` is still deleted.
Without a receiver, or without the secret for deletions, the rows wait.

**Taken out** (`exclude`): a conversation stays out of debug of all for good. What was recorded of
it is deleted, and from then on its content is replaced (`excluded`). It cannot be taken back,
because later answers would show the history again. Debug of one's own ends for it too, and "all"
does not cover it any more (`trace_debug._find`): the person can only switch it on again for this
very conversation, and then nothing from before shows.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Collection
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff import tracing
from work_bff.audit import operation_event
from work_bff.db import Conversation, ConversationTrace, Message, TraceDebugOwn
from work_bff.tracing import USER, SecretError, Tracer, open_client, read_secret

if TYPE_CHECKING:
    from work_bff.guard import Acting
    from work_bff.state import AppState

logger = logging.getLogger(__name__)

# Trace ids in one message, by the contract.
MAX_IDS = 1000
# Seconds until the second time, and that one request may take: the receiver waits for what is on
# its way.
SECOND_AFTER = 300
DELETE_SECONDS = 90.0
# Seconds between two looks for conversations that other processes deleted, and until a receiver
# that is away is asked again; that pause doubles up to the longest.
LOOK_SECONDS = 30.0
FIRST_PAUSE = 1.0
LONGEST_PAUSE = 300.0
# A deletion that fails goes behind the others. After so many times smaller and smaller parts of it
# are sent, so that one trace the receiver cannot delete does not hold up the others.
WHOLE_TRIES = 3
# Failures in a row before the receiver gets a pause, and from how many times on the log counts a
# trace as one that cannot be deleted. It is tried on all the same, and never forgotten.
MAX_FAILED = 3
STUCK_TRIES = 12
# Answers that concern the module and not these traces: sign-in refused, no such service.
_REFUSED = frozenset({401, 403, 404})

Sessions = async_sessionmaker[AsyncSession]


async def wanted(sessionmaker: Sessions, trace_ids: Collection[str]) -> set[str]:
    """Those of the traces that belong to a conversation that exists, and were not taken back."""
    async with sessionmaker() as db:
        query = select(ConversationTrace.trace_id).where(
            ConversationTrace.trace_id.in_(trace_ids),
            ConversationTrace.conversation_id.is_not(None),
        )
        return set(await db.scalars(query))


async def count_open(sessionmaker: Sessions) -> int:
    """The traces that are still to be deleted, also for the second time."""
    async with sessionmaker() as db:
        query = select(func.count()).select_from(ConversationTrace)
        return int(await db.scalar(query.where(ConversationTrace.conversation_id.is_(None))) or 0)


class DeletionSender:
    """Sends the deletions of work-db one after the other."""

    def __init__(
        self,
        sessionmaker: Sessions,
        url: str,
        secret_file: str,
        *,
        ca_file: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._url = f"{url.rstrip('/')}/v1/deletions"
        self._secret_file = Path(secret_file)
        self._http = open_client(ca_file, transport)
        self._new = asyncio.Event()
        self._sending = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._down = False
        self._stuck = 0

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    def wake(self) -> None:
        """There is something to delete; otherwise it is found within `LOOK_SECONDS`."""
        self._new.set()

    def resting(self) -> bool:
        """The secret cannot be used: nothing is sent."""
        try:
            read_secret(self._secret_file)
        except SecretError:
            return True
        return False

    async def _run(self) -> None:
        pause = FIRST_PAUSE
        while True:
            self._new.clear()
            try:
                taken = await self.flush()
            except Exception as exc:
                logger.warning("deletions of traces wait for work-db: %s", type(exc).__name__)
                taken = False
            if taken:
                pause = FIRST_PAUSE
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(LOOK_SECONDS if taken else pause):
                    await self._new.wait()
            if not taken:
                pause = min(pause * 2, LONGEST_PAUSE)

    async def flush(self) -> bool:
        """Sends what is due; False once the receiver needs a pause."""
        async with self._sending:
            in_a_row = 0
            while batch := await self._due():
                step, tries, trace_ids = batch
                problem, whole = await self._send(trace_ids)
                if not whole:
                    await self._note(step, tries, trace_ids, done=not problem)
                in_a_row = in_a_row + 1 if problem else 0
                if whole or in_a_row >= MAX_FAILED:
                    if not self._down:
                        # Once per outage, and never which traces.
                        logger.warning("traces are not deleted at the receiver: %s", problem)
                    self._down = True
                    return False
                if self._down and not problem:
                    self._down = False
                    logger.info("traces are deleted at the receiver again")
            await self._count_stuck()
        return True

    async def _count_stuck(self) -> None:
        """Says how many traces fail again and again, whenever that number changes."""
        row = ConversationTrace
        async with self._sessionmaker() as db:
            query = select(func.count()).select_from(row)
            stuck = int(await db.scalar(query.where(row.tries >= STUCK_TRIES)) or 0)
        if stuck and stuck != self._stuck:
            logger.error("%d traces cannot be deleted at the receiver; they are tried on", stuck)
        self._stuck = stuck

    async def _due(self) -> tuple[int, int, list[str]] | None:
        """The next message: traces at the same step that were pending equally often."""
        row = ConversationTrace
        due = (row.conversation_id.is_(None), row.due_at <= tracing.clock())
        async with self._sessionmaker() as db:
            first = (
                await db.execute(
                    select(row.step, row.tries).where(*due).order_by(row.tries, row.due_at).limit(1)
                )
            ).first()
            if first is None:
                return None
            step, tries = first
            size = max(1, MAX_IDS >> max(0, tries - WHOLE_TRIES + 1))
            query = select(row.trace_id).where(*due, row.step == step, row.tries == tries)
            found = await db.scalars(query.order_by(row.due_at, row.trace_id).limit(size))
            return step, tries, list(found)

    async def _note(self, step: int, tries: int, trace_ids: list[str], *, done: bool) -> None:
        row = ConversationTrace
        these = (row.trace_id.in_(trace_ids), row.step == step)
        now = tracing.clock()
        async with self._sessionmaker() as db, db.begin():
            if not done:
                later = now + int(min(FIRST_PAUSE * 2 ** min(tries, 10), LONGEST_PAUSE))
                await db.execute(update(row).where(*these).values(tries=tries + 1, due_at=later))
            elif step == 1:
                again = now + SECOND_AFTER
                await db.execute(update(row).where(*these).values(step=2, tries=0, due_at=again))
            else:
                await db.execute(delete(row).where(*these))

    async def _send(self, trace_ids: list[str]) -> tuple[str, bool]:
        """Why the traces are not deleted, empty once they are, and whether that concerns the
        receiver as a whole. Anything else may be due to one of these traces, also that it takes
        too long or breaks off. The answer's body is not read."""
        try:
            auth = httpx.BasicAuth(USER, read_secret(self._secret_file))
            async with asyncio.timeout(DELETE_SECONDS):
                async with self._http.stream(
                    "POST",
                    self._url,
                    json={"trace_ids": trace_ids},
                    auth=auth,
                    timeout=DELETE_SECONDS,
                ) as response:
                    code = response.status_code
                    # 200 alone says that they are gone.
                    return ("", False) if code == 200 else (f"status {code}", code in _REFUSED)
        except SecretError:
            return "WORK_DELETIONS_SECRET_FILE cannot be used", True
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            return type(exc).__name__, True
        except Exception as exc:
            return type(exc).__name__, False

    async def aclose(self) -> None:
        """Waits for nothing: what is not done stands in work-db."""
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        await self._http.aclose()


async def open_deletions(
    sessionmaker: Sessions,
    tracer: Tracer,
    url: str,
    ca_file: str | None,
    secret_file: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> DeletionSender | None:
    """The sender of the settings. Without traces or without the secret there is none; traces that
    are still to be deleted then stay in work-db, and the log says so."""
    if tracer.sender is None or not secret_file:
        left = await count_open(sessionmaker)
        if left:
            logger.error(
                "%d traces are still to be deleted at the receiver: they wait until "
                "WORK_TRACES_URL and WORK_DELETIONS_SECRET_FILE can be used",
                left,
            )
        elif tracer.sender is not None:
            logger.warning("traces cannot be deleted: WORK_DELETIONS_SECRET_FILE is not set")
        return None
    sender = DeletionSender(sessionmaker, url, secret_file, ca_file=ca_file, transport=transport)
    sender.start()
    return sender


# --- taking a conversation out of debug of all ---------------------------------------------------


def can_exclude(state: AppState) -> bool:
    """People may, and what was recorded can be deleted: nobody is promised that while the secret
    for it cannot be used."""
    deletions = state.deletions
    return state.tracer.exclusion and deletions is not None and not deletions.resting()


async def exclude(state: AppState, acting: Acting, conversation_id: str) -> None:
    """Takes the conversation out of debug of all. Runs to its end, also when the request is given
    up; the deletion itself goes on in the background."""
    await asyncio.shield(asyncio.create_task(_exclude(state, acting, conversation_id)))


async def _exclude(state: AppState, acting: Acting, conversation_id: str) -> None:
    async with state.trace_mode_lock:
        ended = await _take_out(state, acting, conversation_id)
        for release_id in ended:
            state.tracer.releases.pop(release_id, None)
        await state.tracer.recheck()
    if state.deletions is not None:
        state.deletions.wake()


async def _take_out(state: AppState, acting: Acting, conversation_id: str) -> list[str]:
    """Stores it with all that follows; returns the releases of one's own that ended with it."""
    async with state.db.sessionmaker() as db, db.begin():
        taken = await db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id, Conversation.debug_excluded.is_(False))
            .values(debug_excluded=True)
            .returning(Conversation.id)
        )
        first = taken.scalar_one_or_none() is not None
        own = await db.scalars(
            update(TraceDebugOwn)
            .where(
                TraceDebugOwn.conversation_id == conversation_id,
                TraceDebugOwn.ended_at.is_(None),
            )
            .values(ended_at=tracing.moment())
            .returning(TraceDebugOwn.id)
        )
        ended = list(own)
        # Each time, whatever was recorded since and however debug of one's own ended.
        gone = await db.scalars(
            update(ConversationTrace)
            .where(ConversationTrace.conversation_id == conversation_id)
            .values(conversation_id=None)
            .returning(ConversationTrace.trace_id)
        )
        if not first and not ended and not list(gone):
            return []
        # An answer that waits for a decision does not go on with a deleted trace, and none of the
        # others is rated any more.
        await db.execute(
            update(Message)
            .where(Message.conversation_id == conversation_id, Message.trace_id.is_not(None))
            .values(trace_id=None, trace_span_id=None, trace_started_ns=None, trace_period=None)
        )
        ref = {"type": "conversation", "id": conversation_id}
        await state.audit.record(
            db, operation_event(acting.principal, acting.request, object_ref=ref)
        )
    return ended
