"""`conversations.without_memory`: the person holds the memory of the platform out of this
conversation; false for every existing row."""

from __future__ import annotations

from sqlalchemy import Boolean, Column, Connection, false
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    column = CreateColumn(Column("without_memory", Boolean, nullable=False, server_default=false()))
    conn.exec_driver_sql(
        f"ALTER TABLE conversations ADD COLUMN {column.compile(dialect=conn.dialect)}"
    )


MIGRATION = Migration(
    "0008_add_conversation_without_memory", "add conversations.without_memory", _apply
)
