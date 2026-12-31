"""The data class of a model request, sent as `x-papaia-data-class`.

The model gateway of the core judges every request of the workplace against the class of the
route its model alias leads to (papaia ADR 0031). A request names its own class in the header
`x-papaia-data-class`; without it the gateway counts the class the workplace declared for the
alias, the highest of the scale. So every model request names the class of what it carries:

- what a person types (messages, personal notes): `WORK_TEXT_DATA_CLASS`, else
  `WORK_INPUT_DATA_CLASS`, else `internal`;
- uploaded files and tables (`holds_files`): `WORK_FILE_DATA_CLASS`, else
  `WORK_INPUT_DATA_CLASS`, else the highest class;
- the mail in the mail assistant and in the conversation beside a mailbox:
  `WORK_MAIL_DATA_CLASS`;
- every tool result in the context: the class the server named (`papaia/data_class`), else the
  tool's declared maximum (`MessageTool.data_class`).

The request class is the highest of these. A conversation keeps the highest class one of its
requests carried in `conversation_classes`, so its class never drops: the context is sent again
with every step, and a regenerated answer, a shorter context or a lower setting changes nothing.
The class is never taken from a model's answer. The same class decides which tool servers a
conversation offers: a server whose class is below it is left out, at the start of a step and
again before every model call of it, and a waiting write does not run on it (`takes`).

The class of a route is known where the platform catalogue lists the model alias in its `models`
block (`max_class`); the workplace refuses a request above it before it calls the model, as the
gateway would.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from work_bff.db import (
    Analysis,
    ConversationClass,
    ConversationProject,
    MailConversation,
    Message,
    MessageFile,
    MessageTool,
    ProjectFile,
    utcnow,
)
from work_bff.mcp.model import DATA_CLASSES, class_rank

if TYPE_CHECKING:
    from work_bff.config import Settings

HEADER = "x-papaia-data-class"
HIGHEST = DATA_CLASSES[-1]
# Tool lines whose result reached the model: a finished call, and a call the tool itself
# answered with an error (its text goes to the model; rows from before the envelope keep the
# internal code).
_RESULT_ERRORS = ("WORK-MCP-004", "tool_error")


def checked(value: str) -> str:
    """A class of the scale, exactly as the gateway takes it; ValueError otherwise."""
    if value not in DATA_CLASSES:
        raise ValueError(f"{value!r} is not a data class of the scale")
    return value


def highest(values: Iterable[str | None]) -> str:
    """The highest of the classes; a value off the scale counts as the highest class."""
    found = [v for v in values if v is not None]
    if not found:
        raise ValueError("no data class given")
    top = max(found, key=class_rank)
    return top if top in DATA_CLASSES else HIGHEST


def above(value: str, limit: str) -> bool:
    return class_rank(value) > class_rank(limit)


def takes(limit: str, data_class: str) -> bool:
    """Whether a tool server of class `limit` may be offered to content of `data_class`."""
    return not above(data_class, limit)


async def holds_files(db: AsyncSession, conversation_id: str) -> bool:
    """Whether the conversation holds content of an uploaded file, which takes the class of
    files: the table of its analysis, a file sent with a message, or a file of its project.
    Whatever else brings a file into a conversation answers here as well."""
    found = await db.scalar(select(Analysis.id).where(Analysis.conversation_id == conversation_id))
    if found is None:
        found = await db.scalar(
            select(MessageFile.id)
            .where(
                MessageFile.conversation_id == conversation_id,
                MessageFile.message_id.is_not(None),
            )
            .limit(1)
        )
    if found is None:
        found = await db.scalar(
            select(ProjectFile.id)
            .join(ConversationProject, ConversationProject.project_id == ProjectFile.project_id)
            .where(ConversationProject.conversation_id == conversation_id)
            .limit(1)
        )
    return found is not None


async def holds_content_without_class(db: AsyncSession, conversation_id: str) -> bool:
    """A conversation with messages but no stored class: written by 0.1.0 and not continued
    since. Every later release stores the class in the transaction that stores a message."""
    if await db.get(ConversationClass, conversation_id) is not None:
        return False
    found = await db.scalar(
        select(Message.id).where(Message.conversation_id == conversation_id).limit(1)
    )
    return found is not None


async def stored_class(db: AsyncSession, conversation_id: str) -> str | None:
    """The class the conversation's requests carried so far: the stored class and the class of
    every tool result still in it (also for conversations from before the stored class)."""
    floor = await db.get(ConversationClass, conversation_id)
    tools = await db.scalars(
        select(MessageTool.data_class)
        .join(Message, Message.id == MessageTool.message_id)
        .where(
            Message.conversation_id == conversation_id,
            or_(
                MessageTool.status == "done",
                (MessageTool.status == "failed") & MessageTool.error.in_(_RESULT_ERRORS),
            ),
        )
    )
    values = [floor.data_class if floor is not None else None, *tools]
    return highest(values) if any(v is not None for v in values) else None


async def of_conversation(
    db: AsyncSession, conversation_id: str, settings: Settings, *, with_files: bool = False
) -> str:
    """The class of a conversation as it is now: what a person types, its files, the mail for
    the conversation beside a mailbox, and the class it already holds. `with_files`: the
    request brings files the conversation does not hold yet."""
    beside_mailbox = await db.scalar(
        select(MailConversation.conversation_id).where(
            MailConversation.conversation_id == conversation_id
        )
    )
    files = with_files or await holds_files(db, conversation_id)
    former = await holds_content_without_class(db, conversation_id)
    held = await stored_class(db, conversation_id)
    return highest(
        [
            settings.text_class,
            settings.file_class if files else None,
            settings.mail_data_class if beside_mailbox is not None else None,
            settings.former_input_class if former else None,
            held,
        ]
    )


async def keep_class(db: AsyncSession, conversation_id: str, data_class: str) -> str:
    """Raises the conversation's stored class to `data_class`; never lowers it."""
    row = await db.get(ConversationClass, conversation_id)
    if row is None:
        db.add(ConversationClass(conversation_id=conversation_id, data_class=data_class))
        return data_class
    if above(data_class, row.data_class) or row.data_class not in DATA_CLASSES:
        row.data_class = highest([row.data_class, data_class])
        row.updated_at = utcnow()
    return row.data_class


def route_exceeded(catalog: Any, model: str, data_class: str) -> str | None:
    """The class of the model's route when `data_class` is above it, else None (also when the
    catalogue does not know the route: the gateway decides)."""
    route = route_classes(catalog).get(model)
    return route if route is not None and above(data_class, route) else None


def route_classes(catalog: Any) -> dict[str, str]:
    """Model alias -> class of its route, from the `models` block of the platform catalogue
    (papaia.platform-services/1, `ModelAlias`). Empty without a catalogue or block."""
    data = getattr(catalog, "data", None)
    models = data.get("models") if isinstance(data, Mapping) else None
    routes: dict[str, str] = {}
    if not isinstance(models, Iterable):
        return routes
    for entry in models:
        if not isinstance(entry, Mapping):
            continue
        alias, max_class = entry.get("alias"), entry.get("max_class")
        if isinstance(alias, str) and isinstance(max_class, str) and max_class in DATA_CLASSES:
            routes[alias] = max_class
    return routes
