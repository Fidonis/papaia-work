"""`trace_debug_own` and `messages.trace_debug_id`: debug a person switched on for own conversations
(`work_bff.trace_debug`). The table stays empty until somebody does; no existing row changes."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    Connection,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
)
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    metadata = MetaData()
    Table("conversations", metadata, Column("id", String(36), primary_key=True))
    Table(
        "trace_debug_own",
        metadata,
        Column("id", String(36), primary_key=True),
        Column("owner", String(255), nullable=False, index=True),
        Column(
            "conversation_id",
            String(36),
            ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
        Column(
            "all_id",
            String(36),
            ForeignKey("trace_debug_own.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
        Column("number", String(8), nullable=True, unique=True),
        Column("period", Integer, nullable=False),
        Column("started_at", DateTime(timezone=True), nullable=False),
        Column("expires_at", BigInteger, nullable=False),
        Column("ended_at", DateTime(timezone=True), nullable=True),
    ).create(conn)
    column = CreateColumn(Column("trace_debug_id", String(36), nullable=True)).compile(
        dialect=conn.dialect
    )
    conn.exec_driver_sql(f"ALTER TABLE messages ADD COLUMN {column}")


MIGRATION = Migration("0013_add_own_trace_debug", "add debug of own conversations", _apply)
