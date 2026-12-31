"""The sandbox of the core: the catalogue entry `WORK_SANDBOX_SERVER` (`sandbox.code`), which
runs Python code and makes and compares documents, in a session of its own per conversation.

- **Which server it is**: the one whose catalogue entry has that id, never its title.
- **Session**: the conversation. Its id goes in `_meta` `papaia/session` of every call and in
  the header of each file request; the model cannot choose it.
- **Files in**: before every call, the files of the conversation (those sent, those of its
  project and those earlier calls produced) are uploaded where the session lacks them, each with
  its data class. The session is held in memory and expires; the workplace keeps its own copies.
- **Files out**: what a call produced is downloaded and kept with its tool line
  (`message_tool_files`) for the person; it counts against the person's room.
- **What the model gets** is the server's answer as text; the browser is shown the same text.

Where no core provides the entry, the setting matches no server and nothing here applies.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import (
    Conversation,
    ConversationProject,
    McpServer,
    MessageFile,
    MessageToolFile,
    ProjectFile,
    new_id,
)
from work_bff.engine.classes import highest, stored_class
from work_bff.files import store
from work_bff.mcp.directory import catalogue_of, slugify
from work_bff.mcp.model import DATA_CLASSES, McpError

if TYPE_CHECKING:
    from work_bff.auth.sessions import Principal
    from work_bff.mcp.service import McpService

logger = logging.getLogger(__name__)

SESSION_META = "papaia/session"
_SESSION_HEADER = "X-Papaia-Session"
_CLASS_HEADER = "X-Papaia-Data-Class"
# Seconds a call may take (the catalogue's operations allow as much).
SECONDS = 150.0
RUN_TOOLS = frozenset({"run_code", "run_code_online"})
COMPARE_TOOL = "compare_documents"
# Where the answer of a tool names the files it produced; no other tool's answer is read for
# files (`list_files` names the ones that are there already).
_PRODUCED = {
    "run_code": "files",
    "run_code_online": "files",
    "create_document": "file",
    COMPARE_TOOL: "report",
}
NAME_MAX = 128
# The sandbox's directory holds no longer name.
_NAME_BYTES = 255
FILE_MAX = 20 * 1024 * 1024
# Files taken from one call.
PRODUCED_MAX = 20
_FILE_SECONDS = 60.0
_LISTING_MAX = 256 * 1024
_FILE_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
_MEDIA_TYPE = re.compile(r"[a-z0-9.+-]{1,60}/[a-z0-9.+-]{1,60}")
# Raster pictures the workplace shows in the conversation, told by their first bytes.
_PICTURES = (
    ("image/png", b"\x89PNG\r\n\x1a\n"),
    ("image/jpeg", b"\xff\xd8\xff"),
    ("image/gif", b"GIF87a"),
    ("image/gif", b"GIF89a"),
)
PICTURE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
# What the browser gets of an answer at most.
_STDOUT_MAX = 32 * 1024
_STDERR_MAX = 8 * 1024
_CHANGES_MAX = 200
_PASSAGE_MAX = 4000
_WORDS_MAX = 400
_NOTES_MAX = 20
# What the workplace itself has to say about a call, as codes: the front end words them in the
# person's language, the model reads them in the result.
REFUSED_LIMIT = "file_not_passed_limit"
REFUSED_CLASS = "file_not_passed_class"
NOT_KEPT_ROOM = "result_not_kept_room_full"
NOT_KEPT_FETCH = "result_not_kept_not_fetched"
NOT_KEPT_COUNT = "results_over_count"
_NOTE_CODES = frozenset(
    {REFUSED_LIMIT, REFUSED_CLASS, NOT_KEPT_ROOM, NOT_KEPT_FETCH, NOT_KEPT_COUNT}
)
# Below this a printed text is not shortened further.
_SHORTEST = 200
# The digests of files by their id; a file never changes.
_digests: dict[str, str] = {}
_DIGESTS_MAX = 20_000


def is_sandbox(server: McpServer, entry: str) -> bool:
    """Whether `server` is the sandbox of the core."""
    catalogue = catalogue_of(server)
    return bool(entry) and catalogue is not None and catalogue.get("entry") == entry


def is_sandbox_call(call_name: str | None, entry: str) -> bool:
    """Whether a tool line ran in the sandbox: by the name the model called, so an old answer
    keeps its view when the server has left the directory."""
    if not entry or not call_name:
        return False
    return re.fullmatch(rf"(x_)?{re.escape(slugify(entry))}(-\d+)?__\w+", call_name) is not None


def files_url(url: str) -> str:
    """The file endpoints beside the server's MCP address."""
    base = url.rstrip("/")
    return f"{base.removesuffix('/mcp')}/files"


