"""Versioned migrations of work-db, applied at start before the first request is served.

`MIGRATIONS` is the chain in order; its first revision is the frozen schema of 0.4.1 and 0.5.0
(`baseline.py`), which adopts a database of 0.1.0 to 0.5.0 without touching a row. Every applied
revision gets a row in `schema_version`.

Only one process migrates at a time: on PostgreSQL a session advisory lock is held for the whole
run, on SQLite each step takes the writer lock (`BEGIN IMMEDIATE`), which a second process waits
for up to the driver's busy timeout. Each step reads the applied revisions again inside its own
transaction, so a second process finds nothing left to do. A failed step rolls back, leaves the
schema of the step before and raises `MigrationError` naming the revision; a revision this image
does not know raises `SchemaTooNewError`.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import Connection, insert, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from work_bff.migrations import (
    baseline,
    m0001_add_messages_edited_at,
    m0002_add_message_tools_results,
    m0003_add_conversation_search,
    m0004_add_message_files,
    m0005_add_presets,
    m0006_add_tool_choice,
    m0007_add_file_search,
    m0008_add_conversation_without_memory,
    m0009_add_projects,
    m0010_add_message_tool_files,
    m0011_add_message_trace,
    m0012_add_trace_settings,
    m0013_add_own_trace_debug,
    m0014_add_central_trace_debug,
    m0015_add_message_rating,
    m0016_add_content_classes,
    m0017_add_trace_deletions,
)
from work_bff.migrations.model import (
    VERSION_TABLE,
    Migration,
    MigrationError,
    SchemaTooNewError,
    schema_version,
    version_metadata,
)

__all__ = [
    "MIGRATIONS",
    "VERSION_TABLE",
    "Migration",
    "MigrationError",
    "SchemaTooNewError",
    "baseline",
    "migrate",
]

logger = logging.getLogger("work_bff.migrations")

MIGRATIONS: tuple[Migration, ...] = (
    baseline.MIGRATION,
    m0001_add_messages_edited_at.MIGRATION,
    m0002_add_message_tools_results.MIGRATION,
    m0003_add_conversation_search.MIGRATION,
    m0004_add_message_files.MIGRATION,
    m0005_add_presets.MIGRATION,
    m0006_add_tool_choice.MIGRATION,
    m0007_add_file_search.MIGRATION,
    m0008_add_conversation_without_memory.MIGRATION,
    m0009_add_projects.MIGRATION,
    m0010_add_message_tool_files.MIGRATION,
    m0011_add_message_trace.MIGRATION,
    m0012_add_trace_settings.MIGRATION,
    m0013_add_own_trace_debug.MIGRATION,
    m0014_add_central_trace_debug.MIGRATION,
    m0015_add_message_rating.MIGRATION,
    m0016_add_content_classes.MIGRATION,
    m0017_add_trace_deletions.MIGRATION,
)

# Key of PostgreSQL's advisory lock of the migration: "work-db\x00" as a 64-bit integer.
LOCK_KEY = 0x776F726B2D646200


async def migrate(engine: AsyncEngine, chain: Sequence[Migration] | None = None) -> list[str]:
    """Bring work-db to the last revision of `chain` (default `MIGRATIONS`); return the
    revisions this call applied, in order."""
    steps = tuple(MIGRATIONS if chain is None else chain)
    applied: list[str] = []
    async with engine.connect() as conn:
        if conn.dialect.name == "postgresql":
            await _migrate_postgresql(conn, steps, applied)
        else:
            await _migrate_sqlite(conn, steps, applied)
    if applied:
        logger.info("work-db migrated to %s (%s)", applied[-1], ", ".join(applied))
    return applied


async def _migrate_postgresql(
    conn: AsyncConnection, steps: tuple[Migration, ...], applied: list[str]
) -> None:
    # A session lock outlives the transaction that takes it and is held until it is released.
    await conn.exec_driver_sql(f"SELECT pg_advisory_lock({LOCK_KEY})")
    await conn.commit()
    try:
        while True:
            async with conn.begin():
                revision = await conn.run_sync(_step, steps)
            if revision is None:
                return
            applied.append(revision)
    finally:
        try:
            await conn.rollback()
            await conn.exec_driver_sql(f"SELECT pg_advisory_unlock({LOCK_KEY})")
            await conn.commit()
        except Exception:
            # Closing the connection releases the lock as well, and the error of the run, which
            # names the revision, must not be replaced by this one.
            logger.warning("work-db: releasing the migration lock failed", exc_info=True)
            await conn.invalidate()


async def _migrate_sqlite(
    conn: AsyncConnection, steps: tuple[Migration, ...], applied: list[str]
) -> None:
    # The driver's own transaction handling is off, so the writer lock is taken at BEGIN.
    await conn.execution_options(isolation_level="AUTOCOMMIT")
    while True:
        await conn.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            revision = await conn.run_sync(_step, steps)
        except BaseException:
            # SQLite ends the transaction itself after some errors; the ROLLBACK then fails.
            with contextlib.suppress(DBAPIError):
                await conn.exec_driver_sql("ROLLBACK")
            raise
        await conn.exec_driver_sql("COMMIT")
        if revision is None:
            return
        applied.append(revision)


def _step(conn: Connection, steps: tuple[Migration, ...]) -> str | None:
    """Apply the next pending revision in the open transaction; None when there is none."""
    version_metadata.create_all(conn, checkfirst=True)
    done = set(conn.execute(select(schema_version.c.revision)).scalars())
    known = [m.revision for m in steps]
    head = known[-1] if known else "none"
    unknown = sorted(done - set(known))
    if unknown:
        raise SchemaTooNewError(
            unknown[-1],
            f"work-db is at revision {unknown[-1]}, newer than this image, whose last revision "
            f"is {head}: start the image that migrated it, or a newer one",
        )
    missing = [r for r in known[: len(done)] if r not in done]
    if missing:
        raise MigrationError(
            missing[0],
            f"work-db lacks revision {missing[0]} but has later ones: the version table "
            f"{VERSION_TABLE} was changed by hand",
        )
    if len(done) == len(steps):
        return None
    step = steps[len(done)]
    logger.info("work-db: applying %s (%s)", step.revision, step.title)
    try:
        step.apply(conn)
    except Exception as exc:
        logger.error(
            "work-db: migration %s failed, the schema stays at %s: %s",
            step.revision,
            known[len(done) - 1] if done else "no version",
            exc,
        )
        raise MigrationError(
            step.revision, f"migration {step.revision} ({step.title}) failed: {exc}"
        ) from exc
    conn.execute(
        insert(schema_version).values(revision=step.revision, applied_at=datetime.now(UTC))
    )
    return step.revision
