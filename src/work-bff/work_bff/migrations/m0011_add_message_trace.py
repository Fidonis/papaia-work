"""`messages.trace_id`, `trace_span_id` and `trace_started_ns`: the trace of an answer
(`work_bff.tracing`); empty for every existing row and while no traces are sent."""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, Connection, String
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    for new in (
        Column("trace_id", String(32), nullable=True),
        Column("trace_span_id", String(16), nullable=True),
        Column("trace_started_ns", BigInteger, nullable=True),
    ):
        column = CreateColumn(new).compile(dialect=conn.dialect)
        conn.exec_driver_sql(f"ALTER TABLE messages ADD COLUMN {column}")


MIGRATION = Migration("0011_add_message_trace", "add the trace of an answer to messages", _apply)
