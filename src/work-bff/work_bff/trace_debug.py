"""Debug of one's own conversations: a release of the traces (`work_bff.tracing`) a person gives
for one conversation or for all of their own. It ends by hand, after 24 hours at most, or with a
change of the trace mode; `off` allows none. Only answers that begin after it was switched on belong
to it.

Each conversation has a number of its own for each time it is switched on, drawn at random. The
person passes it on, and it is the only way from them to the trace, which names nobody. One number
for all conversations of a person would be a pseudonym.

The end is in every span as well. It is therefore drawn for each conversation, up to an hour before
the 24 hours are over: one end for all conversations would show which belong together, and the exact
24 hours would lead to the audit row of the switch.

work-db holds the state; `Tracer.releases` those in effect, for the spans of answers under way.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Coroutine, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff import trace_central, tracing
from work_bff.audit import operation_event
from work_bff.db import TraceDebugOwn, as_utc, new_id
from work_bff.guard import Acting
from work_bff.state import AppState
from work_bff.tracing import Release, Tracer, TurnTrace

logger = logging.getLogger(__name__)

LASTS_SECONDS = 24 * 3600
# The end of each conversation is moved forward by a random part of the first and by the second,
# which leaves room for a receiver whose clock is behind: it takes no end beyond 24 hours.
SPREAD_SECONDS = 3540
RESERVE_SECONDS = 60
# How long a number is kept after the end: as long as the receiver may keep content.
KEPT_SECONDS = 14 * 24 * 3600
WATCH_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class Place:
    """Whose debug, and for which conversation; without one for all of the person's."""

    owner: str
    conversation_id: str | None = None


@dataclass(frozen=True, slots=True)
class _Found:
    """What applies to a place: its own row, and the row of "all" it could still come under."""

    row: TraceDebugOwn | None
    covered: TraceDebugOwn | None


async def _rows(db: AsyncSession, tracer: Tracer, owner: str) -> Sequence[TraceDebugOwn]:
    """The person's rows of this period, newest first, also those that have ended."""
    query = (
        select(TraceDebugOwn)
        .where(TraceDebugOwn.owner == owner, TraceDebugOwn.period == tracer.period)
        .order_by(TraceDebugOwn.started_at.desc())
    )
    return list(await db.scalars(query))


def _stands(tracer: Tracer, row: TraceDebugOwn) -> bool:
    return row.ended_at is None and tracer.standing(row.id) is not None


async def _find(db: AsyncSession, tracer: Tracer, place: Place) -> _Found:
    rows = await _rows(db, tracer, place.owner)
    of_place = [r for r in rows if r.conversation_id == place.conversation_id]
    row = next((r for r in of_place if _stands(tracer, r)), None)
    if place.conversation_id is None:
        return _Found(row, None)
    every = next((r for r in rows if r.conversation_id is None and _stands(tracer, r)), None)
    if every is not None and any(r.all_id == every.id for r in of_place):
        every = None  # it had its turn under "all", or the person took it out
    return _Found(row, every)


def _moment() -> datetime:
    """Now, by the clock the end is measured with: the two are compared (`look`)."""
    return datetime.fromtimestamp(tracing.clock(), UTC)


async def _draw(db: AsyncSession) -> str:
    while True:
        number = f"{secrets.randbelow(10**8):08d}"
        if await db.scalar(select(TraceDebugOwn.id).where(TraceDebugOwn.number == number)) is None:
            return number


def _ends(covered: TraceDebugOwn | None, *, drawn: bool) -> int:
    """The end of a row that begins now, never after that of "all", which no span holds."""
    now = tracing.clock()
    if not drawn:
        return now + LASTS_SECONDS
    latest = now + LASTS_SECONDS - RESERVE_SECONDS
    if covered is not None:
        latest = min(latest, covered.expires_at)
    # In the last second of "all" nothing is left: what begins then has ended already.
    return latest - secrets.randbelow(max(1, min(SPREAD_SECONDS, latest - now)))


def _hold(tracer: Tracer, row: TraceDebugOwn) -> None:
    """Also a row of "all": no answer belongs to it, but whether it stands is asked here alone."""
    number = row.number or ""
    tracer.releases[row.id] = Release(row.id, "own", row.expires_at, "personal", number)


