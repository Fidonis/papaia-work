"""The search in the files of one conversation, behind the tool `search_files`: the files sent in
it and the files of its project.

The passages of these files (`files/passages.py`) are ranked by the words of the question and,
where vectors exist and the question has one, by their meaning; the two rankings are merged by the
places a passage has in them. The conversation and its owner come from the caller, never from the
arguments of the model. One file's text is held at a time, and the counting and comparing run in a
worker thread. The files of a project have no vectors: they are searched by words.

The answer has the shape of a knowledge search (`mcp/knowledge.py`): a hit names the file and,
where known, the page, so citations and the list of sources are the same.
"""

from __future__ import annotations

import asyncio
import heapq
import math
from array import array
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import (
    Conversation,
    ConversationProject,
    FileVectors,
    MessageFile,
    Project,
    ProjectFile,
)
from work_bff.files import passages

DEFAULT_HITS = 8
MAX_HITS = 20
QUERY_MAX_CHARS = 2_000
# Of each ranking, before the two are merged.
_RANKED = 50
# The constant of reciprocal rank fusion.
_FUSION = 60


class BadQuestion(ValueError):
    """Arguments that ask for nothing that can be searched; the message goes to the model."""


@dataclass(frozen=True, slots=True)
class Question:
    query: str = ""
    page: int | None = None
    # A part of the name of the file to search in.
    file: str = ""
    limit: int = DEFAULT_HITS


def question(arguments: Mapping[str, Any]) -> Question:
    """The arguments of a call, checked."""
    query = arguments.get("query", "")
    file = arguments.get("file", "")
    page = arguments.get("page")
    limit = arguments.get("limit", DEFAULT_HITS)
    if not isinstance(query, str) or not isinstance(file, str):
        raise BadQuestion("`query` and `file` are texts.")
    if page is not None and (type(page) is not int or page < 1):
        raise BadQuestion("`page` is a page number from 1.")
    if type(limit) is not int or limit < 1:
        raise BadQuestion("`limit` is a number from 1.")
    query = query.strip()[:QUERY_MAX_CHARS]
    if not query and page is None:
        raise BadQuestion("Give `query`, the words to look for, or `page`.")
    return Question(query, page, file.strip()[:200], min(limit, MAX_HITS))


class QueryVectors(Protocol):
    async def __call__(self, query: str) -> tuple[list[float], str] | None:
        """The vector of `query` and what stored vectors must belong to; None: by words only."""
        ...


def pack(vectors: list[list[float]]) -> bytes:
    """The vectors, each of length 1, as float32 one after the other."""
    packed = array("f")
    for vector in vectors:
        packed.extend(normalized(vector))
    return packed.tobytes()


def normalized(vector: list[float]) -> list[float]:
    length = math.sqrt(math.sumprod(vector, vector))
    return [x / length for x in vector] if length else vector


def _closeness(query: list[float], data: bytes, count: int) -> list[float]:
    """The cosine of `query` (of length 1) with each of the `count` stored vectors; nothing for
    vectors of another size."""
    size = len(query)
    if len(data) != count * size * 4:
        return []
    view = memoryview(data).cast("f")
    return [math.sumprod(query, view[i * size : (i + 1) * size]) for i in range(count)]


@dataclass(frozen=True, slots=True)
class _File:
    id: str
    name: str
    page_offsets: list[int] | None
    state: str | None
    model: str | None
    # A file of the conversation's project.
    project: bool = False


async def _files(db: AsyncSession, conversation_id: str, owner: str) -> list[_File]:
    """The sent files with text of the person's own conversation, then those of its project."""
    rows = await db.execute(
        select(
            MessageFile.id,
            MessageFile.name,
            MessageFile.page_offsets,
            MessageFile.search_state,
            MessageFile.search_model,
        )
        .join(Conversation, Conversation.id == MessageFile.conversation_id)
        .where(
            Conversation.id == conversation_id,
            Conversation.owner == owner,
            MessageFile.message_id.is_not(None),
            MessageFile.text_chars > 0,
        )
        .order_by(MessageFile.created_at, MessageFile.position, MessageFile.id)
    )
    files = [_File(*row) for row in rows]
    of_project = await db.execute(
        select(ProjectFile.id, ProjectFile.name, ProjectFile.page_offsets)
        .join(Project, Project.id == ProjectFile.project_id)
        .join(ConversationProject, ConversationProject.project_id == Project.id)
        .where(
            ConversationProject.conversation_id == conversation_id,
            Project.owner == owner,
            ProjectFile.text_chars > 0,
        )
        .order_by(ProjectFile.created_at, ProjectFile.id)
    )
    files += [_File(*row, state=None, model=None, project=True) for row in of_project]
    return files


