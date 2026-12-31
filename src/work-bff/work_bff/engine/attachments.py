"""What a model request gets of the files of a conversation.

The text of a file is foreign content: it stands between the markers of `block`, with a random
tag, a file name and the data class of files, in the message of the person that carries it.

The texts of a request share one budget of characters, smaller for a model whose window the
platform catalogue names and that it would not fit. The newest message that carries files
takes first, its files in equal shares, so one long file does not crowd out the others; older
files get what is left. A file that does not fit is cut, or left out with a note that says so,
and the answer records it (`Message.file_notes`), which the conversation shows.

Where the model has the file search of the conversation, a file that does not fit whole is not
cut at the budget: its opening goes, with the hint to search it (`files/search.py`).

A model that sees pictures gets a picture itself (PNG, JPEG or GIF, within a size), the newest
first; otherwise the text read from it. The message holds a reference to the picture, which
`resolve_pictures` replaces only for the request that leaves, so a paused step stores none.

The files of a project (`work_bff.projects`) share the budget; their texts stand between the same
marks in the system message (`block`), and of a picture only the text read from it goes.
"""

from __future__ import annotations

import base64
import secrets
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from work_bff.db import MessageFile

PICTURES = frozenset({"image/png", "image/jpeg", "image/tiff", "image/bmp", "image/gif"})
# The pictures model services take as they are.
PICTURES_SHOWN = frozenset({"image/png", "image/jpeg", "image/gif"})
MAX_PICTURES = 8
MAX_PICTURE_BYTES = 15 * 1024 * 1024
# A shorter part of a longer text says nothing; the file is left out instead.
MIN_PART = 200
# What goes of a file the model searches: how it begins says what it is.
OPENING_CHARS = 1_000
# The catalogue says 4,096 tokens also of a route that declares no window (`papaia_context` of
# the core), so that number is not acted on.
UNDECLARED_WINDOW = 4096
PICTURE_REF = "work-file:"
FILE_OPENS = "<<<FILE-"
PICTURE_GONE = "(The picture is no longer available.)"


@dataclass(frozen=True, slots=True)
class Attached:
    """A sent file, as the context needs it."""

    id: str
    name: str
    media_type: str
    size: int
    pages: int | None
    truncated: bool
    # The start of the text, as far as a request can take it, and the length of all of it.
    text: str
    total: int
    # The state of its search by meaning (`MessageFile.search_state`).
    search_state: str | None = None
    # A picture may go as it is; not one of a project, whose files stand in the system message.
    pictured: bool = True


@dataclass(frozen=True, slots=True)
class Terms:
    """What the files of a step are held to."""

    # WORK_FILE_DATA_CLASS, named with every file.
    data_class: str
    char_budget: int
    picture_max_bytes: int
    # The model of the step sees pictures.
    vision: bool
    # The file search is among the tools of the step.
    search: bool = False
    # It is switched on in the conversation, but the model of the step calls no tools.
    no_tools: bool = False


# For a history without files.
NO_FILES = Terms("professional_secret", 0, 0, vision=False)


@dataclass(frozen=True, slots=True)
class Part:
    """What goes of one file: the picture itself, or the first `sent` characters of its text."""

    picture: bool = False
    sent: int = 0
    # Not whole, and the model can search it.
    search: bool = False


def search_dict(row: MessageFile) -> dict[str, Any] | None:
    """How far the file can be searched; None for one without text."""
    if not row.text_chars:
        return None
    return {
        "state": row.search_state or "pending",
        "done": row.search_done or 0,
        "total": row.search_total or 0,
    }


def file_dict(row: MessageFile) -> dict[str, Any]:
    """A file as the browser gets it."""
    return {
        "id": row.id,
        "name": row.name,
        "media_type": row.media_type,
        "size": row.size,
        "pages": row.pages,
        "chars": row.text_chars,
        "truncated": row.truncated,
        "search": search_dict(row),
    }


