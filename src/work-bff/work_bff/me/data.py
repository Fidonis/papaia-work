"""What the workplace keeps about a person: the summary, the export and the deletion of a
category, for papaia Me and for the workplace's own export.

The categories are those of the declaration: conversations, analyses and mail accounts. The
summary names counts only, never content. The export (`papaia.work-export/1`, schema
`work-export-1.json` beside this file) is built on every call and never stored.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload, undefer

from work_bff import dashboard, preferences
from work_bff.db import Analysis, Conversation, MailAccount, as_utc
from work_bff.mail.service import remove_accounts
from work_bff.me.declaration import EXPORT_FORMAT

# Conversations of an analysis belong to the analysis; the category "conversations" holds the
# others, as the workplace's own "Alle Gespräche löschen" does.
_OWN_CONVERSATIONS = Conversation.id.not_in(select(Analysis.conversation_id))

SUMMARY_TEXTS: Mapping[str, Mapping[str, Mapping[str, str]]] = {
    "conversations": {
        "title": {"de": "Gespräche", "en": "Conversations"},
        "purpose": {
            "de": "Damit Sie frühere Gespräche wieder öffnen und fortsetzen können.",
            "en": "So you can open and continue earlier conversations.",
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
            .where(Conversation.owner == sub, _OWN_CONVERSATIONS)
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
    settings = await preferences.load(sessionmaker, sub)
    start_page = await dashboard.load(sessionmaker, sub)
    analysis_of = {a.conversation_id: a.id for a in analyses}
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
    }


async def erase(db: AsyncSession, category: str, sub: str) -> tuple[int, list[str]]:
    """Delete one category of the person in the open transaction; return the number deleted and
    the ids of removed mail accounts."""
    if category == "conversations":
        result = await db.execute(
            delete(Conversation).where(Conversation.owner == sub, _OWN_CONVERSATIONS)
        )
        return int(getattr(result, "rowcount", 0) or 0), []
    if category == "analyses":
        ids = list(await db.scalars(select(Analysis.conversation_id).where(Analysis.owner == sub)))
        if ids:
            # The analysis goes with its conversation.
            await db.execute(delete(Conversation).where(Conversation.id.in_(ids)))
        return len(ids), []
    if category == "mail_accounts":
        account_ids = list(await db.scalars(select(MailAccount.id).where(MailAccount.owner == sub)))
        await remove_accounts(db, sub, account_ids)
        return len(account_ids), account_ids
    raise ValueError(f"unknown category {category!r}")
