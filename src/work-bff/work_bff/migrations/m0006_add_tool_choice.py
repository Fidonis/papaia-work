"""The automatic choice of tool servers: `conversations.tools_auto` (the mode, off for every
conversation there is), `conversations.tools_own` (the person has made their own selection there;
so it counts for every conversation there is), `mcp_servers.auto_pick` (false: an administrator
keeps the server out of the choice), `messages.tool_picks` (what was chosen for an answer) and
`mcp_person_defaults.explicit`.

A person's stored default counts as their own choice from now on: a server set to off is never
chosen. "Save as my default" used to store every server, also where it said what the
administrator's default says. Such a value cannot be told from a choice, so it must not get that
new meaning by itself. No row is removed: `explicit` is true where the value differs from the
administrator's default, which only a choice does, and false for the rest
(`McpService.defaults`)."""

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
    false,
    select,
    true,
    update,
)
from sqlalchemy.schema import CreateColumn

from work_bff.migrations.model import Migration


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
    _add(
        conn,
        "mcp_person_defaults",
        Column("explicit", Boolean, nullable=False, server_default=false()),
    )

    metadata = MetaData()
    servers = Table(
        "mcp_servers",
        metadata,
        Column("id", String(36), primary_key=True),
        Column("default_on", Boolean),
    )
    defaults = Table(
        "mcp_person_defaults",
        metadata,
        Column("sub", String(255), primary_key=True),
        Column("server_id", String(36), primary_key=True),
        Column("on", Boolean),
        Column("explicit", Boolean),
    )
    for server_id, default_on in conn.execute(select(servers.c.id, servers.c.default_on)).all():
        conn.execute(
            update(defaults)
            .where(defaults.c.server_id == server_id, defaults.c["on"] != default_on)
            .values(explicit=True)
        )


MIGRATION = Migration("0006_add_tool_choice", "add the automatic choice of tool servers", _apply)
