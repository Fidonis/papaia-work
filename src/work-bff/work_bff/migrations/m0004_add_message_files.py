"""`message_files`: the files a person brings to a conversation, with the text read from them.
`messages.file_notes`: what of them an answer's model call got only in part. Empty for every
existing row."""

from __future__ import annotations

from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Connection,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
)
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    metadata = MetaData()
    # Only named as the targets of the foreign keys; both exist since the baseline.
    for name in ("conversations", "messages"):
        Table(name, metadata, Column("id", String(36), primary_key=True))
    files = Table(
        "message_files",
        metadata,
        Column("id", String(36), primary_key=True),
        Column(
            "conversation_id",
            String(36),
            ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        Column(
            "message_id",
            String(36),
            ForeignKey("messages.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
        Column("position", Integer, nullable=False),
        Column("name", String(255), nullable=False),
        Column("media_type", String(128), nullable=False),
        Column("size", Integer, nullable=False),
        Column("pages", Integer, nullable=True),
        Column("truncated", Boolean, nullable=False),
        Column("text_chars", Integer, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, index=True),
        Column("text", Text, nullable=False),
        Column("data", LargeBinary, nullable=False),
    )
    files.create(conn)
    notes: Column[Any] = Column("file_notes", JSON, nullable=True)
    definition = CreateColumn(notes).compile(dialect=conn.dialect)
    conn.exec_driver_sql(f"ALTER TABLE messages ADD COLUMN {definition}")


MIGRATION = Migration("0004_add_message_files", "add message_files and messages.file_notes", _apply)
