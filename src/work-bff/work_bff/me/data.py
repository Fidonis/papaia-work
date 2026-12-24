"""What the workplace keeps about a person: the summary, the export and the deletion of a
category, for papaia Me and for the workplace's own export.

The categories are those of the declaration: conversations, analyses and mail accounts. The
summary names counts only, never content. The export (`papaia.work-export/1`, schema
`work-export-1.json` beside this file) is built on every call and never stored.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload, undefer

from work_bff import dashboard, preferences
from work_bff.db import (
    Analysis,
    Conversation,
    ConversationClass,
    ConversationServer,
    MailAccount,
    McpAccessGrant,
    McpAccessRequest,
    McpCredential,
    McpPersonDefault,
    McpServer,
    Message,
    MessageFile,
    MessageTool,
    as_utc,
)
from work_bff.erasure.person import OWN_CONVERSATIONS, erase_category
from work_bff.me.declaration import EXPORT_FORMAT

SUMMARY_TEXTS: Mapping[str, Mapping[str, Mapping[str, str]]] = {
    "conversations": {
        "title": {"de": "Gespräche", "en": "Conversations"},
        "purpose": {
            "de": "Damit Sie frühere Gespräche mit den angehängten Dateien wieder öffnen und "
            "fortsetzen können.",
            "en": "So you can open and continue earlier conversations with the files attached "
            "to them.",
        },
        "retention": {
            "de": "Bis Sie das Gespräch löschen.",
            "en": "Until you delete the conversation.",
        },
    },
    "analyses": {
        "title": {"de": "Analysen", "en": "Analyses"},
        "purpose": {
            "de": "Damit Sie hochgeladene Tabellen mit ihrer Ansicht und dem Gespräch daneben "
            "wieder öffnen können.",
            "en": "So you can reopen uploaded tables with their view and the conversation "
            "beside them.",
        },
        "retention": {
            "de": "Bis Sie die Analyse löschen.",
            "en": "Until you delete the analysis.",
        },
    },
    "mail_accounts": {
        "title": {"de": "Postfächer", "en": "Mailboxes"},
        "purpose": {
            "de": "Damit der Arbeitsplatz Ihre Post lesen und in Ihrem Namen senden kann.",
            "en": "So the workplace can read your mail and send it in your name.",
        },
        "retention": {
            "de": "Bis Sie das Postfach entfernen. Passwörter und Schlüssel liegen "
            "verschlüsselt und werden nie ausgegeben.",
            "en": "Until you remove the mailbox. Passwords and keys are stored encrypted and "
            "never handed out.",
        },
    },
}


async def counts(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> dict[str, int]:
    async with sessionmaker() as db:
        conversations = await db.scalar(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.owner == sub, OWN_CONVERSATIONS)
        )
        analyses = await db.scalar(
            select(func.count()).select_from(Analysis).where(Analysis.owner == sub)
        )
        mail_accounts = await db.scalar(
            select(func.count()).select_from(MailAccount).where(MailAccount.owner == sub)
        )
    return {
        "conversations": int(conversations or 0),
        "analyses": int(analyses or 0),
        "mail_accounts": int(mail_accounts or 0),
    }


async def summary(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> dict[str, Any]:
    counted = await counts(sessionmaker, sub)
    return {
        "contract": 2,
        "categories": [
            {
                "id": category,
                "title": dict(texts["title"]),
                "count": counted[category],
                "data_class": "personal",
                "purpose": dict(texts["purpose"]),
                "retention": dict(texts["retention"]),
            }
            for category, texts in SUMMARY_TEXTS.items()
        ],
    }


async def export_document(
    sessionmaker: async_sessionmaker[AsyncSession], sub: str, *, person: Mapping[str, Any]
) -> dict[str, Any]:
    """Everything the workplace stores about the person (`papaia.work-export/1`)."""
    async with sessionmaker() as db:
        conversations = list(
            await db.scalars(
                select(Conversation)
                .where(Conversation.owner == sub)
                .options(selectinload(Conversation.messages))
                .order_by(Conversation.created_at)
            )
        )
        held = await db.execute(
            select(ConversationClass.conversation_id, ConversationClass.data_class)
            .join(Conversation, Conversation.id == ConversationClass.conversation_id)
            .where(Conversation.owner == sub)
        )
        classes = {conversation_id: data_class for conversation_id, data_class in held}
        analyses = list(
            await db.scalars(
                select(Analysis)
                .where(Analysis.owner == sub)
                .options(undefer(Analysis.rows))
                .order_by(Analysis.created_at)
            )
        )
        mail_accounts = list(
            await db.scalars(
                select(MailAccount).where(MailAccount.owner == sub).order_by(MailAccount.created_at)
            )
        )
    tools = await _tools(sessionmaker, sub)
    settings = await preferences.load(sessionmaker, sub)
    start_page = await dashboard.load(sessionmaker, sub)
    analysis_of = {a.conversation_id: a.id for a in analyses}
    message_index = {m.id: n for c in conversations for n, m in enumerate(c.messages)}
    files = await _files(sessionmaker, sub, message_index)
    return {
        "format": EXPORT_FORMAT,
        "exported_at": datetime.now(UTC).isoformat(),
        "person": dict(person),
        "settings": settings.model_dump(),
        # null: the default start page.
        "dashboard": start_page.model_dump() if start_page is not None else None,
        "conversations": [
            {
                "id": c.id,
                "title": c.title,
                "model": c.model,
                "analysis_id": analysis_of.get(c.id),
                # The highest data class its model requests carried; null before the first.
                "data_class": classes.get(c.id),
                "created_at": as_utc(c.created_at).isoformat(),
                "updated_at": as_utc(c.updated_at).isoformat(),
                "messages": [
                    {
                        "role": m.role,
                        "content": m.content,
                        "reasoning": m.reasoning,
                        "status": m.status,
                        "model": m.model,
                        "created_at": as_utc(m.created_at).isoformat(),
                        "edited_at": _at(m.edited_at),
                    }
                    for m in c.messages
                ],
            }
            for c in conversations
        ],
        "analyses": [
            {
                "id": a.id,
                "title": a.title,
                "conversation_id": a.conversation_id,
                "source": {"kind": a.source_kind, "name": a.source_name, **a.source_info},
                "columns": [c["name"] for c in a.columns],
                "rows": a.rows,
                "view": a.view,
                "created_at": as_utc(a.created_at).isoformat(),
            }
            for a in analyses
        ],
        "files": files,
        # Servers and names only: passwords and tokens are never exported.
        "mail_accounts": [
            {
                "id": m.id,
                "kind": m.kind,
                "label": m.label,
                "address": m.address,
                "sender_name": m.sender_name,
                "settings": m.settings,
                "created_at": as_utc(m.created_at).isoformat(),
            }
            for m in mail_accounts
        ],
        **tools,
    }


async def _files(
    sessionmaker: async_sessionmaker[AsyncSession], sub: str, message_index: Mapping[str, int]
) -> list[dict[str, Any]]:
    """The files of the person's conversations with their texts."""
    async with sessionmaker() as db:
        rows = await db.scalars(
            select(MessageFile)
            .join(Conversation, Conversation.id == MessageFile.conversation_id)
            .where(Conversation.owner == sub)
            .options(undefer(MessageFile.text), undefer(MessageFile.data))
            .order_by(MessageFile.created_at, MessageFile.position)
        )
        return [
            {
                "id": f.id,
                "conversation_id": f.conversation_id,
                "message": message_index.get(f.message_id or ""),
                "name": f.name,
                "media_type": f.media_type,
                "size": f.size,
                "pages": f.pages,
                "truncated": f.truncated,
                "text": f.text,
                "content": base64.b64encode(f.data).decode("ascii"),
                "created_at": as_utc(f.created_at).isoformat(),
            }
            for f in rows
        ]


