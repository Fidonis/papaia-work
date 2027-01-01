"""Versioned migrations of work-db (`work_bff.migrations`), on SQLite and on PostgreSQL.

The PostgreSQL cases run against `WORK_TEST_POSTGRES_URL` (the PostgreSQL the CI job `test`
starts); they are skipped only when the variable is unset and fail when its server does not
answer.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, MetaData, delete, func, insert, inspect, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.schema import CreateIndex, CreateTable

from work_bff import migrations
from work_bff.db import (
    Base,
    Conversation,
    ConversationTrace,
    Database,
    McpPersonDefault,
    McpServer,
    Message,
)
from work_bff.migrations import (
    MIGRATIONS,
    VERSION_TABLE,
    Migration,
    MigrationError,
    SchemaTooNewError,
    baseline,
)
from work_bff.migrations.model import schema_version

ROOT = Path(__file__).resolve().parents[2]
HEAD = MIGRATIONS[-1].revision
MOMENT = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
# The DDL of the frozen baseline, which is that of the models of releases 0.4.1 and 0.5.0.
BASELINE_DIGEST = "1b192dd444dd57dcb7356e847b9b3b3ef9117e5e44f2465c3af191ce4752da45"


@pytest.fixture(params=["sqlite", "postgresql"])
def database_url(request: pytest.FixtureRequest, tmp_path: Path) -> str:
    if request.param == "sqlite":
        return f"sqlite+aiosqlite:///{tmp_path / 'work.db'}"
    url: str = request.getfixturevalue("postgres_url")
    return url


def _schema(conn: Connection) -> dict[str, Any]:
    """Tables, columns, keys, indexes and unique constraints as the database reports them."""
    inspector = inspect(conn)
    schema: dict[str, Any] = {}
    for table in sorted(inspector.get_table_names()):
        if table == VERSION_TABLE:
            continue
        schema[table] = {
            # By name: ALTER TABLE appends a column wherever the model declares it.
            "columns": sorted(
                (c["name"], str(c["type"].compile(conn.dialect)), c["nullable"])
                for c in inspector.get_columns(table)
            ),
            "primary_key": inspector.get_pk_constraint(table)["constrained_columns"],
            "foreign_keys": sorted(
                (
                    tuple(fk["constrained_columns"]),
                    fk["referred_table"],
                    tuple(fk["referred_columns"]),
                    (fk.get("options") or {}).get("ondelete"),
                )
                for fk in inspector.get_foreign_keys(table)
            ),
            "indexes": sorted(
                (i["name"], tuple(i["column_names"]), bool(i["unique"]))
                for i in inspector.get_indexes(table)
            ),
            "unique": sorted(
                tuple(u["column_names"]) for u in inspector.get_unique_constraints(table)
            ),
        }
    return schema


async def _reflect(engine: AsyncEngine) -> dict[str, Any]:
    async with engine.connect() as conn:
        return await conn.run_sync(_schema)


async def _revisions(engine: AsyncEngine) -> list[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(select(schema_version.c.revision).order_by("revision"))
        return list(rows.scalars())


async def _drop_everything(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.drop_all(c))
        await conn.execute(text(f"DROP TABLE IF EXISTS {VERSION_TABLE}"))


async def _a_041_database(engine: AsyncEngine) -> dict[str, int]:
    """work-db as 0.4.1 and 0.5.0 left it: the schema of those releases without a version, with
    rows in conversations, messages, tool servers, mail accounts and analyses. Returns the row
    counts."""
    t = baseline.metadata.tables
    async with engine.begin() as conn:
        await conn.run_sync(baseline.metadata.create_all)
        await conn.execute(
            insert(t["conversations"]),
            [
                {
                    "id": f"c-{n}",
                    "owner": "sub-anna",
                    "title": f"Gespräch {n}",
                    "created_at": MOMENT,
                    "updated_at": MOMENT,
                }
                for n in range(3)
            ],
        )
        await conn.execute(
            insert(t["messages"]),
            [
                {
                    "id": f"m-{n}",
                    "conversation_id": "c-0",
                    "position": n,
                    "role": "user" if n % 2 == 0 else "assistant",
                    "content": f"Text {n}",
                    "status": "complete",
                    "created_at": MOMENT,
                }
                for n in range(4)
            ],
        )
        await conn.execute(
            insert(t["mcp_servers"]),
            {
                "id": "s-1",
                "slug": "crm",
                "origin": "manual",
                "title": "CRM",
                "description": "",
                "url": "https://crm.example.org/mcp",
                "internal": True,
                "mode": "forward",
                "mode_hint": "forward",
                "max_class": "internal",
                "state": "approved",
                "health": "unknown",
                "health_detail": "",
                "default_on": False,
                "access": "all",
                "roles": [],
                "instructions_mode": "use",
                "instructions_text": "",
                "config": {},
                "created_at": MOMENT,
                "updated_at": MOMENT,
            },
        )
        await conn.execute(
            insert(t["mail_accounts"]),
            {
                "id": "a-1",
                "owner": "sub-anna",
                "kind": "imap",
                "label": "Büro",
                "address": "anna@example.org",
                "sender_name": "Anna",
                "settings": {"imap": {"host": "imap.example.org"}},
                "secrets": "encrypted",
                "created_at": MOMENT,
                "updated_at": MOMENT,
            },
        )
        await conn.execute(
            insert(t["analyses"]),
            {
                "id": "an-1",
                "owner": "sub-anna",
                "title": "Umsatz",
                "conversation_id": "c-1",
                "source_kind": "upload",
                "source_name": "umsatz.csv",
                "source_size": 120,
                "source_info": {},
                "columns": [{"name": "Monat"}],
                "row_count": 1,
                "rows": [["Januar"]],
                "view": {},
                "created_at": MOMENT,
                "updated_at": MOMENT,
            },
        )
    return await _counts(engine)


async def _counts(engine: AsyncEngine) -> dict[str, int]:
    tables = ("conversations", "messages", "mcp_servers", "mail_accounts", "analyses")
    async with engine.connect() as conn:
        return {
            name: (await conn.execute(select(func.count()).select_from(text(name)))).scalar_one()
            for name in tables
        }


async def test_a_041_database_upgrades_and_keeps_its_rows(database_url: str) -> None:
    db = Database(database_url)
    try:
        before = await _a_041_database(db.engine)
        assert all(before.values()), before

        applied = await db.migrate()

        assert applied == [m.revision for m in MIGRATIONS]
        assert await _counts(db.engine) == before
        columns = {c[0] for c in (await _reflect(db.engine))["messages"]["columns"]}
        assert "edited_at" in columns
        assert await _revisions(db.engine) == [m.revision for m in MIGRATIONS]
        async with db.sessionmaker() as session:
            message = await session.get(Message, "m-1")
            assert message is not None
            assert (message.content, message.edited_at) == ("Text 1", None)
    finally:
        await db.dispose()


async def test_a_new_and_an_upgraded_database_end_with_the_same_schema(
    database_url: str,
) -> None:
    db = Database(database_url)
    try:
        await db.migrate()
        new = await _reflect(db.engine)
        await _drop_everything(db.engine)

        await _a_041_database(db.engine)
        await db.migrate()
        upgraded = await _reflect(db.engine)
    finally:
        await db.dispose()
    assert upgraded == new


async def test_the_models_match_the_migration_chain(database_url: str) -> None:
    """A change of the models in work_bff/db.py without a migration fails here."""
    db = Database(database_url)
    try:
        await db.migrate()
        migrated = await _reflect(db.engine)
        await _drop_everything(db.engine)

        async with db.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        modelled = await _reflect(db.engine)
    finally:
        await db.dispose()
    assert migrated == modelled


async def test_a_migrated_database_starts_again_without_a_change(database_url: str) -> None:
    db = Database(database_url)
    try:
        assert await db.migrate() == [m.revision for m in MIGRATIONS]
        assert await db.migrate() == []
        assert await _revisions(db.engine) == [m.revision for m in MIGRATIONS]
    finally:
        await db.dispose()


MIGRATE = """
import asyncio, json, sys
from work_bff.db import Database

