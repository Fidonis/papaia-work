"""The conversation search (`work_bff.search`) and the paged conversation list.

On PostgreSQL: the extension pg_trgm (trusted, so the owner of the database may create it), the
stored column messages.search_vector with the German and English word forms of a message's first
100,000 characters, or of its first 37,500 where those are more than 150,000 bytes, so that no
message passes the 1 MB of a tsvector (without positions, which the search does not use), a GIN
index on it and one on the content for parts of words and numbers. Building them reads every
message, which takes a while on a large database. On both: the index the list's pages are read by.
"""

from __future__ import annotations

from sqlalchemy import Connection

from work_bff.migrations.model import Migration

_WORD_TEXT = (
    "left(content, CASE WHEN octet_length(left(content, 100000)) > 150000 "
    "THEN 37500 ELSE 100000 END)"
)
_POSTGRESQL = (
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",
    "ALTER TABLE messages ADD COLUMN search_vector tsvector GENERATED ALWAYS AS "
    f"(strip(to_tsvector('german'::regconfig, {_WORD_TEXT})) || "
    f"strip(to_tsvector('english'::regconfig, {_WORD_TEXT}))) STORED",
    "CREATE INDEX ix_messages_search_vector ON messages USING gin (search_vector)",
    "CREATE INDEX ix_messages_content_trgm ON messages USING gin (content gin_trgm_ops)",
)


def _apply(conn: Connection) -> None:
    conn.exec_driver_sql(
        "CREATE INDEX ix_conversations_owner_updated ON conversations (owner, updated_at, id)"
    )
    if conn.dialect.name == "postgresql":
        for statement in _POSTGRESQL:
            conn.exec_driver_sql(statement)


MIGRATION = Migration("0003_add_conversation_search", "add the conversation search", _apply)
