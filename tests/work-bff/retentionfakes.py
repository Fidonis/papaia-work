"""Rows of a given age, for the tests of the retention period and the clearing of a history."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from work_bff.db import (
    Analysis,
    Conversation,
    MailAccount,
    MailConversation,
    Message,
    MessageFile,
    MessageTool,
    utcnow,
)


def days_ago(days: float) -> datetime:
    return utcnow() - timedelta(days=days)


async def add_conversation(
    db: AsyncSession, owner: str, *, idle: float, status: str = "complete"
) -> str:
    """A conversation last active `idle` days ago, with a file and a tool result."""
    conversation = Conversation(
        owner=owner, title="Angebot Meier", created_at=days_ago(idle), updated_at=days_ago(idle)
    )
    db.add(conversation)
    await db.flush()
    question = Message(conversation_id=conversation.id, position=0, role="user", content="Frage")
    answer = Message(
        conversation_id=conversation.id,
        position=1,
        role="assistant",
        content="Antwort",
        status=status,
    )
    db.add_all([question, answer])
    await db.flush()
    db.add(
        MessageFile(
            conversation_id=conversation.id,
            message_id=question.id,
            name="notiz.txt",
            media_type="text/plain",
            size=5,
            text="Notiz",
            text_chars=5,
            data=b"Notiz",
            created_at=days_ago(idle),
        )
    )
    db.add(
        MessageTool(
            message_id=answer.id, position=0, tool="search", status="done", result="Treffer"
        )
    )
    return conversation.id


async def add_analysis(db: AsyncSession, owner: str, *, idle: float, view_idle: float) -> str:
    """An analysis; returns the id of its conversation."""
    conversation_id = await add_conversation(db, owner, idle=idle)
    db.add(
        Analysis(
            owner=owner,
            conversation_id=conversation_id,
            title="Umsatz",
            updated_at=days_ago(view_idle),
        )
    )
    return conversation_id


async def add_mailbox(db: AsyncSession, owner: str, *, idle: float) -> str:
    """A mailbox with the conversation beside it; returns the conversation's id."""
    account = MailAccount(owner=owner, kind="imap", address="a@example.org", secrets="x")
    db.add(account)
    await db.flush()
    conversation_id = await add_conversation(db, owner, idle=idle)
    db.add(MailConversation(account_id=account.id, conversation_id=conversation_id, owner=owner))
    return conversation_id
