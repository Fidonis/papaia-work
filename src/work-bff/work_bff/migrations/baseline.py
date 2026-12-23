"""The schema of work-db as releases 0.4.1 and 0.5.0 left it, frozen: never change this file.

The first revision of the chain. On an empty database it creates these tables; on a database of
0.1.0 to 0.5.0, which has no version yet, it adds only the tables that are missing (an earlier
release added tables, never columns) and touches no row, so the database is adopted as it is.
Every later change of the schema is a migration of its own: a database that has passed this
revision never runs it again.
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Connection,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
)

from work_bff.migrations.model import Migration

metadata = MetaData()

Table(
    "conversations",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("owner", String(255), nullable=False, index=True),
    Column("title", String(200), nullable=False),
    Column("model", String(200), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, index=True),
)

Table(
    "dashboards",
    metadata,
    Column("sub", String(255), primary_key=True),
    Column("data", JSON, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

Table(
    "erasure_state",
    metadata,
    Column("module", String(40), primary_key=True),
    Column("applied_seq", BigInteger, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

Table(
    "mail_accounts",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("owner", String(255), nullable=False, index=True),
    Column("kind", String(16), nullable=False),
    Column("label", String(200), nullable=False),
    Column("address", String(320), nullable=False),
    Column("sender_name", String(200), nullable=False),
    Column("settings", JSON, nullable=False),
    Column("secrets", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

Table(
    "mcp_oauth_clients",
    metadata,
    Column("issuer", String(500), primary_key=True),
    Column("kind", String(16), nullable=False),
    Column("client_id", String(500), nullable=False),
    Column("secrets", Text, nullable=True),
    Column("auth_method", String(32), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

Table(
    "mcp_servers",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("slug", String(40), nullable=False, unique=True),
    Column("origin", String(200), nullable=False),
    Column("source_key", String(200), nullable=True, index=True),
    Column("title", String(200), nullable=False),
    Column("description", Text, nullable=False),
    Column("url", String(500), nullable=False),
    Column("internal", Boolean, nullable=False),
    Column("mode", String(16), nullable=False),
    Column("mode_hint", String(16), nullable=False),
    Column("audience", String(200), nullable=True),
    Column("max_class", String(32), nullable=False),
    Column("state", String(16), nullable=False, index=True),
    Column("health", String(16), nullable=False),
    Column("health_detail", String(200), nullable=False),
    Column("checked_at", DateTime(timezone=True), nullable=True),
    Column("default_on", Boolean, nullable=False),
    Column("access", String(16), nullable=False),
    Column("roles", JSON, nullable=False),
    Column("instructions_mode", String(16), nullable=False),
    Column("instructions_text", Text, nullable=False),
    Column("instructions_hash", String(64), nullable=True),
    Column("config", JSON, nullable=False),
    Column("secrets", Text, nullable=True),
    Column("approved_by", String(255), nullable=True),
    Column("approved_at", DateTime(timezone=True), nullable=True),
    Column("removed_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

Table(
    "me_receipts",
    metadata,
    Column("receipt_id", String(64), primary_key=True),
    Column("sub", String(255), nullable=False, index=True),
    Column("operation_id", String(64), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("target", String(128), nullable=False),
    Column("deleted", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

Table(
    "me_requests",
    metadata,
    Column("sub", String(255), primary_key=True),
    Column("method", String(8), primary_key=True),
    Column("path", String(255), primary_key=True),
    Column("key", String(36), primary_key=True),
    Column("body_hash", String(64), nullable=False),
    Column("done", Boolean, nullable=False),
    Column("status", Integer, nullable=True),
    Column("response", JSON, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, index=True),
)

Table(
    "preferences",
    metadata,
    Column("sub", String(255), primary_key=True),
    Column("data", JSON, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

Table(
    "web_sessions",
    metadata,
    Column("id_hash", String(64), primary_key=True),
    Column("sub", String(255), nullable=False, index=True),
    Column("name", String(255), nullable=False),
    Column("email", String(255), nullable=False),
    Column("roles", JSON, nullable=False),
    Column("csrf_token", String(64), nullable=False),
    Column("tokens", Text, nullable=True),
    Column("sid", String(255), nullable=True, index=True),
    Column("refresh_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("last_seen_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
)

Table(
    "analyses",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("owner", String(255), nullable=False, index=True),
    Column("title", String(200), nullable=False),
    Column(
        "conversation_id",
        String(36),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    Column("source_kind", String(32), nullable=False),
    Column("source_name", String(255), nullable=False),
    Column("source_size", Integer, nullable=False),
    Column("source_info", JSON, nullable=False),
    Column("columns", JSON, nullable=False),
    Column("row_count", Integer, nullable=False),
    Column("rows", JSON, nullable=False),
    Column("view", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, index=True),
)

Table(
    "conversation_classes",
    metadata,
    Column(
        "conversation_id",
        String(36),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("data_class", String(32), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

Table(
    "conversation_servers",
    metadata,
    Column(
        "conversation_id",
        String(36),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "server_id", String(36), ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    ),
    Column("tools", JSON, nullable=True),
)

Table(
    "mail_conversations",
    metadata,
    Column(
        "account_id",
        String(36),
        ForeignKey("mail_accounts.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "conversation_id",
        String(36),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    Column("owner", String(255), nullable=False, index=True),
)

Table(
    "mail_seen",
    metadata,
    Column(
        "account_id",
        String(36),
        ForeignKey("mail_accounts.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("uid", String(255), primary_key=True),
    Column("seen_at", DateTime(timezone=True), nullable=False),
)

Table(
    "mcp_access_grants",
    metadata,
    Column(
        "server_id", String(36), ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    ),
    Column("sub", String(255), primary_key=True),
    Column("granted_by", String(255), nullable=False),
    Column("granted_at", DateTime(timezone=True), nullable=False),
)

Table(
    "mcp_access_requests",
    metadata,
    Column("id", String(36), primary_key=True),
    Column(
        "server_id",
        String(36),
        ForeignKey("mcp_servers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("sub", String(255), nullable=False, index=True),
    Column("name", String(255), nullable=False),
    Column("reason", Text, nullable=False),
    Column("state", String(16), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("decided_by", String(255), nullable=True),
    Column("decided_at", DateTime(timezone=True), nullable=True),
)

Table(
    "mcp_credentials",
    metadata,
    Column("sub", String(255), primary_key=True),
    Column(
        "server_id", String(36), ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    ),
    Column("kind", String(8), nullable=False),
    Column("secrets", Text, nullable=False),
    Column("account", String(255), nullable=False),
    Column("scopes", String(1000), nullable=False),
    Column("connected_at", DateTime(timezone=True), nullable=False),
    Column("last_used_at", DateTime(timezone=True), nullable=True),
)

Table(
    "mcp_person_defaults",
    metadata,
    Column("sub", String(255), primary_key=True),
    Column(
        "server_id", String(36), ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    ),
    Column("on", Boolean, nullable=False),
)

Table(
    "mcp_tools",
    metadata,
    Column(
        "server_id", String(36), ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    ),
    Column("name", String(128), primary_key=True),
    Column("title", String(200), nullable=False),
    Column("description", Text, nullable=False),
    Column("input_schema", JSON, nullable=False),
    Column("output_schema", JSON, nullable=True),
    Column("annotations", JSON, nullable=False),
    Column("access", String(8), nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("fingerprint", String(64), nullable=True),
    Column("approved_by", String(255), nullable=True),
    Column("approved_at", DateTime(timezone=True), nullable=True),
    Column("seen", JSON, nullable=False),
    Column("seen_fingerprint", String(64), nullable=False),
    Column("seen_at", DateTime(timezone=True), nullable=False),
)

Table(
    "messages",
    metadata,
    Column("id", String(36), primary_key=True),
    Column(
        "conversation_id",
        String(36),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("position", Integer, nullable=False),
    Column("role", String(16), nullable=False),
    Column("content", Text, nullable=False),
    Column("reasoning", Text, nullable=True),
    Column("status", String(16), nullable=False),
    Column("error", String(64), nullable=True),
    Column("model", String(200), nullable=True),
    Column("prompt_tokens", Integer, nullable=True),
    Column("completion_tokens", Integer, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

Table(
    "message_tools",
    metadata,
    Column("id", String(36), primary_key=True),
    Column(
        "message_id",
        String(36),
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("position", Integer, nullable=False),
    Column("server_id", String(36), nullable=True),
    Column("server_title", String(200), nullable=False),
    Column("tool", String(128), nullable=False),
    Column("tool_title", String(200), nullable=False),
    Column("access", String(8), nullable=False),
    Column("external", Boolean, nullable=False),
    Column("data_class", String(32), nullable=False),
    Column("status", String(16), nullable=False),
    Column("error", String(64), nullable=True),
    Column("arguments", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

Table(
    "pending_actions",
    metadata,
    Column("id", String(36), primary_key=True),
    Column(
        "conversation_id",
        String(36),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("owner", String(255), nullable=False, index=True),
    Column(
        "message_tool_id",
        String(36),
        ForeignKey("message_tools.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    Column("server_id", String(36), nullable=False),
    Column("tool", String(128), nullable=False),
    Column("call_id", String(128), nullable=False),
    Column("arguments", JSON, nullable=False),
    Column("model", String(200), nullable=False),
    Column("context", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


def _apply(conn: Connection) -> None:
    metadata.create_all(conn, checkfirst=True)


MIGRATION = Migration("0000_baseline_041", "the schema of 0.4.1 and 0.5.0", _apply)