def _at(value: datetime | None) -> str | None:
    return as_utc(value).isoformat() if value is not None else None


async def _tools(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> dict[str, Any]:
    """Tool calls with their arguments and results, sign-ins to tools (never secrets), the choice
    of tools and access requests (never who decided) of the person."""
    async with sessionmaker() as db:
        calls = (
            await db.execute(
                select(MessageTool, Message.conversation_id)
                .join(Message, MessageTool.message_id == Message.id)
                .join(Conversation, Message.conversation_id == Conversation.id)
                .where(Conversation.owner == sub)
                .options(undefer(MessageTool.result))
                .order_by(MessageTool.created_at, MessageTool.position)
            )
        ).all()
        sign_ins = list(
            await db.scalars(
                select(McpCredential)
                .where(McpCredential.sub == sub)
                .order_by(McpCredential.connected_at)
            )
        )
        defaults = list(
            await db.scalars(select(McpPersonDefault).where(McpPersonDefault.sub == sub))
        )
        chosen = list(
            await db.scalars(
                select(ConversationServer)
                .join(Conversation, ConversationServer.conversation_id == Conversation.id)
                .where(Conversation.owner == sub)
                .order_by(ConversationServer.conversation_id, ConversationServer.server_id)
            )
        )
        requests = list(
            await db.scalars(
                select(McpAccessRequest)
                .where(McpAccessRequest.sub == sub)
                .order_by(McpAccessRequest.created_at)
            )
        )
        grants = list(
            await db.scalars(
                select(McpAccessGrant)
                .where(McpAccessGrant.sub == sub)
                .order_by(McpAccessGrant.granted_at)
            )
        )
        server_ids: set[str] = set()
        for rows in (sign_ins, defaults, chosen, requests, grants):
            server_ids.update(row.server_id for row in rows)
        titles = {
            server.id: server.title
            for server in await db.scalars(select(McpServer).where(McpServer.id.in_(server_ids)))
        }
    return {
        "tool_calls": [
            {
                "conversation_id": conversation_id,
                "server_id": call.server_id,
                "server": call.server_title,
                "tool": call.tool,
                "tool_title": call.tool_title,
                "access": call.access,
                "status": call.status,
                "arguments": call.arguments,
                # null: no text of the tool is kept for the call.
                "result": call.result,
                "created_at": as_utc(call.created_at).isoformat(),
            }
            for call, conversation_id in calls
        ],
        "tool_sign_ins": [
            {
                "server_id": c.server_id,
                "server": titles.get(c.server_id, ""),
                "kind": c.kind,
                "account": c.account,
                "scopes": c.scopes.split(),
                "connected_at": as_utc(c.connected_at).isoformat(),
                "last_used_at": _at(c.last_used_at),
            }
            for c in sign_ins
        ],
        "tool_choices": {
            "defaults": [
                {"server_id": d.server_id, "server": titles.get(d.server_id, ""), "on": d.on}
                for d in sorted(defaults, key=lambda d: (titles.get(d.server_id, ""), d.server_id))
            ],
            "conversations": [
                {
                    "conversation_id": c.conversation_id,
                    "server_id": c.server_id,
                    "server": titles.get(c.server_id, ""),
                    "tools": c.tools,
                }
                for c in chosen
            ],
        },
        "tool_access": {
            "requests": [
                {
                    "server_id": r.server_id,
                    "server": titles.get(r.server_id, ""),
                    "name": r.name,
                    "reason": r.reason,
                    "state": r.state,
                    "created_at": as_utc(r.created_at).isoformat(),
                    "decided_at": _at(r.decided_at),
                }
                for r in requests
            ],
            "grants": [
                {
                    "server_id": g.server_id,
                    "server": titles.get(g.server_id, ""),
                    "granted_at": as_utc(g.granted_at).isoformat(),
                }
                for g in grants
            ],
        },
    }


async def erase(db: AsyncSession, category: str, sub: str) -> tuple[int, list[str]]:
    """Delete one category of the person in the open transaction; return the number deleted and
    the ids of removed mail accounts."""
    erased = await erase_category(db, category, sub)
    return erased.counts.get(category, 0), erased.mail_account_ids
