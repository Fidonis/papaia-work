"""`trace_settings` and `messages.trace_period`: the mode of the traces for the installation and the
period an answer's trace belongs to (`work_bff.trace_mode`). The table stays empty until the mode is
changed; no existing row changes."""

from __future__ import annotations

from sqlalchemy import Column, Connection, DateTime, Integer, MetaData, String, Table
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    Table(
        "trace_settings",
        MetaData(),
        Column("id", Integer, primary_key=True, autoincrement=False),
        Column("mode", String(16), nullable=False),
        Column("period", Integer, nullable=False),
        Column("changed_at", DateTime(timezone=True), nullable=False),
    ).create(conn)
    column = CreateColumn(Column("trace_period", Integer, nullable=True)).compile(
        dialect=conn.dialect
    )
    conn.exec_driver_sql(f"ALTER TABLE messages ADD COLUMN {column}")


MIGRATION = Migration("0012_add_trace_settings", "add the mode of the traces", _apply)