def char_budget(limit: int, catalog: Any, model: str) -> int:
    """`limit`, or less where the platform catalogue names a window of `model` that the files
    would not fit: they get about half of it, at three characters per token."""
    data = getattr(catalog, "data", None)
    models = data.get("models") if isinstance(data, Mapping) else None
    for entry in models if isinstance(models, Iterable) else []:
        if not isinstance(entry, Mapping) or entry.get("alias") != model:
            continue
        window = entry.get("context")
        if isinstance(window, int) and window > 0 and window != UNDECLARED_WINDOW:
            return min(limit, window * 3 // 2)
    return limit


async def sent_files(
    db: AsyncSession, message_ids: list[str], *, chars: int
) -> dict[str, list[Attached]]:
    """The files of these messages, by message, in their order. Of each text only the first
    `chars` characters are read: no request takes more."""
    rows = await db.execute(
        select(MessageFile, func.substr(MessageFile.text, 1, chars))
        .where(MessageFile.message_id.in_(message_ids))
        .order_by(MessageFile.position)
    )
    files: dict[str, list[Attached]] = {}
    for row, start in rows:
        files.setdefault(str(row.message_id), []).append(
            Attached(
                id=row.id,
                name=row.name,
                media_type=row.media_type,
                size=row.size,
                pages=row.pages,
                truncated=row.truncated,
                text=start,
                total=row.text_chars,
                search_state=row.search_state,
            )
        )
    return files


def plan(groups: list[list[Attached]], terms: Terms) -> dict[str, Part]:
    """The part of every file; `groups` holds the files of each message, the newest first."""
    parts: dict[str, Part] = {}
    shown = picture_bytes = 0
    budget = terms.char_budget
    for group in groups:
        texts: list[Attached] = []
        for file in group:
            if (
                terms.vision
                and file.pictured
                and file.media_type in PICTURES_SHOWN
                and file.size <= terms.picture_max_bytes
                and shown < MAX_PICTURES
                and picture_bytes + file.size <= MAX_PICTURE_BYTES
            ):
                shown += 1
                picture_bytes += file.size
                parts[file.id] = Part(picture=True)
            else:
                texts.append(file)
        # Equal shares, the shortest first: what one does not need, the longer ones get.
        for index, file in enumerate(sorted(texts, key=lambda f: f.total)):
            share = min(file.total, budget // (len(texts) - index))
            searched = terms.search and share < file.total
            if searched:
                share = min(share, OPENING_CHARS)
            if share < min(file.total, MIN_PART):
                share = 0
            budget -= share
            parts[file.id] = Part(sent=share, search=searched)
    return parts


def note(file: Attached, part: Part, terms: Terms) -> dict[str, Any] | None:
    """What the answer records of a file the model did not get as it is; None when it did."""
    base = {"id": file.id, "name": file.name}
    if part.picture:
        return None
    total = file.total
    if file.media_type in PICTURES and file.pictured:
        reason = "no_vision" if not terms.vision else "limit"
        state = "picture_text" if part.sent else "picture_none"
        partial = {"sent": part.sent, "total": total} if 0 < part.sent < total else {}
        return {**base, "state": state, "reason": reason, **partial}
    if not total:
        return {**base, "state": "empty"}
    if part.search:
        meaning = file.search_state or "pending"
        # What the extraction did not read, the search does not find either.
        cut = {"reason": "cut"} if file.truncated else {}
        found = {"sent": part.sent, "total": total, "meaning": meaning}
        return {**base, "state": "search", **found, **cut}
    why = {"reason": "no_tools"} if terms.no_tools else {}
    if not part.sent:
        return {**base, "state": "none", "total": total, **why}
    if part.sent < total:
        return {**base, "state": "part", "sent": part.sent, "total": total, **why}
    if file.truncated:
        return {**base, "state": "cut", "sent": part.sent}
    return None


def message_content(
    text: str, files: list[Attached], parts: dict[str, Part], terms: Terms
) -> str | list[dict[str, Any]]:
    """The content of a message of the person that carries files: the files, then the text.
    A list of parts where pictures go with it."""
    content: list[dict[str, Any]] = []
    pending = ""
    for file in files:
        part = parts.get(file.id, Part())
        head, tail = _markers(file, terms.data_class)
        if part.picture:
            content.append({"type": "text", "text": f"{pending}{head}\nThe picture follows."})
            content.append({"type": "image_url", "image_url": {"url": f"{PICTURE_REF}{file.id}"}})
            pending = f"{tail}\n\n"
        else:
            pending += f"{head}\n{_body(file, part)}\n{tail}\n\n"
    if not content:
        return pending + text
    content.append({"type": "text", "text": pending + text})
    return content


def block(files: list[Attached], parts: dict[str, Part], terms: Terms) -> str:
    """The files of a project as they stand in the system message."""
    framed: list[str] = []
    for file in files:
        head, tail = _markers(file, terms.data_class)
        framed.append(f"{head}\n{_body(file, parts.get(file.id, Part()))}\n{tail}")
    return "\n\n".join(framed)


def _markers(file: Attached, data_class: str) -> tuple[str, str]:
    tag = secrets.token_hex(6)
    source = f"{file.name} · {file.media_type} · {data_class}"
    if file.pages is not None:
        source += f" · pages: {file.pages}"
    return f"{FILE_OPENS}{tag}>>> {source}", f"<<<END-FILE-{tag}>>>"


def _body(file: Attached, part: Part) -> str:
    """The text of a file as far as it goes, after what the model has to know about it."""
    total = file.total
    notes: list[str] = []
    if file.media_type in PICTURES:
        notes.append(
            "You do not get the picture itself"
            + (", only the text read from it." if total else ", and no text was read from it.")
        )
    elif not total:
        notes.append("No text could be read from this file.")
    if part.search:
        opening = (
            f"Only its opening, {part.sent} of {total} characters, follows."
            if part.sent
            else "None of its text follows."
        )
        notes.append(
            "This file is too long to be sent whole. Find the passages that matter with "
            f"search_files, which names file and page. {opening}"
        )
    elif total and not part.sent:
        notes.append(
            "The text of this file was left out to stay within the space for files. If the "
            "question needs it, say so."
        )
    elif part.sent < total:
        notes.append(
            f"Only the first {part.sent} of {total} characters follow; the rest was left out. "
            "Say so where the answer may depend on the rest."
        )
    if file.truncated and (part.sent or part.search):
        notes.append("The text does not hold all of the file: reading it stopped early.")
    head = " ".join(notes)
    text = file.text[: part.sent]
    return "\n".join(x for x in (f"({head})" if head else "", text) if x)


async def resolve_pictures(
    messages: list[dict[str, Any]],
    load: Callable[[str], Awaitable[tuple[str, bytes] | None]],
    cache: dict[str, str | None],
) -> list[dict[str, Any]]:
    """The messages with the pictures in place of their references; `load` gives the type and
    bytes of a file, None once it is gone."""
    resolved: list[dict[str, Any]] = []
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            resolved.append(message)
            continue
        parts: list[dict[str, Any]] = []
        for part in content:
            url = str((part.get("image_url") or {}).get("url") or "")
            if not url.startswith(PICTURE_REF):
                parts.append(part)
                continue
            file_id = url.removeprefix(PICTURE_REF)
            if file_id not in cache:
                found = await load(file_id)
                cache[file_id] = (
                    None
                    if found is None
                    else f"data:{found[0]};base64,{base64.b64encode(found[1]).decode('ascii')}"
                )
            data = cache[file_id]
            parts.append(
                {"type": "text", "text": PICTURE_GONE}
                if data is None
                else {"type": "image_url", "image_url": {"url": data}}
            )
        resolved.append({**message, "content": parts})
    return resolved
