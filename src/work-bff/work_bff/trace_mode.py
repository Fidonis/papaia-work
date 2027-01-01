"""The mode of the traces (`work_bff.tracing`) for the whole installation, as the administration
sets it and work-db keeps it. Without a stored one it is `quality`.

The running process holds the mode in its `Tracer`; work-db is read at the start alone.

**After a restore.** A backup of work-db does not know what was switched off, ended or taken out of
debug since. So `post-restore` of the core switches the traces off, which ends every debug, and
takes every conversation of the backup out of debug of all (`after_restore`). An administrator
switches them on again.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.audit import operation_event
from work_bff.db import (
    Conversation,
    ConversationTrace,
    ErasureState,
    TraceDebugCentral,
    TraceDebugOwn,
    TraceSetting,
    as_utc,
    utcnow,
)
from work_bff.guard import Acting
from work_bff.state import AppState
from work_bff.tracing import FIRST_PERIOD, OFF, QUALITY, Mode, Tracer

_ROW = 1
# Stored in place of `off` by `after_restore`, until an administrator chooses a mode. A version that
# does not know it records nothing.
_RESTORED = "off_restored"
# In `erasure_state` while what follows a restore is not done.
_DUE = "traces-after-restore"


async def after_restore(sessionmaker: async_sessionmaker[AsyncSession], receiver: bool) -> None:
    """Nothing where the add-on was never used: no receiver is set and work-db holds nothing of it.
    Otherwise it is noted first, so that a start does it again should it fail here."""
    async with sessionmaker() as db, db.begin():
        used = receiver
        for column in (
            TraceSetting.id,
            ConversationTrace.trace_id,
            TraceDebugOwn.id,
            TraceDebugCentral.id,
        ):
            used = used or await db.scalar(select(column).limit(1)) is not None
        if not used:
            return
        await db.merge(ErasureState(module=_DUE, applied_seq=0))
    await _finish_restore(sessionmaker)


async def _finish_restore(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    async with sessionmaker() as db, db.begin():
        due = await db.get(ErasureState, _DUE)
        if due is None:
            return
        row = await db.get(TraceSetting, _ROW)
        if row is None:
            row = TraceSetting(id=_ROW, period=FIRST_PERIOD, exclusion=True)
            db.add(row)
        # Every debug, one's own and that of all, belongs to a period and ends with it.
        row.mode, row.period, row.changed_at = _RESTORED, row.period + 1, utcnow()
        await db.execute(update(Conversation).values(debug_excluded=True))
        await db.delete(due)


async def stop(state: AppState) -> None:
    """After a restore under a running process: nothing is recorded from here on, also where
    `after_restore` failed."""
    async with state.trace_mode_lock:
        await state.tracer.switch(OFF, state.tracer.period + 1)
        if state.ratings is not None:
            await state.ratings.discard()
        await restore(state.db.sessionmaker, state.tracer)


async def restored_at(sessionmaker: async_sessionmaker[AsyncSession]) -> datetime | None:
    """When a restore switched the traces off; None once an administrator has chosen since."""
    async with sessionmaker() as db:
        row = await db.get(TraceSetting, _ROW)
    return as_utc(row.changed_at) if row is not None and row.mode == _RESTORED else None


async def restore(sessionmaker: async_sessionmaker[AsyncSession], tracer: Tracer) -> None:
    """Puts the stored mode into effect, before the first trace. Fails where what follows a restore
    of work-db cannot be done: the workplace does not start with a debug that may have ended."""
    await _finish_restore(sessionmaker)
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
        setting = {"type": "setting", "id": "debug_exclusion"}
        event = operation_event(acting.principal, acting.request, object_ref=setting)
        async with state.db.sessionmaker() as db, db.begin():
            row = await db.get(TraceSetting, _ROW)
            if row is None:
                row = TraceSetting(
                    id=_ROW, mode=tracer.mode, period=tracer.period, changed_at=utcnow()
                )
                db.add(row)
            # Mode and time stay: they say since when a restore has switched the traces off.
            row.exclusion = allowed
            await state.audit.record(db, event)
        tracer.exclusion = allowed
