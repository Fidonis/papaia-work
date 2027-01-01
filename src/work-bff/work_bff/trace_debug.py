"""Debug of one's own conversations: a release of the traces (`work_bff.tracing`) a person gives
for one conversation or for all of their own. It ends by hand, after 24 hours, or with a change of
the trace mode; `off` allows none. Only answers that begin after it was switched on belong to it.

Each conversation has a number of its own for each time it is switched on, drawn at random. The
person passes it on, and it is the only way from them to the trace, which names nobody. One number
for all conversations of a person would be a pseudonym.

work-db holds the state; `Tracer.releases` those in effect, for the spans of answers under way.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Coroutine, Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff import trace_central, tracing
from work_bff.audit import operation_event
from work_bff.db import TraceDebugOwn, new_id, utcnow
from work_bff.guard import Acting
from work_bff.state import AppState
from work_bff.tracing import Release, Tracer, TurnTrace

LASTS_SECONDS = 24 * 3600
# How long a number is kept after the end: as long as the receiver may keep content.
KEPT_SECONDS = 14 * 24 * 3600


@dataclass(frozen=True, slots=True)
class Place:
    """Whose debug, and for which conversation; without one for all of the person's."""

    owner: str
    conversation_id: str | None = None


@dataclass(frozen=True, slots=True)
class _Found:
    """What applies to a place: its own row, else the row of "all" it is still covered by."""

    row: TraceDebugOwn | None
    covered: TraceDebugOwn | None


async def _rows(db: AsyncSession, tracer: Tracer, owner: str) -> Sequence[TraceDebugOwn]:
    """The person's rows whose time has not run out, newest first; also those ended by hand."""
    query = (
        select(TraceDebugOwn)
        .where(
            TraceDebugOwn.owner == owner,
            TraceDebugOwn.period == tracer.period,
            TraceDebugOwn.expires_at > tracing.clock(),
        )
        .order_by(TraceDebugOwn.started_at.desc())
    )
    return list(await db.scalars(query))


async def _find(db: AsyncSession, tracer: Tracer, place: Place) -> _Found:
    rows = await _rows(db, tracer, place.owner)
    of_place = [r for r in rows if r.conversation_id == place.conversation_id]
    row = next((r for r in of_place if r.ended_at is None), None)
    if row is not None or place.conversation_id is None:
        return _Found(row, None)
    every = next((r for r in rows if r.conversation_id is None and r.ended_at is None), None)
    if every is not None and any(r.all_id == every.id for r in of_place):
        every = None  # the person took this conversation out of it
    return _Found(None, every)


async def _draw(db: AsyncSession) -> str:
    while True:
        number = f"{secrets.randbelow(10**8):08d}"
        if await db.scalar(select(TraceDebugOwn.id).where(TraceDebugOwn.number == number)) is None:
            return number


def _hold(tracer: Tracer, row: TraceDebugOwn) -> None:
    if row.number is not None:
        tracer.releases[row.id] = Release(row.id, "own", row.expires_at, "personal", row.number)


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
        expires_at=covered.expires_at if covered else tracing.clock() + LASTS_SECONDS,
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
        standing = select(TraceDebugOwn).where(
            TraceDebugOwn.period == tracer.period,
            TraceDebugOwn.expires_at > tracing.clock(),
            TraceDebugOwn.ended_at.is_(None),
        )
        for row in await db.scalars(standing):
            _hold(tracer, row)


async def _forget(db: AsyncSession) -> None:
    old = tracing.clock() - KEPT_SECONDS
    await db.execute(delete(TraceDebugOwn).where(TraceDebugOwn.expires_at < old))


async def start(state: AppState, place: Place) -> TurnTrace:
    """The trace of a new answer, under the debug that applies to its conversation: the person's
    own goes before that of all, because only its traces hold the number they pass on."""
    tracer = state.tracer
    trace = tracer.start()
    if trace.tracer is None:
        return trace
    async with state.db.sessionmaker() as db:
        found = await _find(db, tracer, place)
    row = found.row
    if row is None and found.covered is not None:
        row = await _whole(_first_answer(state, place))
    release = row or trace_central.standing(tracer)
    if release is not None:
        trace.debug_id = release.id
    return trace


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
            if place.conversation_id is None:
                rows = await _rows(db, tracer, place.owner)
                ended = [row for row in rows if row.ended_at is None]
            else:
                found = await _find(db, tracer, place)
                if found.row is not None:
                    ended = [found.row]
                elif found.covered is not None:
                    row = await _add(db, tracer, place, found.covered)
                    row.number = None
                    ended = [row]
            for row in ended:
                row.ended_at = utcnow()
            if ended:
                await _record(state, db, acting, place)
        for row in ended:
            tracer.releases.pop(row.id, None)


@dataclass(frozen=True, slots=True)
class State:
    """What the person sees: `expires_at` while it is on, and the number, which stays readable
    after the end."""

    available: bool
    expires_at: int | None
    number: str | None


async def look(state: AppState, place: Place) -> State:
    tracer = state.tracer
    async with state.db.sessionmaker() as db:
        found = await _find(db, tracer, place)
        on = found.row or found.covered
        number = found.row.number if found.row is not None else None
        if on is None and place.conversation_id is not None:
            number = await db.scalar(
                select(TraceDebugOwn.number)
                .where(
                    TraceDebugOwn.conversation_id == place.conversation_id,
                    TraceDebugOwn.owner == place.owner,
                    TraceDebugOwn.number.is_not(None),
                )
                .order_by(TraceDebugOwn.started_at.desc())
                .limit(1)
            )
    return State(tracer.records(tracer.period), on.expires_at if on is not None else None, number)
