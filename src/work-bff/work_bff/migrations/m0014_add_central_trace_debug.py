"""`trace_debug_central`: requests for debug of all conversations and what became of them
(`work_bff.trace_central`). A new table only; no existing row changes."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Connection,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Text,
)

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    Table(
        "trace_debug_central",
        MetaData(),
        Column("id", String(36), primary_key=True),
        Column("reason", Text, nullable=False),
        Column("requested_by", String(255), nullable=True),
        Column("requested_by_name", String(255), nullable=True),
        Column("requested_at", DateTime(timezone=True), nullable=False),
        Column("approved_by", String(255), nullable=True),
        Column("approved_by_name", String(255), nullable=True),
        Column("approved_at", DateTime(timezone=True), nullable=True),
        Column("self_approved", Boolean, nullable=False),
        Column("period", Integer, nullable=True),
        Column("expires_at", BigInteger, nullable=True),
        Column("ended_at", DateTime(timezone=True), nullable=True),
        Column("ended", String(16), nullable=True),
        Column("ended_by", String(255), nullable=True),
    ).create(conn)


MIGRATION = Migration("0014_add_central_trace_debug", "add debug of all conversations", _apply)
