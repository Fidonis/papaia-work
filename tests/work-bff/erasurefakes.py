"""Rows of a person in every table of work-db that holds a subject, for the tests of the erasure
of a person, the export and the erasure journal."""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from work_bff.db import (
    Analysis,
    Conversation,
    ConversationClass,
    ConversationPreset,
    ConversationServer,
    DashboardLayout,
    MailAccount,
    MailConversation,
    MailSeen,
    McpAccessGrant,
    McpAccessRequest,
    McpCredential,
    McpPersonDefault,
    McpServer,
    McpTool,
    MeReceipt,
    MeRequest,
    Message,
    MessageTool,
    PendingAction,
    Preference,
    Preset,
    PresetVersion,
    WebSession,
    new_id,
    utcnow,
)

ANNA = "sub-anna-7f3c"
BEN = "sub-ben-91d2"


async def add_server(db: AsyncSession, slug: str, *, approved_by: str) -> str:
    server = McpServer(
        slug=slug,
        origin="manual",
        title=f"Server {slug}",
        url=f"https://{slug}.example.org/mcp",
        state="approved",
        approved_by=approved_by,
    )
    db.add(server)
    await db.flush()
    db.add(McpTool(server_id=server.id, name="search", approved_by=approved_by, enabled=True))
    return server.id


async def add_person(db: AsyncSession, sub: str, server_id: str, *, decided_by: str) -> None:
    """One row of `sub` in every table that holds a subject; decisions by `decided_by`."""
    conversation = Conversation(owner=sub, title="Angebot")
    db.add(conversation)
    await db.flush()
    db.add(ConversationClass(conversation_id=conversation.id, data_class="confidential"))
    message = Message(conversation_id=conversation.id, position=0, role="assistant")
    db.add(message)
    await db.flush()
    call = MessageTool(
        message_id=message.id,
        position=0,
        server_id=server_id,
        server_title="Server",
        tool="search",
        status="pending",
        access="write",
        arguments={"query": f"Angebote von {sub}"},
        call_name="crm__search",
        result=f"Angebot 7 an {sub}",
    )
    db.add(call)
    await db.flush()
    db.add(
        PendingAction(
            conversation_id=conversation.id,
            owner=sub,
            message_tool_id=call.id,
            server_id=server_id,
            tool="search",
            call_id="call-1",
            model="chat-large",
        )
    )
    db.add(ConversationServer(conversation_id=conversation.id, server_id=server_id))
    # A preset of their own, and the conversation that was started with it.
    preset_id, version_id = new_id(), new_id()
    db.add(
        Preset(
            id=preset_id,
            owner=sub,
            source_type="manual",
            state="enabled",
            current_version_id=version_id,
        )
    )
    await db.flush()
    text = {"title": {"de": "Angebot"}, "instructions": {"de": f"Schreibe als {sub}."}}
    db.add(PresetVersion(id=version_id, preset_id=preset_id, number=1, label="1", content=text))
    await db.flush()
    db.add(
        ConversationPreset(
            conversation_id=conversation.id, preset_id=preset_id, version_id=version_id
        )
    )
    analysis_chat = Conversation(owner=sub, title="Tabelle")
    db.add(analysis_chat)
    await db.flush()
    db.add(Analysis(owner=sub, conversation_id=analysis_chat.id, title="Umsatz"))
    account = MailAccount(owner=sub, kind="imap", address=f"{sub}@example.org", secrets="x")
    mail_chat = Conversation(owner=sub, title="Post")
    db.add_all([account, mail_chat])
    await db.flush()
    db.add(MailConversation(account_id=account.id, conversation_id=mail_chat.id, owner=sub))
    db.add(MailSeen(account_id=account.id, uid="1"))
    db.add(Preference(sub=sub, data={"notes": {"about_me": "x"}}))
    db.add(DashboardLayout(sub=sub, data={}))
    db.add(McpAccessGrant(server_id=server_id, sub=sub, granted_by=decided_by))
    db.add(
        McpAccessRequest(
            server_id=server_id,
            sub=sub,
            name=sub,
            reason="Projekt",
            state="granted",
            decided_by=decided_by,
            decided_at=utcnow(),
        )
    )
    db.add(
        McpCredential(
            sub=sub, server_id=server_id, kind="oauth", secrets="x", account=sub, scopes="read"
        )
    )
    db.add(McpPersonDefault(sub=sub, server_id=server_id, on=True))
    db.add(
        WebSession(
            id_hash=new_id(),
            sub=sub,
            email=f"{sub}@example.org",
            csrf_token="t",
            expires_at=utcnow() + timedelta(hours=1),
        )
    )
    db.add(MeRequest(sub=sub, method="POST", path="/p", key=new_id(), body_hash="h"))
    db.add(
        MeReceipt(
            receipt_id=f"rcpt-{new_id()[:8]}",
            sub=sub,
            operation_id="op-1",
            kind="erase",
            target="conversations",
            deleted=1,
        )
    )


def rows_naming(database: Path, value: str, *, skip: tuple[str, ...] = ()) -> list[str]:
    """`table.column` of every cell of work-db that holds `value`."""
    found: list[str] = []
    with sqlite3.connect(database) as conn:
        tables = [
            name
            for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            if name not in skip
        ]
        for table in tables:
            rows = conn.execute(f'SELECT * FROM "{table}"')  # noqa: S608 - names from the schema
            columns = [d[0] for d in rows.description]
            for row in rows.fetchall():
                found += [
                    f"{table}.{column}"
                    for column, cell in zip(columns, row, strict=True)
                    if cell is not None and value in str(cell)
                ]
    return found


def count(database: Path, sql: str, *params: Any) -> int:
    with sqlite3.connect(database) as conn:
        return int(conn.execute(sql, params).fetchone()[0])
