"""The erasure journal of the workplace (`journal`, on the kit's `papaia_kit.erasure`), the rows
of one person (`person`) and work-db's applied seq (`applied`).

The journal is on with `WORK_ERASURE_KEY_FILE`. Every deletion of a person's data writes its
line first (`journaled`) and stores the line's `seq` in its own transaction
(`applied.store_applied`); with the journal off both do nothing. Only `journal` imports the
kit's journal, which needs Linux.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from work_bff.erasure.journal import WorkErasure

logger = logging.getLogger(__name__)


class JournalWriteError(RuntimeError):
    """The line of a deletion could not be written; nothing was deleted (503)."""


async def journaled(
    erasure: WorkErasure | None,
    object_ref: str,
    sub: str,
    *,
    correlation_id: object,
    reason: str = "user_request",
) -> int | None:
    """Write the journal line of a deletion before its transaction; its `seq`, or None while
    the journal is off. If the line cannot be written, this raises and nothing is deleted."""
    if erasure is None:
        return None
    try:
        entry = await erasure.record(object_ref, sub, correlation_id=correlation_id, reason=reason)
    except Exception as exc:
        logger.warning("erasure journal: a line could not be written (%s)", type(exc).__name__)
        raise JournalWriteError("erasure journal not writable") from exc
    return entry.seq
