"""The mode of the traces (`work_bff.tracing`) for the whole installation, as the administration
sets it and work-db keeps it. Without a stored one it is `quality`.

The running process holds the mode in its `Tracer`; work-db is read at the start alone.

**After a restore.** A backup of work-db does not know what was switched off, ended or taken out of
debug since. So `post-restore` of the core switches the traces off, which ends every debug, and
takes every conversation of the backup out of debug of all (`after_restore`). An administrator
switches them on again.

None of that keeps the workplace or the core from going on. What fails is noted and done again, at
the start and then every minute; until it is done, the traces of the process stay off (`held`).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff import tracing
from work_bff.audit import operation_event
from work_bff.config import Settings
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

logger = logging.getLogger(__name__)

_ROW = 1
# Stored in place of `off` by what follows a restore, until an administrator chooses a mode. A
# version that does not know it records nothing.
_RESTORED = "off_restored"
# In `erasure_state` while what follows a restore is not done. Where work-db does not take it, a
# file beside the local copy of the erasure journal stands for it, which no backup holds.
_DUE = "traces-after-restore"
RETRY_SECONDS = 60.0
# The period of a process whose traces are held: no release belongs to it.
_NO_PERIOD = 0

Sessions = async_sessionmaker[AsyncSession]


def _file(settings: Settings) -> Path:
    return Path(settings.erasure_local_dir) / f".{_DUE}"


async def after_restore(sessionmaker: Sessions, settings: Settings) -> None:
    """Nothing where the add-on was never used: no receiver is set and work-db holds nothing of it.
    Never fails: what cannot be done now, the workplace does."""
    try:
        await _note(sessionmaker, settings)
    except Exception as exc:
        logger.error("after a restore: debug has not ended yet: %s", type(exc).__name__)
        try:
            _file(settings).touch()
        except OSError as error:
            logger.error(
                "after a restore: debug of the backup may go on, switch the traces off by hand: %s",
                type(error).__name__,
            )
        return
    try:
        await _finish(sessionmaker)
    except Exception as exc:
        logger.error("after a restore: debug has not ended yet: %s", type(exc).__name__)


async def _note(sessionmaker: Sessions, settings: Settings) -> None:
    async with sessionmaker() as db, db.begin():
        used = bool(settings.traces_url)
        for column in (
            TraceSetting.id,
            ConversationTrace.trace_id,
            TraceDebugOwn.id,
            TraceDebugCentral.id,
        ):
            used = used or await db.scalar(select(column).limit(1)) is not None
        if used:
            await db.merge(ErasureState(module=_DUE, applied_seq=0))


async def _finish(sessionmaker: Sessions) -> None:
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
        # Said as well, for a process that runs beside this: it asks before content is sent.
        ended = {"ended_at": tracing.moment()}
        await db.execute(
            update(TraceDebugOwn).where(TraceDebugOwn.ended_at.is_(None)).values(ended)
        )
        await db.execute(
            update(TraceDebugCentral)
            .where(TraceDebugCentral.ended_at.is_(None))
            .values({**ended, "ended": "mode"})
        )
        await db.execute(update(Conversation).values(debug_excluded=True))
        await db.delete(due)


async def _catch_up(sessionmaker: Sessions, settings: Settings) -> None:
    file = _file(settings)
    if file.exists():
        await _note(sessionmaker, settings)
        # Before the rest: a file that cannot be removed would switch the traces off at each start.
        file.unlink()
    await _finish(sessionmaker)


async def restore(sessionmaker: Sessions, tracer: Tracer, settings: Settings) -> None:
    """Puts the stored mode into effect, before the first trace. While what follows a restore of
    work-db cannot be done, the traces are held off."""
    try:
        await _catch_up(sessionmaker, settings)
    except Exception as exc:
        if not tracer.held:
            logger.error("the traces stay off after a restore: %s", type(exc).__name__)
        tracer.held = True
        await tracer.switch(OFF, _NO_PERIOD)
        return
    async with sessionmaker() as db:
        row = await db.get(TraceSetting, _ROW)
    if row is not None:
        # A mode this version does not know records nothing.
        await tracer.switch(QUALITY if row.mode == QUALITY else OFF, row.period)
        tracer.exclusion = row.exclusion
    elif tracer.held:
        await tracer.switch(QUALITY, FIRST_PERIOD)
    tracer.held = False


async def stop(state: AppState) -> None:
    """After a restore under a running process: nothing of before is recorded from here on."""
    async with state.trace_mode_lock:
        await state.tracer.switch(OFF, _NO_PERIOD)
        state.tracer.held = True
        if state.ratings is not None:
            await state.ratings.discard()
        try:
            await restore(state.db.sessionmaker, state.tracer, state.settings)
        except Exception as exc:
            logger.error("the traces stay off after a restore: %s", type(exc).__name__)


async def adopt(sessionmaker: Sessions, tracer: Tracer, settings: Settings) -> bool:
    """Whether the traces go on as they are. `post-restore` may run as a command beside this
    process: then its mode and period count from here on, or the traces are held until it is done.
    Asked before anything is sent and for the page of the administration."""
    if tracer.held:
        return False
    before = (tracer.mode, tracer.period)
    async with sessionmaker() as db:
        row = await db.get(TraceSetting, _ROW)
        due = await db.get(ErasureState, _DUE) is not None or _file(settings).exists()
    restored = row is not None and row.mode == _RESTORED and before != (OFF, row.period)
    if before != (tracer.mode, tracer.period):
        return False  # An administrator has just changed it.
    if due:
        tracer.held = True
        tracer.leave(_NO_PERIOD)
    elif row is not None and restored:
        tracer.leave(row.period)
    return not due and not restored


async def watch(state: AppState) -> None:
    """Notices a restore beside this process, and tries again what follows it."""

    async def once() -> bool:
        await adopt(state.db.sessionmaker, state.tracer, state.settings)
        if state.tracer.held:
            async with state.trace_mode_lock:
                await restore(state.db.sessionmaker, state.tracer, state.settings)
        return True

    await tracing.repeat(once, RETRY_SECONDS, "the traces after a restore")


def _not_held(tracer: Tracer) -> None:
    if tracer.held:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="traces_held")


async def restored_at(sessionmaker: Sessions) -> datetime | None:
    """When a restore switched the traces off; None once an administrator has chosen since."""
    async with sessionmaker() as db:
        row = await db.get(TraceSetting, _ROW)
    return as_utc(row.changed_at) if row is not None and row.mode == _RESTORED else None


async def _change(state: AppState, acting: Acting, mode: Mode) -> None:
    async with state.trace_mode_lock:
        await adopt(state.db.sessionmaker, state.tracer, state.settings)
        _not_held(state.tracer)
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
        await adopt(state.db.sessionmaker, tracer, state.settings)
        _not_held(tracer)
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
