"""Keep a file of a conversation among the person's own documents.

The documents belong to the knowledge search of the platform (`WORK_KNOWLEDGE_SERVER`, the search
server qdrant-mcp-rbac): one collection per person, which only that person can read or search. The
workplace holds no copy and no list of them. It hands over the text already read from the file,
with the person's own token, and takes a document back by the id it gave it: the id of the file,
so keeping a file twice replaces the document.

**Data class.** A file leaves the workplace only for a place at least as protected as the file
itself. Its class is the class of its conversation, which is never below `WORK_FILE_DATA_CLASS`
(`engine/classes.py`). It is compared with the most the server may hold and with the class the
server names for the person's documents. The person cannot lower it: from a collection of a lower
class the text could go to models that must not see it.

The server says the class again when it has stored the document. Should it be lower than what it
said before, the document is taken back and the file counts as refused. Where it cannot be taken
back, the person is told that it is there.
"""

from __future__ import annotations

import logging
from typing import Any

from work_bff.auth.sessions import Principal
from work_bff.db import McpServer, MessageFile
from work_bff.engine.classes import above
from work_bff.files.extract import FileRefused
from work_bff.mcp import knowledge
from work_bff.mcp.directory import takes_up_to
from work_bff.mcp.model import DATA_CLASSES, McpError
from work_bff.mcp.service import McpService
from work_bff.mcp.toolbox import CLASS_REFUSED

logger = logging.getLogger(__name__)

ADD = "add_personal_document"
LIST = "list_personal_documents"
DELETE = "delete_personal_document"
TOOLS = frozenset({ADD, LIST, DELETE})
# The server embeds the whole text before it answers.
SECONDS = 600.0
# The most text the server takes in one document (`add_personal_document`, field `text`).
TEXT_MAX_CHARS = 1_000_000


async def server_of(service: McpService | None, principal: Principal) -> McpServer | None:
    """The knowledge search, if the person may use it and an administrator approved its tools for
    own documents; no server is asked."""
    if service is None:
        return None
    for server, tools in await service.choosable(principal):
        if knowledge.is_knowledge(server, service.settings.knowledge_server):
            return server if set(tools) >= TOOLS else None
    return None


async def _call(
    service: McpService,
    principal: Principal,
    server: McpServer,
    tool: str,
    arguments: dict[str, Any],
    *,
    seconds: float | None = None,
) -> dict[str, Any]:
    try:
        # The answer goes to the person, to no model: the route class is the server's own.
        result = await service.call(
            principal,
            server,
            tool,
            arguments,
            may_repeat=tool == LIST,
            route_class=server.max_class,
            seconds=seconds,
        )
    except McpError as exc:
        code = "keep_timeout" if exc.code == "timeout" else "keep_failed"
        raise FileRefused(code, f"{tool}: {exc.code}") from exc
    # The documents are of a class above the approval of the server: it does not name it.
    if result.is_error and CLASS_REFUSED.match(result.text(200)):
        raise FileRefused("keep_class", f"{tool}: class_exceeded")
    if result.is_error or result.structured is None:
        raise FileRefused("keep_failed", f"{tool}: {result.text(200)}")
    return result.structured


def _protects(named: object, data_class: str) -> bool:
    """A class the server does not name, or one off the scale, protects nothing."""
    return named in DATA_CLASSES and not above(data_class, str(named))


async def keep(
    service: McpService, principal: Principal, server: McpServer, file: MessageFile, data_class: str
) -> None:
    """Stores the text of `file`, whose class is `data_class`, among the person's documents."""
    if not file.text.strip():
        raise FileRefused("keep_empty")
    if len(file.text) > TEXT_MAX_CHARS:
        raise FileRefused("keep_too_long", f"{len(file.text)} characters")
    taken = takes_up_to(server, ADD, "write")
    if not _protects(taken, data_class):
        raise FileRefused("keep_class", f"{data_class} above {taken} of the server")
    held = (await _call(service, principal, server, LIST, {"limit": 1})).get("data_class")
    if not _protects(held, data_class):
        raise FileRefused("keep_class", f"{data_class} above {held!r} of the documents")
    stored = await _call(
        service,
        principal,
        server,
        ADD,
        {
            "text": file.text,
            "document_id": file.id,
            "title": file.name,
            "metadata": {
                "file_name": file.name,
                "media_type": file.media_type,
                "bytes": file.size,
            },
        },
        seconds=SECONDS,
    )
    if not _protects(stored.get("data_class"), data_class):
        refused = f"stored as {stored.get('data_class')!r}"
        try:
            await drop(service, principal, server, file.id)
        except Exception as exc:
            logger.error("document %s, %s, was not taken back", file.id, refused, exc_info=exc)
            raise FileRefused("keep_left", refused) from exc
        raise FileRefused("keep_class", refused)


async def drop(service: McpService, principal: Principal, server: McpServer, file_id: str) -> None:
    """Takes the document of a file out of the person's documents; one that is gone is fine."""
    await _call(service, principal, server, DELETE, {"document_id": file_id})
