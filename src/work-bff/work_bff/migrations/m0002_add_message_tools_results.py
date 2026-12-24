"""`message_tools.call_name` and `message_tools.result`: what a later step of a conversation
needs to send an earlier tool call with its result again. Empty for every existing row."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Column, Connection, String, Text
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    columns: tuple[Column[Any], ...] = (
        Column("call_name", String(64), nullable=True),
        Column("result", Text, nullable=True),
    )
    for column in columns:
        definition = CreateColumn(column).compile(dialect=conn.dialect)
        conn.exec_driver_sql(f"ALTER TABLE message_tools ADD COLUMN {definition}")


MIGRATION = Migration(
    "0002_add_message_tools_results", "add message_tools.call_name and .result", _apply
)
