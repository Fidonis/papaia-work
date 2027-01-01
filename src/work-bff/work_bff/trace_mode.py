"""The mode of the traces (`work_bff.tracing`) for the whole installation, as the administration
sets it and work-db keeps it. Without a stored one it is `quality`.

The running process holds the mode in its `Tracer`; work-db is read at the start alone.
"""

from __future__ import annotations

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.audit import operation_event
from work_bff.db import TraceSetting, utcnow
from work_bff.guard import Acting
from work_bff.state import AppState
from work_bff.tracing import OFF, QUALITY, Mode, Tracer

_ROW = 1


async def restore(sessionmaker: async_sessionmaker[AsyncSession], tracer: Tracer) -> None:
    """Puts the stored mode into effect, before the first trace."""
    async with sessionmaker() as db:
        row = await db.get(TraceSetting, _ROW)
    if row is not None:
        # A mode this version does not know records nothing.
        await tracer.switch(QUALITY if row.mode == QUALITY else OFF, row.period)
        tracer.exclusion = row.exclusion


async def _change(state: AppState, acting: Acting, mode: Mode) -> None:
    async with state.trace_mode_lock:
        if mode == state.tracer.mode:
            return
        period = state.tracer.period + 1
        row = TraceSetting(
            id=_ROW, mode=mode, period=period, changed_at=utcnow(), exclusion=state.tracer.exclusion
        )
        setting = {"type": "setting", "id": "trace_mode"}
        event = operation_event(acting.principal, acting.request, object_ref=setting)
        async with state.db.sessionmaker() as db, db.begin():
            await db.merge(row)
            await state.audit.record(db, event)
        await state.tracer.switch(mode, period)
        if state.ratings is not None:
            await state.ratings.discard()


async def change(state: AppState, acting: Acting, mode: Mode) -> None:
    """Stores the mode with its audit row and puts it into effect. A request that is given up does
    not part the two."""
    await asyncio.shield(asyncio.create_task(_change(state, acting, mode)))


async def allow_exclusion(state: AppState, acting: Acting, allowed: bool) -> None:
    """Whether people may take a conversation out of debug of all. What they took out stays out."""
    await asyncio.shield(asyncio.create_task(_allow_exclusion(state, acting, allowed)))


async def _allow_exclusion(state: AppState, acting: Acting, allowed: bool) -> None:
    async with state.trace_mode_lock:
        tracer = state.tracer
        row = TraceSetting(
            id=_ROW,
            mode=tracer.mode,
            period=tracer.period,
            changed_at=utcnow(),
            exclusion=allowed,
        )
        setting = {"type": "setting", "id": "debug_exclusion"}
        event = operation_event(acting.principal, acting.request, object_ref=setting)
        async with state.db.sessionmaker() as db, db.begin():
            await db.merge(row)
            await state.audit.record(db, event)
        tracer.exclusion = allowed
