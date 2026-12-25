"""The search in the files of a conversation: where the pages of a file start, the state of its
search by meaning, and `file_vectors` with the vectors of its passages. Existing files keep NULL:
their pages are not known, and their vectors are made in the background."""

from __future__ import annotations

from typing import Any

from sqlalchemy import (
    JSON,
    Column,
    Connection,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
)
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    columns: tuple[Column[Any], ...] = (
        Column("page_offsets", JSON, nullable=True),
        Column("search_state", String(16), nullable=True),
        Column("search_done", Integer, nullable=True),
        Column("search_total", Integer, nullable=True),
        Column("search_model", String(200), nullable=True),
    )
    for column in columns:
        definition = CreateColumn(column).compile(dialect=conn.dialect)
        conn.exec_driver_sql(f"ALTER TABLE message_files ADD COLUMN {definition}")
    metadata = MetaData()
    # Only named as the target of the foreign key; it exists since 0004.
    Table("message_files", metadata, Column("id", String(36), primary_key=True))
    vectors = Table(
        "file_vectors",
        metadata,
        Column(
            "file_id",
            String(36),
            ForeignKey("message_files.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        Column("first", Integer, primary_key=True, autoincrement=False),
        Column("count", Integer, nullable=False),
        Column("data", LargeBinary, nullable=False),
    )
    vectors.create(conn)


MIGRATION = Migration("0007_add_file_search", "add file_vectors and the search columns", _apply)
