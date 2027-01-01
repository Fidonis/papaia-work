"""`messages.rating`: how the person rated an answer (`work_bff.ratings`); empty for every existing
row and without a receiver of ratings."""

from __future__ import annotations

from sqlalchemy import Column, Connection, String
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    column = CreateColumn(Column("rating", String(8), nullable=True)).compile(dialect=conn.dialect)
    conn.exec_driver_sql(f"ALTER TABLE messages ADD COLUMN {column}")


MIGRATION = Migration("0015_add_message_rating", "add the rating of an answer to messages", _apply)