async def _add(
    db: AsyncSession, tracer: Tracer, place: Place, covered: TraceDebugOwn | None
) -> TraceDebugOwn:
    """A new row in the open transaction; one that came up under "all" ends with that."""
    row = TraceDebugOwn(
        id=new_id(),
        owner=place.owner,
        conversation_id=place.conversation_id,
        all_id=covered.id if covered is not None else None,
        number=await _draw(db) if place.conversation_id is not None else None,
        period=tracer.period,
        expires_at=_ends(covered, drawn=place.conversation_id is not None),
    )
    db.add(row)
    return row


async def _record(state: AppState, db: AsyncSession, acting: Acting, place: Place) -> None:
    """The audit row; it does not hold the number."""
    ref = {"type": "setting", "id": "own_debug"}
    if place.conversation_id is not None:
        ref = {"type": "conversation", "id": place.conversation_id}
    event = operation_event(acting.principal, acting.request, object_ref=ref)
    await state.audit.record(db, event)


async def _whole[T](work: Coroutine[Any, Any, T]) -> T:
    """Runs to its end, also when the request is given up: work-db and the process must agree."""
    return await asyncio.shield(asyncio.create_task(work))


async def restore(sessionmaker: async_sessionmaker[AsyncSession], tracer: Tracer) -> None:
    """Puts the stored releases into effect, before the first trace."""
    async with sessionmaker() as db, db.begin():
        await _forget(db)
        query = select(TraceDebugOwn).where(
            TraceDebugOwn.period == tracer.period, TraceDebugOwn.ended_at.is_(None)
        )
        for row in await db.scalars(query):
            _hold(tracer, row)
            if not _stands(tracer, row):
                row.ended_at = _moment()


async def _forget(db: AsyncSession) -> None:
    old = tracing.clock() - KEPT_SECONDS
    await db.execute(delete(TraceDebugOwn).where(TraceDebugOwn.expires_at < old))


async def drop_deleted(state: AppState) -> None:
    """Ends at once the debug of conversations that were just deleted, for an answer still under
    way. What a command of the core deletes beside this process is found by `tidy`, and so is what
    an error keeps from being found here: the deletion itself has succeeded."""
    try:
        async with state.trace_mode_lock, state.db.sessionmaker() as db:
            await _drop_deleted(db, state.tracer)
    except Exception as exc:
        logger.warning("debug of deleted conversations ends later: %s", type(exc).__name__)


async def _drop_deleted(db: AsyncSession, tracer: Tracer) -> None:
    held = {r.id for r in tracer.releases.values() if r.scope == "own"}
    if held:
        kept = await db.scalars(select(TraceDebugOwn.id).where(TraceDebugOwn.id.in_(held)))
        for gone in held - set(kept):
            tracer.releases.pop(gone, None)


async def tidy(state: AppState) -> None:
    """Writes down what has ended by itself, so that it stays ended whatever the clock says later,
    and forgets the old numbers."""
    async with state.trace_mode_lock, state.db.sessionmaker() as db, db.begin():
        query = select(TraceDebugOwn).where(TraceDebugOwn.ended_at.is_(None))
        for row in await db.scalars(query):
            if not _stands(state.tracer, row):
                row.ended_at = _moment()
        await _forget(db)
        await _drop_deleted(db, state.tracer)


async def watch(state: AppState) -> None:
    """A loop of its own, because that of `retention` runs only with a retention period and once a
    day. Without a receiver it goes on only until the last number is forgotten."""

    async def once() -> bool:
        if not state.settings.traces_url:
            async with state.db.sessionmaker() as db:
                if await db.scalar(select(TraceDebugOwn.id).limit(1)) is None:
                    return False
        await tidy(state)
        return True

    await tracing.repeat(once, WATCH_SECONDS, "debug of own conversations")


async def start(state: AppState, place: Place) -> TurnTrace:
    """The trace of a new answer, under the debug that applies to its conversation: the person's
    own goes before that of all, because only its traces hold the number they pass on."""
    tracer = state.tracer
    trace = tracer.start()
    if trace.tracer is None:
        return trace
    try:
        trace.debug_id = await _applying(state, place)
    except Exception as exc:
        # An answer never waits for the telemetry or fails with it: it is measured without debug.
        logger.warning("an answer goes without debug: %s", type(exc).__name__)
    return trace


