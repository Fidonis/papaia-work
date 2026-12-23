"""`messages.edited_at`: when the person last edited a message; empty for every existing row."""

from __future__ import annotations

from sqlalchemy import Column, Connection, DateTime
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    column = CreateColumn(Column("edited_at", DateTime(timezone=True), nullable=True))
    conn.exec_driver_sql(f"ALTER TABLE messages ADD COLUMN {column.compile(dialect=conn.dialect)}")


MIGRATION = Migration("0001_add_messages_edited_at", "add messages.edited_at", _apply)
