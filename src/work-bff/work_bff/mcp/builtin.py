"""The tools of the workplace itself as entries of the server list: the calculation tools
(`calc/tools.py`) and the search in the files of a conversation (`files/search.py`).

They run in work-bff: no server, no network, no token. Each has a row in `mcp_servers` with a
fixed id all the same, so that it is switched per conversation, taken into a person's defaults
and offered to the model on the same way as the tools of a server.

- **On and off**: `WORK_CALCULATION_TOOLS` and `WORK_FILE_SEARCH` (default `on`). On, new
  conversations start with them unless the person chose otherwise; off, they are offered nowhere.
  There is nothing to approve, so the administration of servers lists neither row.
- **Data class**: the arguments stay in the workplace, so the entries take content of every
  class. A calculation says nothing the conversation does not hold already and raises no class:
  it is `public`, and the conversation keeps its own. Passages of files carry the class of files.
- **Conversations from before** the file search get it once, when its row is made.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import insert, literal, null, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import Conversation, ConversationServer, McpPersonDefault, McpServer, utcnow
from work_bff.mcp.model import DATA_CLASSES

SERVER_ID = "builtin-calculation"
FILES_ID = "builtin-files"
TITLES = {"de": "Rechnen", "en": "Calculation"}
FILES_TITLES = {"de": "Dateisuche", "en": "File search"}
RESULT_CLASS = DATA_CLASSES[0]


@dataclass(frozen=True, slots=True)
class _Entry:
    id: str
    slug: str
    titles: dict[str, str]
    description: str


_CALCULATION = _Entry(
    SERVER_ID,
    "calc",
    TITLES,
    "Ausdrücke, Kalenderdaten, Einheiten und Tabellen genau berechnen",
)
_FILES = _Entry(
    FILES_ID,
    "files",
    FILES_TITLES,
    "Passende Stellen in langen oder vielen angehängten Dateien finden",
)


@dataclass(frozen=True, slots=True)
class FileTool:
    """The one tool of the file search, in the form of a calculation tool."""

    name: str
    title: str
    description: str
    input_schema: dict[str, Any]


SEARCH_FILES = FileTool(
    name="search_files",
    title="Dateien durchsuchen",
    description=(
        "Finds the passages of the files attached to this conversation, and of the files of its "
        "project, that match, each with "
        "its file name and, for a PDF, its page. Use it for a file that is not given to you in "
        "full, and to find where something stands. Search with the words the document is likely "
        "to use; search again with other words if nothing fits."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Words, names and numbers to look for, in the files' language.",
            },
            "file": {
                "type": "string",
                "description": "Part of a file name, to search in that file only.",
            },
            "page": {
                "type": "integer",
                "minimum": 1,
                "description": "A page number, to read the passages of that page.",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
        },
    },
)


def is_builtin(server_id: str | None) -> bool:
    return server_id in (SERVER_ID, FILES_ID)


def titles(server_id: str) -> dict[str, str]:
    return FILES_TITLES if server_id == FILES_ID else TITLES


async def ensure(
    sessionmaker: async_sessionmaker[AsyncSession], *, calculation: bool, files: bool
) -> bool:
    """Brings the rows in line with the settings; returns whether one changed."""
    changed = await _ensure(sessionmaker, _CALCULATION, on=calculation)
    return await _ensure(sessionmaker, _FILES, on=files) or changed


async def _ensure(
    sessionmaker: async_sessionmaker[AsyncSession], entry: _Entry, *, on: bool
) -> bool:
    state = "approved" if on else "paused"
    async with sessionmaker() as db:
        row = await db.get(McpServer, entry.id)
        if row is not None:
            if row.state == state:
                return False
            row.state = state
            row.updated_at = utcnow()
            await db.commit()
            return True
        if not on:
            return False
        slug, n = entry.slug, 2
        while await db.scalar(select(McpServer.id).where(McpServer.slug == slug)):
            slug, n = f"{entry.slug}-{n}", n + 1
        db.add(
            McpServer(
                id=entry.id,
                slug=slug,
                origin="builtin",
                title=entry.titles["de"],
                description=entry.description,
                url="",
                internal=True,
                mode="none",
                mode_hint="none",
                max_class=DATA_CLASSES[-1],
                state=state,
                health="reachable",
                default_on=True,
            )
        )
        try:
            await db.flush()
            if entry.id == FILES_ID:
                await _switch_on_everywhere(db)
            await db.commit()
        except IntegrityError:
            return False  # another process added it at the same moment
    return True


async def _switch_on_everywhere(db: AsyncSession) -> None:
    """The file search in every conversation there is: its files are found from now on."""
    await db.execute(
        insert(ConversationServer).from_select(
            ["conversation_id", "server_id", "tools"],
            select(Conversation.id, literal(FILES_ID), null()),
        )
    )


async def start_file_search(db: AsyncSession, conversation_id: str, owner: str) -> None:
    """For a conversation made beside an analysis or a mailbox, which starts without the tools
    a new chat has: the file search, unless the person keeps it off in new conversations. Writes
    in the caller's transaction; the conversation must be flushed."""
    row = await db.get(McpServer, FILES_ID)
    own = await db.get(McpPersonDefault, (owner, FILES_ID))
    if row is None or row.state != "approved" or (own is not None and not own.on):
        return
    db.add(ConversationServer(conversation_id=conversation_id, server_id=FILES_ID, tools=None))