def session_name(name: str, taken: Collection[str] = ()) -> str:
    """`name` as the sandbox takes it (at most 128 characters and 255 bytes, no path, not hidden,
    no space at an end), numbered where `taken` holds it already: two uploads of one name stay
    two files."""
    plain = "".join(c for c in name if c.isprintable() and c not in "/\\").strip().lstrip(". ")
    plain = plain or "file"
    stem, dot, ending = plain.rpartition(".")
    if not dot or not stem or len(ending) > 20:
        stem, dot, ending = plain, "", ""
    number = 1
    while True:
        tail = f" ({number})" if number > 1 else ""
        tail = f"{tail}{dot}{ending}"
        head = stem[: NAME_MAX - len(tail)]
        while len(f"{head}{tail}".encode()) > _NAME_BYTES:
            head = head[:-1]
        candidate = f"{head}{tail}".rstrip()
        if candidate not in taken:
            return candidate
        number += 1


def picture_type(data: bytes) -> str | None:
    """The type of a raster picture by its content, else None."""
    for media_type, start in _PICTURES:
        if data.startswith(start):
            return media_type
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _media_type(data: bytes, named: object) -> str:
    """A picture by its content; else the type the server names, never as a picture."""
    found = picture_type(data)
    if found:
        return found
    if isinstance(named, str) and _MEDIA_TYPE.fullmatch(named) and named not in PICTURE_TYPES:
        return named
    return "application/octet-stream"


@dataclass(frozen=True, slots=True)
class Produced:
    """A file a call produced, not stored yet."""

    id: str
    name: str
    media_type: str
    size: int
    sha256: str
    data_class: str
    data: bytes

    def listed(self) -> dict[str, Any]:
        return listed(self.id, self.name, self.media_type, self.size)


def listed(file_id: str, name: str, media_type: str, size: int) -> dict[str, Any]:
    """A produced file as the browser gets it."""
    return {
        "id": file_id,
        "name": name,
        "media_type": media_type,
        "size": size,
        "picture": media_type in PICTURE_TYPES,
    }


@dataclass(slots=True)
class _Wanted:
    """A file the session should hold under `name`: where it is kept and what it is."""

    model: type[MessageFile | ProjectFile | MessageToolFile]
    id: str
    size: int
    data_class: str
    sha256: str | None = None


