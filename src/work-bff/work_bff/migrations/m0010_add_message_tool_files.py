"""`message_tool_files`: the files a tool call produced, kept for the person to download.
New table only; no existing row changes."""

from __future__ import annotations

from sqlalchemy import (
    Column,
    Connection,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
)

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    metadata = MetaData()
    # Only named as targets of foreign keys; they exist since the baseline.
    Table("conversations", metadata, Column("id", String(36), primary_key=True))
    Table("message_tools", metadata, Column("id", String(36), primary_key=True))
    files = Table(
        "message_tool_files",
        metadata,
        Column("id", String(36), primary_key=True),
        Column(
            "message_tool_id",
            String(36),
            ForeignKey("message_tools.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        Column(
            "conversation_id",
            String(36),
            ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        Column("position", Integer, nullable=False),
        Column("name", String(255), nullable=False),
        Column("media_type", String(128), nullable=False),
        Column("size", Integer, nullable=False),
        Column("sha256", String(64), nullable=False),
        Column("data_class", String(32), nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("data", LargeBinary, nullable=False),
    )
    files.create(conn)


MIGRATION = Migration("0010_add_message_tool_files", "add files that tool calls produced", _apply)
