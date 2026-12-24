"""Commands of the core, run as `papaia-work-bff <command>` in a container of the service.

- `erasure-replay`: apply the erasure journal to work-db after a restore; prints the kit's row
  `erasure_replayed` as one JSON line. Trigger in `PAPAIA_ERASURE_TRIGGER` (`restore`,
  `rollback`, `recover-snapshot`).
- `post-restore`: end the sign-in sessions of the backup; prints `{"counts": {...}}`.
- `person-export`: the export `papaia.work-export/1` of the person `PAPAIA_PERSON_SUB`.
- `person-erase`: delete every row of the person `PAPAIA_PERSON_SUB` and print the receipt
  `{"categories": [...], "journal": [...]}` over every category of the storage declaration.

Every command takes the request's correlation id from `PAPAIA_CORRELATION_ID`. Output goes to
standard output as one JSON line; logs go to standard error. Exit 0 on success, 1 on a failure,
2 on a usage error.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from collections.abc import Awaitable, Callable, Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any

from papaia_kit.correlation import accept_correlation_id

from work_bff.audit import WorkAudit
from work_bff.config import Settings, get_settings
from work_bff.db import Database
from work_bff.erasure import person
from work_bff.me.data import CTL_EXPORT_MAX_BYTES, export_document

logger = logging.getLogger("work_bff.cli")

COMMANDS = ("erasure-replay", "post-restore", "person-export", "person-erase")
TRIGGERS = ("restore", "rollback", "recover-snapshot")
SERVICE_ACCOUNT = "papaia-ctl"


class UsageError(Exception):
    pass


def _sub() -> str:
    sub = os.environ.get("PAPAIA_PERSON_SUB", "")
    if not 0 < len(sub) <= 255 or not sub.isprintable():
        raise UsageError("PAPAIA_PERSON_SUB is missing or not a subject")
    return sub


def _correlation_id() -> str:
    return accept_correlation_id(os.environ.get("PAPAIA_CORRELATION_ID"))


def receipt(
    erased: person.Erased, journal: list[dict[str, Any]], today: datetime
) -> dict[str, Any]:
    """The receipt of `person-erase` over every category of the storage declaration."""
    categories: list[dict[str, Any]] = []
    for category in person.CATEGORIES:
        reason = person.KEPT_CATEGORIES.get(category)
        if reason is not None:
            until = (today + timedelta(days=1)).date().isoformat()
            categories.append({"id": category, "state": "kept", "until": until, "reason": reason})
        else:
            count = erased.counts.get(category, 0)
            categories.append({"id": category, "state": "done", "deleted": count})
    return {"categories": categories, "journal": journal}


async def _with_db(
    settings: Settings, run: Callable[[Database, WorkAudit], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    db = Database(settings.database_url)
    try:
        await db.migrate()
        audit = WorkAudit(settings, db.engine)
        # The running service delivers the rows; the command only writes them.
        await audit.start(deliver=False)
        return await run(db, audit)
    finally:
        await db.dispose()


async def _erasure(settings: Settings, db: Database, audit: WorkAudit) -> Any:
    from work_bff.erasure.journal import WorkErasure

    erasure = WorkErasure(settings, sessionmaker=db.sessionmaker, audit=audit)
    await erasure.bind()
    return erasure


async def erasure_replay(settings: Settings) -> dict[str, Any]:
    if not settings.erasure_key_file:
        raise UsageError("the erasure journal is off: WORK_ERASURE_KEY_FILE is not set")
    trigger_name = os.environ.get("PAPAIA_ERASURE_TRIGGER", "")
    if trigger_name not in TRIGGERS:
        raise UsageError("PAPAIA_ERASURE_TRIGGER must be one of " + ", ".join(TRIGGERS))
    from papaia_kit.erasure import ReplayTrigger

    async def run(db: Database, audit: WorkAudit) -> dict[str, Any]:
        erasure = await _erasure(settings, db, audit)
        return dict(
            await erasure.replay(
                ReplayTrigger(trigger_name),
                correlation_id=_correlation_id(),
                service_account=SERVICE_ACCOUNT,
            )
        )

    return await _with_db(settings, run)


async def post_restore(settings: Settings) -> dict[str, Any]:
    from work_bff.erasure.journal import post_restore as end_sessions

    async def run(db: Database, _audit: WorkAudit) -> dict[str, Any]:
        return {"counts": await end_sessions(db.sessionmaker)}

    return await _with_db(settings, run)


async def person_export(settings: Settings) -> dict[str, Any]:
    sub = _sub()

    async def run(db: Database, _audit: WorkAudit) -> dict[str, Any]:
        # Name and address live in the identity provider; the core adds them to its export.
        person_fields = {"sub": sub, "name": None, "email": None}
        return await export_document(
            db.sessionmaker, sub, person=person_fields, max_bytes=CTL_EXPORT_MAX_BYTES
        )

    return await _with_db(settings, run)


async def person_erase(settings: Settings) -> dict[str, Any]:
    sub = _sub()
    correlation_id = _correlation_id()

    async def run(db: Database, audit: WorkAudit) -> dict[str, Any]:
        journal: list[dict[str, Any]] = []
        if settings.erasure_key_file:
            erasure = await _erasure(settings, db, audit)
            erased, entry = await erasure.erase_person(sub, correlation_id=correlation_id)
            journal.append({"id": entry.id, "seq": entry.seq})
        else:
            logger.warning("erasure journal off: the erasure of the person is not journaled")
            async with db.sessionmaker() as session, session.begin():
                erased = await person.erase_person(session, sub)
        return receipt(erased, journal, datetime.now(UTC))

    return await _with_db(settings, run)


_RUN: dict[str, Callable[[Settings], Coroutine[Any, Any, dict[str, Any]]]] = {
    "erasure-replay": erasure_replay,
    "post-restore": post_restore,
    "person-export": person_export,
    "person-erase": person_erase,
}


def run(command: str, settings: Settings | None = None) -> int:
    """Run one command; its JSON line goes to standard output."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")
    try:
        result = asyncio.run(_RUN[command](settings or get_settings()))
    except UsageError as exc:
        print(f"papaia-work-bff {command}: {exc}", file=sys.stderr)
        return 2
    except Exception:
        logger.exception("papaia-work-bff %s failed", command)
        return 1
    sys.stdout.write(json.dumps(result, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0