class SandboxSession:
    """The session of one conversation, for the person whose turn it is."""

    def __init__(
        self,
        service: McpService,
        principal: Principal,
        sessionmaker: async_sessionmaker[AsyncSession],
        *,
        conversation_id: str,
        file_class: str,
        quota: int,
    ) -> None:
        self._service = service
        self._principal = principal
        self._sessionmaker = sessionmaker
        self.conversation_id = conversation_id
        # The class of an uploaded file (`WORK_FILE_DATA_CLASS`).
        self._file_class = file_class
        # The person's room for files.
        self._quota = quota

    # --- requests ---------------------------------------------------------------------------

    async def _request(
        self,
        server: McpServer,
        method: str,
        path: str = "",
        *,
        headers: Mapping[str, str] | None = None,
        content: bytes | None = None,
        limit: int = _LISTING_MAX,
    ) -> bytes:
        """One request to the file endpoints as the person; McpError where it is refused."""
        http, identity = await self._service.platform_request(self._principal, server)
        sent = {**identity, _SESSION_HEADER: self.conversation_id, **(headers or {})}
        url = files_url(server.url) + path
        data = bytearray()
        try:
            async with http.stream(
                method, url, headers=sent, content=content, timeout=_FILE_SECONDS
            ) as response:
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > limit:
                        raise McpError("result_too_large", f"more than {limit} bytes")
                status = response.status_code
        except httpx.TimeoutException as exc:
            raise McpError("timeout", url, 504) from exc
        except httpx.HTTPError as exc:
            raise McpError("unreachable", type(exc).__name__) from exc
        if status >= 400:
            try:
                code = json.loads(bytes(data))["code"]
            except (ValueError, KeyError, TypeError, RecursionError):
                code = ""
            envelope = code if isinstance(code, str) and code.startswith("PK-") else ""
            raise McpError("server_error", f"files {method}: {status}", envelope=envelope)
        return bytes(data)

    async def held(self, data_class: str) -> str:
        """The higher of `data_class` and the class of the conversation. The sandbox classes a
        run by its files alone, not by what the code carries over from the conversation, so
        neither a result nor a file of it counts as lower than the conversation."""
        async with self._sessionmaker() as db:
            return highest([await stored_class(db, self.conversation_id), data_class])

    # --- files in ---------------------------------------------------------------------------

    async def _wanted(self) -> dict[str, _Wanted]:
        """What the session should hold, by name. Files in the order they came: an upload of a
        name already taken is numbered, what a call wrote under a name replaces it."""
        async with self._sessionmaker() as db:
            chat_class = await stored_class(db, self.conversation_id)
            upload_class = highest([chat_class, self._file_class])
            found: list[tuple[datetime, int, str, str, _Wanted, bool]] = []
            rows = await db.execute(
                select(
                    MessageFile.id,
                    MessageFile.name,
                    MessageFile.size,
                    MessageFile.created_at,
                    MessageFile.position,
                ).where(
                    MessageFile.conversation_id == self.conversation_id,
                    MessageFile.message_id.is_not(None),
                )
            )
            for row in rows:
                wanted = _Wanted(MessageFile, row.id, row.size, upload_class)
                found.append((row.created_at, row.position, row.id, row.name, wanted, False))
            of_project = await db.execute(
                select(ProjectFile.id, ProjectFile.name, ProjectFile.size, ProjectFile.created_at)
                .join(ConversationProject, ConversationProject.project_id == ProjectFile.project_id)
                .where(ConversationProject.conversation_id == self.conversation_id)
            )
            for item in of_project:
                wanted = _Wanted(ProjectFile, item.id, item.size, upload_class)
                found.append((item.created_at, 0, item.id, item.name, wanted, False))
            produced = await db.execute(
                select(
                    MessageToolFile.id,
                    MessageToolFile.name,
                    MessageToolFile.size,
                    MessageToolFile.created_at,
                    MessageToolFile.position,
                    MessageToolFile.sha256,
                    MessageToolFile.data_class,
                ).where(MessageToolFile.conversation_id == self.conversation_id)
            )
            for made in produced:
                made_class = highest([chat_class, made.data_class])
                wanted = _Wanted(MessageToolFile, made.id, made.size, made_class, made.sha256)
                found.append((made.created_at, made.position, made.id, made.name, wanted, True))
        held: dict[str, _Wanted] = {}
        for _, _, _, name, wanted, written in sorted(found, key=lambda f: (f[0], f[1], f[2])):
            held[session_name(name, () if written else held)] = wanted
        return held

    async def _data(self, wanted: _Wanted) -> bytes | None:
        model = wanted.model
        async with self._sessionmaker() as db:
            return await db.scalar(select(model.data).where(model.id == wanted.id))

    async def sync(self, server: McpServer) -> list[dict[str, Any]]:
        """Uploads what the session lacks. Returns a note for each file that stays outside."""
        wanted = await self._wanted()
        if not wanted:
            return []
        try:
            listing = json.loads(await self._request(server, "GET"))["files"]
            present = {str(f["name"]): f for f in listing}
        except (ValueError, KeyError, TypeError) as exc:
            raise McpError("protocol_error", "files: unreadable listing") from exc
        notes: list[dict[str, Any]] = []
        for name, file in wanted.items():
            data = None
            there = present.get(name)
            if there is not None and there.get("size") == file.size:
                digest = file.sha256 or _digests.get(file.id)
                if digest is None:
                    data = await self._data(file)
                    if data is None:
                        continue
                    digest = _remember(file.id, data)
                if there.get("sha256") == digest:
                    continue
            data = data if data is not None else await self._data(file)
            if data is None:
                continue  # deleted meanwhile
            try:
                await self._request(
                    server,
                    "POST",
                    f"?name={quote(name, safe='')}",
                    headers={
                        "Content-Type": "application/octet-stream",
                        _CLASS_HEADER: file.data_class,
                    },
                    content=data,
                )
            except McpError as exc:
                # A file or the session is full, or the sandbox refuses this one.
                if exc.envelope not in ("PK-INPUT-001", "PK-CLASS-001"):
                    raise
                refused = REFUSED_CLASS if exc.envelope == "PK-CLASS-001" else REFUSED_LIMIT
                notes.append(_note(refused, file=name))
        return notes

    # --- files out --------------------------------------------------------------------------

    async def _room(self) -> int:
        async with self._sessionmaker() as db:
            owner = await db.scalar(
                select(Conversation.owner).where(Conversation.id == self.conversation_id)
            )
            return self._quota - await store.used(db, owner) if owner is not None else 0

    async def collect(
        self, server: McpServer, tool: str, payload: Mapping[str, Any], *, data_class: str
    ) -> tuple[list[Produced], list[dict[str, Any]]]:
        """Downloads the files the answer of `tool` names; returns them and a note for each
        that is not kept. No file counts as lower than `data_class`, the class of the call."""
        key = _PRODUCED.get(tool)
        named = payload.get(key) if key else None
        found_entries = named if isinstance(named, list) else [named]
        entries: list[Mapping[str, Any]] = [e for e in found_entries if isinstance(e, Mapping)]
        if not entries:
            return [], []
        room = await self._room()
        files: list[Produced] = []
        notes: list[dict[str, Any]] = []
        for entry in entries[:PRODUCED_MAX]:
            file_id, name = entry.get("file_id"), entry.get("name")
            if not isinstance(file_id, str) or not _FILE_ID.fullmatch(file_id):
                continue
            name = session_name(name if isinstance(name, str) else "")
            size = entry.get("size")
            if isinstance(size, int) and size > room:
                notes.append(_note(NOT_KEPT_ROOM, file=name))
                continue
            try:
                data = await self._request(server, "GET", f"/{file_id}", limit=FILE_MAX)
            except McpError as exc:
                logger.info("sandbox file not fetched: %s %s", exc.code, exc.detail)
                notes.append(_note(NOT_KEPT_FETCH, file=name))
                continue
            if len(data) > room:
                notes.append(_note(NOT_KEPT_ROOM, file=name))
                continue
            room -= len(data)
            found = entry.get("data_class")
            made = Produced(
                id=new_id(),
                name=name,
                media_type=_media_type(data, entry.get("media_type")),
                size=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                data_class=highest([found, data_class]) if found in DATA_CLASSES else data_class,
                data=data,
            )
            files.append(made)
        if len(entries) > PRODUCED_MAX:
            notes.append(_note(NOT_KEPT_COUNT, limit=PRODUCED_MAX))
        return files, notes


