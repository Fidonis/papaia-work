"""`messages.data_class`, the data class of a message (`work_bff.trace_content`), and
`trace_debug_central.max_class`, the highest class a release shows. Nobody knows the first of the
rows from before; they keep both empty."""

from __future__ import annotations

from sqlalchemy import Column, Connection, String
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    for table, name in (("messages", "data_class"), ("trace_debug_central", "max_class")):
        column = CreateColumn(Column(name, String(32), nullable=True)).compile(dialect=conn.dialect)
        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column}")


MIGRATION = Migration("0016_add_content_classes", "add the classes of traced content", _apply)
