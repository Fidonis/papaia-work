"""`projects`, `project_files` and `conversation_projects`: chats of one topic with instructions
and files of their own. New tables only; no existing row changes."""

from __future__ import annotations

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

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    metadata = MetaData()
    # Only named as the target of a foreign key; it exists since the baseline.
    Table("conversations", metadata, Column("id", String(36), primary_key=True))
    projects = Table(
        "projects",
        metadata,
        Column("id", String(36), primary_key=True),
        Column("owner", String(255), nullable=False, index=True),
        Column("name", String(200), nullable=False),
        Column("instructions", Text, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("updated_at", DateTime(timezone=True), nullable=False),
    )
    files = Table(
        "project_files",
        metadata,
        Column("id", String(36), primary_key=True),
        Column(
            "project_id",
            String(36),
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        Column("name", String(255), nullable=False),
        Column("media_type", String(128), nullable=False),
        Column("size", Integer, nullable=False),
        Column("pages", Integer, nullable=True),
        Column("truncated", Boolean, nullable=False),
        Column("text_chars", Integer, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("text", Text, nullable=False),
        Column("data", LargeBinary, nullable=False),
        Column("page_offsets", JSON, nullable=True),
    )
    memberships = Table(
        "conversation_projects",
        metadata,
        Column(
            "conversation_id",
            String(36),
            ForeignKey("conversations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        Column(
            "project_id",
            String(36),
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    for table in (projects, files, memberships):
        table.create(conn)


MIGRATION = Migration("0009_add_projects", "add projects, their files and their chats", _apply)
