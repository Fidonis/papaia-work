"""The files of conversations and of projects in work-db.

A file of a conversation belongs to it, and once sent to the message that carries it, so deleting
a conversation, an analysis, a mailbox or a person, an edit that removes the message and the
replay of the erasure journal remove it with them. A file that was uploaded but never sent is
swept after a day.

A file of a project belongs to the project and goes with it, or when it is removed from it. A
file a tool call produced belongs to the call's line and goes with it. All of them count against
the same room of the person.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from datetime import timedelta
from pathlib import PurePosixPath, PureWindowsPath

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import Conversation, MessageFile, MessageToolFile, Project, ProjectFile, utcnow
from work_bff.files.extract import Content, FileRefused
from work_bff.projects import FILES_MAX, touch

# How long an uploaded file waits to be sent.
PENDING_FOR = timedelta(hours=24)
NAME_MAX = 200


def clean_name(filename: str) -> str:
    """The name of a file as it is shown and named to the model: the last part of a path,
    without control, format (also bidirectional overrides) and line separator characters."""
    name = PureWindowsPath(PurePosixPath(filename).name).name
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C" and c not in "\u2028\u2029")
    name = re.sub(r"\s+", " ", name).strip()
    if len(name) > NAME_MAX:
        # The ending says what kind of file it is.
        stem, dot, ending = name.rpartition(".")
        keep = NAME_MAX - len(ending) - 1
        name = f"{stem[:keep]}{dot}{ending}" if dot and len(ending) <= 20 else name[:NAME_MAX]
    return name or "upload"


async def sweep(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """Remove the files that were never sent."""
    async with sessionmaker() as db, db.begin():
        await db.execute(
            delete(MessageFile).where(
                MessageFile.message_id.is_(None), MessageFile.created_at < utcnow() - PENDING_FOR
            )
        )


async def used(db: AsyncSession, owner: str) -> int:
    """What the person's files take: their bytes and the characters of their texts."""
    of_conversations = await db.scalar(
        select(func.coalesce(func.sum(MessageFile.size + MessageFile.text_chars), 0))
        .join(Conversation, Conversation.id == MessageFile.conversation_id)
        .where(Conversation.owner == owner)
    )
    of_projects = await db.scalar(
        select(func.coalesce(func.sum(ProjectFile.size + ProjectFile.text_chars), 0))
        .join(Project, Project.id == ProjectFile.project_id)
        .where(Project.owner == owner)
    )
    of_tools = await db.scalar(
        select(func.coalesce(func.sum(MessageToolFile.size), 0))
        .join(Conversation, Conversation.id == MessageToolFile.conversation_id)
        .where(Conversation.owner == owner)
    )
    return int(of_conversations or 0) + int(of_projects or 0) + int(of_tools or 0)


async def add(
    sessionmaker: async_sessionmaker[AsyncSession],
    lock: asyncio.Lock,
    *,
    owner: str,
    conversation_id: str,
    name: str,
    data: bytes,
    content: Content,
    quota: int,
) -> MessageFile:
    """Keep the file, not sent yet; FileRefused when the person has no room for it. `lock`
    keeps two uploads from filling the same room."""
    row = MessageFile(
        conversation_id=conversation_id,
        name=name,
        media_type=content.media_type,
        size=len(data),
        pages=content.pages,
        truncated=content.truncated,
        page_offsets=content.page_offsets,
        text_chars=len(content.text),
        text=content.text,
        data=data,
    )
    async with lock, sessionmaker() as db, db.begin():
        found = await db.scalar(
            select(Conversation.id)
            .where(Conversation.id == conversation_id, Conversation.owner == owner)
            .with_for_update()
        )
        # Deleted while the file was read: nothing is kept.
        if found is None:
            raise FileRefused("file_missing")
        if await used(db, owner) + row.size + row.text_chars > quota:
            raise FileRefused("storage_full")
        db.add(row)
    return row


async def add_to_project(
    sessionmaker: async_sessionmaker[AsyncSession],
    lock: asyncio.Lock,
    *,
    owner: str,
    project_id: str,
    name: str,
    data: bytes,
    content: Content,
    quota: int,
) -> ProjectFile:
    """Keep a file of a project; FileRefused when the person has no room for it or the project
    holds as many files as it may."""
    row = ProjectFile(
        project_id=project_id,
        name=name,
        media_type=content.media_type,
        size=len(data),
        pages=content.pages,
        truncated=content.truncated,
        page_offsets=content.page_offsets,
        text_chars=len(content.text),
        text=content.text,
        data=data,
    )
    async with lock, sessionmaker() as db, db.begin():
        found = await db.scalar(
            select(Project.id)
            .where(Project.id == project_id, Project.owner == owner)
            .with_for_update()
        )
        # Deleted while the file was read: nothing is kept.
        if found is None:
            raise FileRefused("file_missing")
        held = await db.scalar(
            select(func.count())
            .select_from(ProjectFile)
            .where(ProjectFile.project_id == project_id)
        )
        if int(held or 0) >= FILES_MAX:
            raise FileRefused("project_full")
        if await used(db, owner) + row.size + row.text_chars > quota:
            raise FileRefused("storage_full")
        db.add(row)
        await touch(db, project_id)
    return row