async def main():
    db = Database(sys.argv[1])
    try:
        print(json.dumps(await db.migrate()))
    finally:
        await db.dispose()

asyncio.run(main())
"""


def test_two_processes_migrate_once(database_url: str) -> None:
    processes = [
        subprocess.Popen(  # noqa: S603 - the test's own interpreter and script
            [sys.executable, "-c", MIGRATE, database_url],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    applied: list[str] = []
    for process in processes:
        out, err = process.communicate(timeout=120)
        assert process.returncode == 0, err
        applied += json.loads(out.strip().splitlines()[-1])

    assert sorted(applied) == [m.revision for m in MIGRATIONS]


async def test_a_start_waits_for_the_migration_lock_and_releases_it(postgres_url: str) -> None:
    """While another session holds the lock nothing is migrated, and a finished start leaves the
    lock free for the next process although its connection stays in the pool."""
    other = create_async_engine(postgres_url, isolation_level="AUTOCOMMIT")
    db = Database(postgres_url)
    try:
        async with other.connect() as holder:
            await holder.execute(text(f"SELECT pg_advisory_lock({migrations.LOCK_KEY})"))
            start = asyncio.create_task(db.migrate())
            done, _ = await asyncio.wait({start}, timeout=2)
            assert not done
            assert await _reflect(db.engine) == {}

            await holder.execute(text(f"SELECT pg_advisory_unlock({migrations.LOCK_KEY})"))
            assert await asyncio.wait_for(start, timeout=30) == [m.revision for m in MIGRATIONS]
            free = await holder.scalar(text(f"SELECT pg_try_advisory_lock({migrations.LOCK_KEY})"))
            assert free is True
    finally:
        await db.dispose()
        await other.dispose()


async def test_a_step_holds_the_writer_lock_of_sqlite(tmp_path: Path) -> None:
    """From its first statement on, so a second process cannot start the same step beside it."""
    path = tmp_path / "work.db"
    refused: list[str] = []

    def second_writer(conn: Connection) -> None:
        other = sqlite3.connect(path, timeout=0, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            refused.append(str(exc))
        finally:
            other.close()

    db = Database(f"sqlite+aiosqlite:///{path}")
    try:
        # With the version table in place the next step has written nothing before its own code.
        await db.migrate()
        await db.migrate([*MIGRATIONS, Migration("9006_writer", "one writer", second_writer)])
    finally:
        await db.dispose()
    assert refused == ["database is locked"]


def _add_and_fail(conn: Connection) -> None:
    conn.execute(text("ALTER TABLE conversations ADD COLUMN half_done VARCHAR(10)"))
    raise RuntimeError("the step broke")


FAILING = Migration("9001_breaks", "adds a column and fails", _add_and_fail)


async def test_a_failing_migration_stops_the_start_and_names_it(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    db = Database(database_url)
    try:
        caplog.set_level(logging.ERROR, logger="work_bff.migrations")
        with pytest.raises(MigrationError, match="9001_breaks") as raised:
            await db.migrate([*MIGRATIONS, FAILING])

        assert raised.value.revision == "9001_breaks"
        assert "9001_breaks" in caplog.text
        assert await _revisions(db.engine) == [m.revision for m in MIGRATIONS]
        columns = {c[0] for c in (await _reflect(db.engine))["conversations"]["columns"]}
        assert "half_done" not in columns
    finally:
        await db.dispose()


async def test_a_failing_step_is_named_when_sqlite_has_already_rolled_back(
    tmp_path: Path,
) -> None:
    def rolls_back_and_fails(conn: Connection) -> None:
        conn.exec_driver_sql("ROLLBACK")
        raise RuntimeError("the database ended the transaction")

    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'work.db'}")
    try:
        with pytest.raises(MigrationError, match="9003_rolls_back"):
            await db.migrate(
                [*MIGRATIONS, Migration("9003_rolls_back", "rolls back", rolls_back_and_fails)]
            )
    finally:
        await db.dispose()


async def test_a_lost_connection_still_names_the_revision_and_frees_the_lock(
    postgres_url: str,
) -> None:
    def loses_the_connection(conn: Connection) -> None:
        conn.execute(text("SELECT pg_terminate_backend(pg_backend_pid())"))

    db = Database(postgres_url)
    try:
        with pytest.raises(MigrationError, match="9004_disconnect"):
            await db.migrate(
                [*MIGRATIONS, Migration("9004_disconnect", "loses it", loses_the_connection)]
            )
        # The lock went with the connection: the next start does not wait for it.
        assert await asyncio.wait_for(db.migrate(), timeout=30) == []
    finally:
        await db.dispose()


async def test_a_failing_lock_release_does_not_replace_the_error_of_the_migration(
    postgres_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = migrations.LOCK_KEY

    def fails_and_breaks_the_unlock(conn: Connection) -> None:
        monkeypatch.setattr(migrations, "LOCK_KEY", "no_such_key")
        raise RuntimeError("the step broke")

    db = Database(postgres_url)
    try:
        with pytest.raises(MigrationError, match="9005_unlock"):
            await db.migrate(
                [*MIGRATIONS, Migration("9005_unlock", "no unlock", fails_and_breaks_the_unlock)]
            )
        monkeypatch.setattr(migrations, "LOCK_KEY", key)
        # The connection was closed instead, which released the lock: no wait for it.
        assert await asyncio.wait_for(db.migrate(), timeout=30) == []
    finally:
        await db.dispose()


async def test_a_failing_baseline_leaves_an_empty_database_without_a_version(
    database_url: str,
) -> None:
    def broken(conn: Connection) -> None:
        conn.execute(text("CREATE TABLE half_table (id INTEGER)"))
        raise RuntimeError("no")

    db = Database(database_url)
    try:
        with pytest.raises(MigrationError, match="0000_first"):
            await db.migrate([Migration("0000_first", "breaks", broken)])
        assert await _reflect(db.engine) == {}
    finally:
        await db.dispose()


async def test_a_database_newer_than_the_image_stops_the_start(database_url: str) -> None:
    db = Database(database_url)
    try:
        await db.migrate([*MIGRATIONS, Migration("9002_later", "of a newer image", lambda c: None)])

        with pytest.raises(SchemaTooNewError) as raised:
            await db.migrate()

        message = str(raised.value)
        assert "9002_later" in message
        assert "newer than this image" in message
        assert HEAD in message
    finally:
        await db.dispose()


async def test_a_gap_in_the_applied_revisions_stops_the_start(database_url: str) -> None:
    db = Database(database_url)
    try:
        await db.migrate()
        async with db.engine.begin() as conn:
            await conn.execute(
                delete(schema_version).where(schema_version.c.revision == MIGRATIONS[0].revision)
            )

        with pytest.raises(MigrationError, match=MIGRATIONS[0].revision):
            await db.migrate()
    finally:
        await db.dispose()


def test_the_start_stops_on_a_database_newer_than_the_image(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path / 'newer.db'}"

    async def stamp() -> None:
        db = Database(url)
        try:
            await db.migrate([*MIGRATIONS, Migration("9002_later", "newer", lambda c: None)])
        finally:
            await db.dispose()

    asyncio.run(stamp())
    with pytest.raises(SchemaTooNewError, match="9002_later"):
        make_client(database_url=url)


def test_the_start_stops_on_a_failing_migration(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(migrations, "MIGRATIONS", (*MIGRATIONS, FAILING))
    with pytest.raises(MigrationError, match="9001_breaks"):
        make_client()


async def test_the_tool_choice_step_keeps_saved_defaults_and_marks_what_is_a_choice(
    database_url: str,
) -> None:
    step = next(i for i, m in enumerate(MIGRATIONS) if m.revision == "0006_add_tool_choice")
    db = Database(database_url)
    try:
        await db.migrate(MIGRATIONS[:step])
        t = baseline.metadata.tables
        servers = {
            "on": (True, {}),
            "off": (False, {}),
            "search": (False, {"catalogue": {"entry": "websearch.web"}}),
        }
        # Of every server one person saved what the administrator's default says, one the other.
        saved = {
            (sub, key): (sub == "same") == on
            for sub in ("same", "other")
            for key, (on, _) in servers.items()
        }
        async with db.engine.begin() as conn:
            for key, (default_on, config) in servers.items():
                await conn.execute(
                    insert(t["mcp_servers"]),
                    {
                        "id": key,
                        "slug": key,
                        "origin": "manual",
                        "title": key,
                        "description": "",
                        "url": "https://mcp.example.org/mcp",
                        "internal": True,
                        "mode": "forward",
                        "mode_hint": "forward",
                        "max_class": "internal",
                        "state": "approved",
                        "health": "unknown",
                        "health_detail": "",
                        "default_on": default_on,
                        "access": "all",
                        "roles": [],
                        "instructions_mode": "use",
                        "instructions_text": "",
                        "config": config,
                        "identity_headers": False,
                        "key_header": "",
                        "key_scheme": "bearer",
                        "key_scope": "admin",
                        "created_at": MOMENT,
                        "updated_at": MOMENT,
                    },
                )
            for (sub, key), on in saved.items():
                await conn.execute(
                    insert(t["mcp_person_defaults"]), {"sub": sub, "server_id": key, "on": on}
                )
            await conn.execute(
                insert(t["conversations"]),
                {
                    "id": "c",
                    "owner": "same",
                    "title": "",
                    "created_at": MOMENT,
                    "updated_at": MOMENT,
                },
            )

        await db.migrate()

        async with db.sessionmaker() as session:
            kept = {
                (d.sub, d.server_id): (d.on, d.explicit)
                for d in await session.scalars(select(McpPersonDefault))
            }
            conversation = await session.get(Conversation, "c")
            server = await session.get(McpServer, "on")
        # Nothing is removed. Only what differs from the default is a choice for certain.
        assert {k: on for k, (on, _) in kept.items()} == saved
        assert {k for k, (_, explicit) in kept.items() if explicit} == {
            k for k in saved if k[0] == "other"
        }
        assert conversation is not None
        assert (conversation.tools_auto, conversation.tools_own) == (False, True)
        assert server is not None and server.auto_pick is True
    finally:
        await db.dispose()


async def test_the_traces_of_earlier_answers_are_taken_over(database_url: str) -> None:
    """Each once, also where two messages share a trace, so that they can still be deleted."""
    step = next(i for i, m in enumerate(MIGRATIONS) if m.revision == "0017_add_trace_deletions")
    db = Database(database_url)
    try:
        await db.migrate(MIGRATIONS[:step])
        t = baseline.metadata.tables
        async with db.engine.begin() as conn:
            for conversation in ("a", "b"):
                await conn.execute(
                    insert(t["conversations"]),
                    {
                        "id": conversation,
                        "owner": "anna",
                        "title": "",
                        "created_at": MOMENT,
                        "updated_at": MOMENT,
                    },
                )
            answers = [("a", "1" * 32), ("a", "1" * 32), ("a", None), ("b", "2" * 32)]
            for position, (conversation, trace_id) in enumerate(answers):
                message = {
                    "id": f"m{position}",
                    "conversation_id": conversation,
                    "position": position,
                    "role": "assistant",
                    "content": "",
                    "status": "complete",
                    "created_at": MOMENT,
                }
                await conn.execute(insert(t["messages"]), message)
                if trace_id is not None:
                    await conn.exec_driver_sql(
                        f"UPDATE messages SET trace_id = '{trace_id}' "  # noqa: S608
                        f"WHERE id = 'm{position}'"
                    )
        await db.migrate()
        async with db.sessionmaker() as session, session.begin():
            await session.execute(delete(Conversation).where(Conversation.id == "b"))
        async with db.sessionmaker() as session:
            kept = {
                row.trace_id: (row.conversation_id, row.measures_only, row.step)
                for row in await session.scalars(select(ConversationTrace))
            }
            conversation = await session.get(Conversation, "a")
        assert kept == {"1" * 32: ("a", False, 1), "2" * 32: (None, False, 1)}
        assert conversation is not None and conversation.debug_excluded is False
    finally:
        await db.dispose()


def test_the_chain_is_numbered_without_a_gap_and_complete() -> None:
    revisions = [m.revision for m in MIGRATIONS]
    assert [int(r.split("_", 1)[0]) for r in revisions] == list(range(len(revisions)))
    assert revisions[0] == baseline.MIGRATION.revision
    # A file mNNNN_<what>.py that was not appended to MIGRATIONS would never run.
    package = Path(migrations.__file__).parent
    assert {f.stem[1:] for f in package.glob("m[0-9]*.py")} == set(revisions[1:])


def _ddl(metadata: MetaData) -> str:
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    statements: list[str] = []
    for table in sorted(metadata.tables.values(), key=lambda t: t.name):
        statements.append(str(CreateTable(table).compile(dialect=dialect)))
        statements += sorted(str(CreateIndex(i).compile(dialect=dialect)) for i in table.indexes)
    return "\n".join(statements)


def test_the_baseline_is_frozen() -> None:
    """A database that has passed the baseline never runs it again, so a change there would
    not reach it, and no comparison of schemas would notice: add a migration instead. Should
    only SQLAlchemy render the same schema differently, take the new digest."""
    assert hashlib.sha256(_ddl(baseline.metadata).encode()).hexdigest() == BASELINE_DIGEST


def test_the_docs_name_the_upgrade_and_the_return() -> None:
    development = (ROOT / "docs" / "development.md").read_text(encoding="utf-8")
    work_bff = (ROOT / "docs" / "work-bff.md").read_text(encoding="utf-8")
    assert "### work-db migrations" in development
    assert "return to the previous version" in development
    assert "development.md#work-db-migrations" in work_bff
