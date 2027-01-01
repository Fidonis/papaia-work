"""Commands of the core, run as `papaia-work-bff <command>` in a container of the service.

- `erasure-replay`: apply the erasure journal to work-db after a restore; prints the kit's row
  `erasure_replayed` as one JSON line. Trigger in `PAPAIA_ERASURE_TRIGGER` (`restore`,
  `rollback`, `recover-snapshot`).
- `post-restore`: end the sign-in sessions of the backup; prints `{"counts": {...}}`.
- `person-export`: the export `papaia.work-export/1` of the person `PAPAIA_PERSON_SUB`.
- `person-erase`: delete every row of the person `PAPAIA_PERSON_SUB` and print the receipt
  `{"categories": [...], "journal": [...]}` over every category of the storage declaration.
- `history-count`: what `history-clear` would delete, without changing anything.
- `history-clear`: delete the conversations of `PAPAIA_PERSON_SUB`, those beside mailboxes
  included, without activity since 00:00 UTC of `PAPAIA_HISTORY_BEFORE` (`YYYY-MM-DD`; unset:
  all of them). Analyses, settings, sign-ins and mail accounts stay. Both print
  `{"conversations": n, "messages": n, "files": n, "tool_calls": n, "skipped": n,
  "dry_run": ..., "journaled": ...}`; `skipped` were in use, an answer being written.
  `history-clear` deletes in steps: after a failure run it again.

Every command takes the request's correlation id from `PAPAIA_CORRELATION_ID`. Output goes to
standard output as one JSON line; logs go to standard error. Exit 0 on success, 1 on a failure,
2 on a usage error.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

from papaia_kit.correlation import accept_correlation_id

from work_bff import retention
from work_bff.audit import WorkAudit
from work_bff.config import Settings, get_settings
from work_bff.db import Database
from work_bff.erasure import person
from work_bff.me.data import CTL_EXPORT_MAX_BYTES, export_document

logger = logging.getLogger("work_bff.cli")

COMMANDS = (
    "erasure-replay",
    "post-restore",
    "person-export",
    "person-erase",
    "history-count",
    "history-clear",
)
TRIGGERS = ("restore", "rollback", "recover-snapshot")
SERVICE_ACCOUNT = "papaia-ctl"
# A deletion of the running service writes its journal line before it commits, so work-db is
# behind for that moment: a command that writes a line looks again before it refuses.
GATE_CHECKS = 3
GATE_PAUSE_SECONDS = 1.0


class UsageError(Exception):
    pass


class Refused(Exception):
    """The state does not allow the command; the message says what to do."""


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
        return {"counts": await end_sessions(db.sessionmaker, receiver=bool(settings.traces_url))}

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


async def _require_caught_up(erasure: Any) -> None:
    """Refuse while work-db is behind the erasure journal: a line written then would mark it as
    replayed."""
    for left in reversed(range(GATE_CHECKS)):
        check = await asyncio.to_thread(erasure.gate.check)
        if check.ready:
            return
        if left:
            await asyncio.sleep(GATE_PAUSE_SECONDS)
    raise Refused("work-db is behind the erasure journal; let the core replay the journal first")


async def person_erase(settings: Settings) -> dict[str, Any]:
    sub = _sub()
    correlation_id = _correlation_id()

    async def run(db: Database, audit: WorkAudit) -> dict[str, Any]:
        journal: list[dict[str, Any]] = []
        if settings.erasure_key_file:
            erasure = await _erasure(settings, db, audit)
            await _require_caught_up(erasure)
            erased, entry = await erasure.erase_person(sub, correlation_id=correlation_id)
            journal.append({"id": entry.id, "seq": entry.seq})
        else:
            logger.warning("erasure journal off: the erasure of the person is not journaled")
            async with db.sessionmaker() as session, session.begin():
                erased = await person.erase_person(session, sub)
        return receipt(erased, journal, datetime.now(UTC))

    return await _with_db(settings, run)


def _history_before() -> datetime:
    """The end of what `history-clear` deletes: 00:00 UTC of the given day, else now."""
    text = os.environ.get("PAPAIA_HISTORY_BEFORE")
    if text is None:
        return datetime.now(UTC)
    # Set but empty is a mistake of the caller, never "everything".
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
            raise ValueError(text)
        day = date.fromisoformat(text)
    except ValueError:
        raise UsageError("PAPAIA_HISTORY_BEFORE is not a date as YYYY-MM-DD") from None
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _history_result(counts: retention.Counts, *, dry_run: bool, journaled: bool) -> dict[str, Any]:
    result = asdict(counts)
    # The commands leave analyses alone.
    del result["analyses"]
    return {**result, "dry_run": dry_run, "journaled": journaled}


async def history_count(settings: Settings) -> dict[str, Any]:
    sub = _sub()
    before = _history_before()

    async def run(db: Database, _audit: WorkAudit) -> dict[str, Any]:
        counts = await retention.preview(db.sessionmaker, sub=sub, before=before, analyses=False)
        return _history_result(counts, dry_run=True, journaled=bool(settings.erasure_key_file))

    return await _with_db(settings, run)


async def history_clear(settings: Settings) -> dict[str, Any]:
    sub = _sub()
    before = _history_before()
    by = retention.Deletion(SERVICE_ACCOUNT, "clear_history", "operator_request", _correlation_id())

    async def run(db: Database, audit: WorkAudit) -> dict[str, Any]:
        erasure = None
        if settings.erasure_key_file:
            erasure = await _erasure(settings, db, audit)
            await _require_caught_up(erasure)
        else:
            logger.warning("erasure journal off: the deletion is not journaled")
        counts = await retention.delete_idle(
            db.sessionmaker,
            sub=sub,
            before=before,
            analyses=False,
            by=by,
            erasure=erasure,
            audit=audit,
        )
        return _history_result(counts, dry_run=False, journaled=erasure is not None)

    return await _with_db(settings, run)


_RUN: dict[str, Callable[[Settings], Coroutine[Any, Any, dict[str, Any]]]] = {
    "erasure-replay": erasure_replay,
    "post-restore": post_restore,
    "person-export": person_export,
    "person-erase": person_erase,
    "history-count": history_count,
    "history-clear": history_clear,
}


def run(command: str, settings: Settings | None = None) -> int:
    """Run one command; its JSON line goes to standard output."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")
    try:
        result = asyncio.run(_RUN[command](settings or get_settings()))
    except UsageError as exc:
        print(f"papaia-work-bff {command}: {exc}", file=sys.stderr)
        return 2
    except Refused as exc:
        print(f"papaia-work-bff {command}: {exc}", file=sys.stderr)
        return 1
    except Exception:
        logger.exception("papaia-work-bff %s failed", command)
        return 1
    sys.stdout.write(json.dumps(result, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0