async def _text(sessionmaker: async_sessionmaker[AsyncSession], file: _File) -> str:
    table = ProjectFile if file.project else MessageFile
    async with sessionmaker() as db:
        return await db.scalar(select(table.text).where(table.id == file.id)) or ""


def _counted(
    file: _File, text: str, wanted: list[passages.Term]
) -> tuple[list[passages.Passage], passages.Counted]:
    cut = passages.split(text, file.page_offsets)
    return cut, passages.count(file.name, text, cut, wanted)


async def _by_meaning(
    sessionmaker: async_sessionmaker[AsyncSession],
    files: list[_File],
    vector: list[float],
    model: str,
) -> list[tuple[int, int]]:
    """(file, passage) of the closest passages, the closest first."""
    best: list[tuple[float, int, int]] = []
    vector = normalized(vector)
    for index, file in enumerate(files):
        if file.state != "ready" or file.model != model:
            continue
        async with sessionmaker() as db:
            batches = (
                await db.execute(
                    select(FileVectors.first, FileVectors.count, FileVectors.data).where(
                        FileVectors.file_id == file.id
                    )
                )
            ).all()
        for first, count, data in batches:
            for n, close in enumerate(await asyncio.to_thread(_closeness, vector, data, count)):
                item = (close, -index, -(first + n))
                if len(best) < _RANKED:
                    heapq.heappush(best, item)
                else:
                    heapq.heappushpop(best, item)
    return [(-index, -number) for _, index, number in sorted(best, reverse=True)]


def _merged(*rankings: list[tuple[int, int]]) -> list[tuple[int, int]]:
    scores: dict[tuple[int, int], float] = {}
    for ranking in rankings:
        for place, key in enumerate(ranking[:_RANKED]):
            scores[key] = scores.get(key, 0.0) + 1 / (_FUSION + place)
    return sorted(scores, key=lambda key: (-scores[key], key))


async def find(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    conversation_id: str,
    owner: str,
    asked: Question,
    vectors: QueryVectors | None = None,
) -> dict[str, Any]:
    """The passages of the conversation's files that match `asked` best."""
    async with sessionmaker() as db:
        files = await _files(db, conversation_id, owner)
    if asked.file:
        name = asked.file.casefold()
        files = [f for f in files if name in f.name.casefold()]
        if not files:
            return _answer([], "No attached file has such a name.")
    wanted = passages.terms(asked.query)
    cut: list[list[passages.Passage]] = []
    counted: list[passages.Counted] = []
    for file in files:
        text = await _text(sessionmaker, file)
        of_file, in_file = await asyncio.to_thread(_counted, file, text, wanted)
        cut.append(of_file)
        counted.append(in_file)
    by_words = await asyncio.to_thread(passages.rank, counted, len(wanted))
    if asked.page is not None:
        on_page = [
            (index, number)
            for index, of_file in enumerate(cut)
            for number, passage in enumerate(of_file)
            if passage.page == asked.page
        ]
        places = {key: place for place, key in enumerate(by_words)}
        chosen = sorted(on_page, key=lambda key: places.get(key, len(places)))[: asked.limit]
        if not chosen:
            return _answer([], "No file has this page, or its pages are not known.")
    else:
        closest: list[tuple[int, int]] = []
        if vectors is not None and any(f.state == "ready" for f in files):
            found = await vectors(asked.query)
            if found is not None:
                closest = await _by_meaning(sessionmaker, files, *found)
        chosen = _merged(by_words, closest)[: asked.limit]
    # A vector may be left of a file that was cut anew.
    chosen = [(index, number) for index, number in chosen if number < len(cut[index])]
    pieces: dict[tuple[int, int], str] = {}
    for index in dict.fromkeys(index for index, _ in chosen):
        text = await _text(sessionmaker, files[index])
        for key in chosen:
            if key[0] == index:
                passage = cut[index][key[1]]
                pieces[key] = text[passage.start : passage.end].strip()
    hits: list[dict[str, Any]] = []
    for index, number in chosen:
        file = files[index]
        passage = cut[index][number]
        hit: dict[str, Any] = {
            "id": f"{file.id}:{number}",
            "payload": {"file_name": file.name, "source": file.id, "chunk_index": number},
            "text": pieces[index, number],
        }
        if passage.page is not None:
            hit["page_start"] = hit["page_end"] = passage.page
        hits.append(hit)
    return _answer(hits, "" if hits else "No passage of the files matches these words.")


def _answer(hits: list[dict[str, Any]], note: str) -> dict[str, Any]:
    answer: dict[str, Any] = {"results": hits, "count": len(hits)}
    if note:
        answer["note"] = note
    return answer
