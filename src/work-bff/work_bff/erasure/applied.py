"""work-db's applied seq of the erasure journal (table `erasure_state`)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from work_bff.db import ErasureState

MODULE = "papaia-work"


async def applied_seq(db: AsyncSession) -> int:
    value = await db.scalar(select(ErasureState.applied_seq).where(ErasureState.module == MODULE))
    return int(value or 0)


async def ensure_state(db: AsyncSession) -> None:
    """The row of the applied seq, created once (0: nothing applied yet)."""
    if await db.get(ErasureState, MODULE) is None:
        db.add(ErasureState(module=MODULE, applied_seq=0))


async def store_applied(db: AsyncSession, seq: int | None) -> None:
    """Raise the applied seq to `seq` in the open transaction of the deletion; never lower it,
    so deletions committing out of order keep the highest. None: the journal is off."""
    if seq is None:
        return
    row = await db.get(ErasureState, MODULE, with_for_update=True)
    if row is None:
        db.add(ErasureState(module=MODULE, applied_seq=seq))
    elif seq > row.applied_seq:
        row.applied_seq = seq
        row.updated_at = datetime.now(UTC)
