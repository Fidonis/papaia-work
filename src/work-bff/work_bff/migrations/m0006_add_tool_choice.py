"""The automatic choice of tool servers: `conversations.tools_auto` (the mode, off for every
conversation there is), `conversations.tools_own` (the person has made their own selection there;
so it counts for every conversation there is), `mcp_servers.auto_pick` (false: an administrator
keeps the server out of the choice) and `messages.tool_picks` (what was chosen for an answer).

A person's stored default counts as their own choice from now on: a server set to off is never
chosen. "Save as my default" used to store every server, also where it said what the
administrator's default says. Such rows had no effect and go, so they do not stand in the way of
the choice. Those of the web search of the core stay: switched off means off there."""

from __future__ import annotations

from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Connection,
    MetaData,
    String,
    Table,
    delete,
    false,
    select,
    true,
)
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration

# The id of the core's catalogue entry of the web search (`WORK_WEB_SEARCH_SERVER`).
_WEB_SEARCH = "websearch.web"


def _add(conn: Connection, table: str, column: Column[Any]) -> None:
    definition = CreateColumn(column).compile(dialect=conn.dialect)
    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {definition}")


def _apply(conn: Connection) -> None:
    _add(
        conn, "conversations", Column("tools_auto", Boolean, nullable=False, server_default=false())
    )
    _add(conn, "conversations", Column("tools_own", Boolean, nullable=False, server_default=true()))
    _add(conn, "mcp_servers", Column("auto_pick", Boolean, nullable=False, server_default=true()))
    _add(conn, "messages", Column("tool_picks", JSON, nullable=True))

    metadata = MetaData()
    servers = Table(
        "mcp_servers",
        metadata,
        Column("id", String(36), primary_key=True),
        Column("default_on", Boolean),
        Column("config", JSON),
    )
    defaults = Table(
        "mcp_person_defaults",
        metadata,
        Column("sub", String(255), primary_key=True),
        Column("server_id", String(36), primary_key=True),
        Column("on", Boolean),
    )
    for server_id, default_on, config in conn.execute(
        select(servers.c.id, servers.c.default_on, servers.c.config)
    ).all():
        if ((config or {}).get("catalogue") or {}).get("entry") == _WEB_SEARCH:
            continue
        conn.execute(
            delete(defaults).where(
                defaults.c.server_id == server_id, defaults.c["on"] == default_on
            )
        )


MIGRATION = Migration("0006_add_tool_choice", "add the automatic choice of tool servers", _apply)