def _note(code: str, *, file: str = "", limit: int = 0) -> dict[str, Any]:
    return {"code": code, **({"file": file} if file else {}), **({"limit": limit} if limit else {})}


def fitted(payload: Mapping[str, Any], limit: int) -> str:
    """The answer as JSON of at most `limit` characters: its long parts are shortened inside it
    and marked as cut, so that it stays readable when it is read again for the line."""
    data = dict(payload)
    text = json.dumps(data, ensure_ascii=False)
    while len(text) > limit and _shorten(data):
        text = json.dumps(data, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "\n[…]"


def _shorten(data: dict[str, Any]) -> bool:
    """Halves the longest of the printed texts and the changes; False where none can be."""
    sizes = {
        key: len(json.dumps(data[key], ensure_ascii=False))
        for key in ("stdout", "stderr", "changes")
        if isinstance(data.get(key), list if key == "changes" else str)
        and len(data[key]) > (0 if key == "changes" else _SHORTEST)
    }
    if not sizes:
        return False
    key = max(sizes, key=lambda k: sizes[k])
    data[key] = data[key][: len(data[key]) // 2]
    data["truncated" if key == "changes" else f"{key}_truncated"] = True
    return True


def _remember(file_id: str, data: bytes) -> str:
    if len(_digests) >= _DIGESTS_MAX:
        _digests.clear()
    _digests[file_id] = hashlib.sha256(data).hexdigest()
    return _digests[file_id]


def _text(value: object, limit: int) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _number(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _comparison(payload: Mapping[str, Any]) -> dict[str, Any]:
    summary = payload.get("summary")
    summary = summary if isinstance(summary, Mapping) else {}
    found = payload.get("changes")
    found = found if isinstance(found, list) else []
    changes = []
    for change in found[:_CHANGES_MAX]:
        if not isinstance(change, Mapping) or change.get("type") not in (
            "added",
            "removed",
            "changed",
        ):
            continue
        words = change.get("words")
        words = words if isinstance(words, list) else []
        changes.append(
            {
                "type": change["type"],
                "old_position": _number(change.get("old_position")),
                "new_position": _number(change.get("new_position")),
                "old_text": _text(change.get("old_text"), _PASSAGE_MAX),
                "new_text": _text(change.get("new_text"), _PASSAGE_MAX),
                "words": [
                    [w[0], _text(w[1], _PASSAGE_MAX)]
                    for w in words[:_WORDS_MAX]
                    if isinstance(w, list) and len(w) == 2 and w[0] in ("equal", "delete", "insert")
                ],
            }
        )
    return {
        "summary": {k: _number(summary.get(k)) or 0 for k in ("added", "removed", "changed")},
        "changes": changes,
        "truncated": payload.get("truncated") is True or len(found) > _CHANGES_MAX,
    }


def display(tool: str, text: str | None, files: list[dict[str, Any]]) -> dict[str, Any]:
    """What the browser shows of a call, read from the stored text of its result, live and later
    alike."""
    try:
        payload = json.loads(text or "")
    except ValueError:
        payload = None
    payload = payload if isinstance(payload, Mapping) else {}
    said = payload.get("notes")
    notes = [_text(n, 500) for n in said if n] if isinstance(said, list) else []
    own = payload.get("workplace_notes")
    skipped = [
        _note(n["code"], file=_text(n.get("file"), NAME_MAX), limit=_number(n.get("limit")) or 0)
        for n in (own if isinstance(own, list) else [])
        if isinstance(n, Mapping) and n.get("code") in _NOTE_CODES
    ]
    shown: dict[str, Any] = {
        "tool": tool,
        "files": files,
        "notes": notes[:_NOTES_MAX],
        "skipped": skipped[:_NOTES_MAX],
    }
    if tool in RUN_TOOLS and "status" in payload:
        shown["run"] = {
            "status": _text(payload.get("status"), 32),
            "exit_code": _number(payload.get("exit_code")),
            "stdout": _text(payload.get("stdout"), _STDOUT_MAX),
            "stderr": _text(payload.get("stderr"), _STDERR_MAX),
            "truncated": bool(payload.get("stdout_truncated") or payload.get("stderr_truncated")),
        }
    if tool == COMPARE_TOOL and payload.get("ok") is True:
        shown["comparison"] = _comparison(payload)
    return shown
