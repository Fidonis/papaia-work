"""`presets`, `preset_versions` and `conversation_presets`: instructions, tools and model under
one name, and the version a conversation was started with. All three start empty."""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Column,
    Connection,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
)

from work_bff.migrations.model import Migration


def _apply(conn: Connection) -> None:
    metadata = MetaData()
    # Only named as the target of a foreign key; it exists since the baseline.
    Table("conversations", metadata, Column("id", String(36), primary_key=True))
    presets = Table(
        "presets",
        metadata,
        Column("id", String(120), primary_key=True),
        Column("owner", String(255), nullable=True, index=True),
        Column("source_type", String(16), nullable=False),
        Column("source_name", String(120), nullable=False),
        Column("state", String(16), nullable=False),
        Column("roles", JSON, nullable=False),
        Column("current_version_id", String(36), nullable=False),
        Column("source_version_id", String(36), nullable=True),
        Column("base_version_id", String(36), nullable=True),
        Column("removed_at", DateTime(timezone=True), nullable=True),
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("updated_at", DateTime(timezone=True), nullable=False),
    )
    versions = Table(
        "preset_versions",
        metadata,
        Column("id", String(36), primary_key=True),
        Column(
            "preset_id",
            String(120),
            ForeignKey("presets.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        Column("number", Integer, nullable=False),
        Column("label", String(40), nullable=False),
        Column("content", JSON, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False),
    )
    chosen = Table(
        "conversation_presets",
        metadata,
        Column(
            "conversation_id",
            String(36),
            ForeignKey("conversations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        Column("preset_id", String(120), nullable=False),
        Column(
            "version_id",
            String(36),
            ForeignKey("preset_versions.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        Column("left_out", JSON, nullable=False),
        Column("left_out_other", Integer, nullable=False),
        Column("model_left_out", String(200), nullable=True),
    )
    for table in (presets, versions, chosen):
        table.create(conn)


MIGRATION = Migration("0005_add_presets", "add presets and their versions", _apply)
