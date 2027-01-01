"""`conversation_traces`: every trace of a conversation until the receiver has deleted it
(`work_bff.trace_deletions`), with the traces of the answers that exist.
`conversations.debug_excluded` and `trace_settings.exclusion`: conversations taken out of debug of
all, and whether people may do that."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Connection,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    false,
    true,
)
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    metadata = MetaData()
    Table("conversations", metadata, Column("id", String(36), primary_key=True))
    Table(
        "conversation_traces",
        metadata,
        Column("trace_id", String(32), primary_key=True),
        Column(
            "conversation_id",
            String(36),
            ForeignKey("conversations.id", ondelete="SET NULL"),
            index=True,
            nullable=True,
        ),
        Column("measures_only", Boolean, nullable=False),
        Column("step", Integer, nullable=False),
        Column("tries", Integer, nullable=False),
        Column("due_at", BigInteger, nullable=False),
    ).create(conn)
    conn.exec_driver_sql(
        # Whether debug was on for an answer from before is not looked into: it counts as if.
        "INSERT INTO conversation_traces "
        "(trace_id, conversation_id, measures_only, step, tries, due_at) "
        "SELECT trace_id, MIN(conversation_id), FALSE, 1, 0, 0 FROM messages "
        "WHERE trace_id IS NOT NULL GROUP BY trace_id"
    )
    for table, column in (
        (
            "conversations",
            Column("debug_excluded", Boolean, nullable=False, server_default=false()),
        ),
        ("trace_settings", Column("exclusion", Boolean, nullable=False, server_default=true())),
    ):
        added = CreateColumn(column).compile(dialect=conn.dialect)
        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {added}")


MIGRATION = Migration("0017_add_trace_deletions", "add the traces still to be deleted", _apply)