async def _applying(state: AppState, place: Place) -> str:
    """The id of the release for a new answer; empty for none."""
    tracer = state.tracer
    async with state.db.sessionmaker() as db:
        found = await _find(db, tracer, place)
    row = found.row
    if row is None and found.covered is not None:
        row = await _whole(_first_answer(state, place))
    release = row or trace_central.standing(tracer)
    return release.id if release is not None else ""


async def _first_answer(state: AppState, place: Place) -> TraceDebugOwn | None:
    """The row of a conversation that comes up under "all"."""
    async with state.trace_mode_lock:
        async with state.db.sessionmaker() as db, db.begin():
            found = await _find(db, state.tracer, place)
            row = found.row
            if row is None and found.covered is not None:
                row = await _add(db, state.tracer, place, found.covered)
        if row is not None:
            _hold(state.tracer, row)
        return row


async def switch_on(state: AppState, place: Place, acting: Acting) -> None:
    """Leaves debug that is on as it is: neither its end nor its number changes."""
    await _whole(_switch_on(state, place, acting))


async def _switch_on(state: AppState, place: Place, acting: Acting) -> None:
    tracer = state.tracer
    async with state.trace_mode_lock:
        if not tracer.records(tracer.period):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="traces_off")
        async with state.db.sessionmaker() as db, db.begin():
            found = await _find(db, tracer, place)
            if found.row is not None:
                return
            await _forget(db)
            row = await _add(db, tracer, place, found.covered)
            await _record(state, db, acting, place)
        _hold(tracer, row)


async def switch_off(state: AppState, place: Place, acting: Acting) -> None:
    """Ends it at once, also for answers under way. Without a conversation it ends all debug of
    the person's; a conversation is taken out of "all", which goes on for the others."""
    await _whole(_switch_off(state, place, acting))


async def _switch_off(state: AppState, place: Place, acting: Acting) -> None:
    tracer = state.tracer
    async with state.trace_mode_lock:
        ended: list[TraceDebugOwn] = []
        async with state.db.sessionmaker() as db, db.begin():
            rows = await _rows(db, tracer, place.owner)
            every = place.conversation_id is None
            ended = [
                row
                for row in rows
                if _stands(tracer, row) and (every or row.conversation_id == place.conversation_id)
            ]
            covered = (await _find(db, tracer, place)).covered
            if covered is not None:
                # Taken out of "all" as well, which would otherwise take it up again.
                row = await _add(db, tracer, place, covered)
                row.number = None
                ended.append(row)
            for row in ended:
                row.ended_at = _moment()
            if ended:
                await _record(state, db, acting, place)
        for row in ended:
            tracer.releases.pop(row.id, None)


Ended = Literal["expired", "off"]


@dataclass(frozen=True, slots=True)
class State:
    """What the person sees: `expires_at` while it is on, else why it ended, if it ever was on; and
    the number, which stays readable after the end."""

    available: bool
    expires_at: int | None
    number: str | None
    ended: Ended | None


async def look(state: AppState, place: Place) -> State:
    tracer = state.tracer
    async with state.db.sessionmaker() as db:
        found = await _find(db, tracer, place)
        on = found.row or found.covered
        number = found.row.number if found.row is not None else None
        ended = None
        if on is None:
            query = (
                select(TraceDebugOwn)
                .where(
                    TraceDebugOwn.owner == place.owner,
                    TraceDebugOwn.conversation_id == place.conversation_id,
                )
                .order_by(TraceDebugOwn.started_at.desc())
            )
            rows = list(await db.scalars(query))
            number = next((row.number for row in rows if row.number is not None), None)
            ended = _why(rows[0]) if rows else None
    available = tracer.records(tracer.period)
    return State(available, on.expires_at if on is not None else None, number, ended)


def _why(row: TraceDebugOwn) -> Ended:
    """`off`: by the person, or with the mode of the installation."""
    over = as_utc(row.ended_at).timestamp() if row.ended_at is not None else tracing.clock()
    return "expired" if over >= row.expires_at else "off"
