"""Projects: chats of one topic with instructions and files that apply to every one of them
(Fidonis/papaia#912). A project belongs to one person; nothing of it is shared.

The instructions and the texts of the files go into the system message of each step of a chat of
the project (`engine/turns.py`, `engine/prompts.py`). The texts share the room of the chat's own
files (`engine/history.py`), the file search covers them (`files/search.py`), and they count as
uploaded files for the data class (`engine/classes.py`).

A write that waits for the person's decision keeps the system message of its step. What it holds
of a project is taken out when the project or one of its files is deleted, or the chat leaves
the project (`drop_held`).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from work_bff.db import (
    ConversationProject,
    PendingAction,
    Project,
    ProjectFile,
    as_utc,
    utcnow,
)
from work_bff.engine.attachments import Attached
from work_bff.engine.prompts import held_project

NAME_MAX = 120
INSTRUCTIONS_MAX = 20_000
# Of one person.
PROJECTS_MAX = 100
# Of one project: what a step sends of them shares one budget of characters.
FILES_MAX = 20


def clean_project_name(name: str) -> str:
    """A name on one line, without control and format characters: it is shown and stands in a
    heading of the model's instructions."""
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C" or c.isspace())
    return re.sub(r"\s+", " ", name).strip()[:NAME_MAX]


@dataclass(frozen=True, slots=True)
class Context:
    """The project of a chat as a step takes it."""

    name: str
    instructions: str
    files: list[Attached]
    # Says which state of which project it is (`stamp`).
    stamp: str


def _stamp(project: Project) -> str:
    return f"{project.id}@{as_utc(project.updated_at).isoformat()}"


async def of_chat(db: AsyncSession, conversation_id: str, owner: str) -> Project | None:
    """The project of a conversation of the person; None without one."""
    found = await db.scalar(
        select(Project)
        .join(ConversationProject, ConversationProject.project_id == Project.id)
        .where(ConversationProject.conversation_id == conversation_id, Project.owner == owner)
    )
    return found


async def stamp(db: AsyncSession, conversation_id: str, owner: str) -> str | None:
    project = await of_chat(db, conversation_id, owner)
    return None if project is None else _stamp(project)


async def context(
    db: AsyncSession, conversation_id: str, owner: str, *, chars: int
) -> Context | None:
    """The project of the conversation; of each file's text only the first `chars` characters
    are read."""
    project = await of_chat(db, conversation_id, owner)
    if project is None:
        return None
    rows = await db.execute(
        select(ProjectFile, func.substr(ProjectFile.text, 1, chars))
        .where(ProjectFile.project_id == project.id)
        .order_by(ProjectFile.created_at, ProjectFile.id)
    )
    files = [
        Attached(
            id=row.id,
            name=row.name,
            media_type=row.media_type,
            size=row.size,
            pages=row.pages,
            truncated=row.truncated,
            text=start,
            total=row.text_chars,
            # Searched by words; no vectors are made of the files of a project.
            search_state="words",
            pictured=False,
        )
        for row, start in rows
    ]
    return Context(project.name, project.instructions, files, _stamp(project))


def chats_of(project_id: str) -> Select[Any]:
    return select(ConversationProject.conversation_id).where(
        ConversationProject.project_id == project_id
    )


async def drop_held(db: AsyncSession, conversations: Select[Any] | list[str]) -> None:
    """Takes the project's part out of the system messages that waiting writes of these
    conversations keep. Held, so that a decision taken at the same time waits."""
    for action in await db.scalars(
        select(PendingAction)
        .where(PendingAction.conversation_id.in_(conversations))
        .with_for_update()
    ):
        action.context = held_project(action.context or [], None)[0]
    await db.flush()


async def touch(db: AsyncSession, project_id: str) -> None:
    await db.execute(update(Project).where(Project.id == project_id).values(updated_at=utcnow()))


async def delete_project(db: AsyncSession, project_id: str, owner: str) -> int:
    """One project of the person with its files; its chats stay. Returns the number removed."""
    mine = select(Project.id).where(Project.id == project_id, Project.owner == owner)
    if await db.scalar(mine.with_for_update()) is None:
        return 0
    await drop_held(db, chats_of(project_id))
    await db.execute(delete(Project).where(Project.id == project_id))
    return 1


async def delete_file(db: AsyncSession, file_id: str, owner: str) -> int:
    """One file of a project of the person; returns the number removed."""
    project_id = await db.scalar(
        select(Project.id)
        .join(ProjectFile, ProjectFile.project_id == Project.id)
        .where(ProjectFile.id == file_id, Project.owner == owner)
        .with_for_update()
    )
    if project_id is None:
        return 0
    await drop_held(db, chats_of(project_id))
    await db.execute(delete(ProjectFile).where(ProjectFile.id == file_id))
    await touch(db, project_id)
    return 1
