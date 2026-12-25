"""The vectors of the files, for the search by meaning.

`Embeddings` calls the embedding model of the platform (`WORK_EMBEDDING_MODEL`, the alias
`papaia-embed`) under the rules of every model call: only where the workplace's key lists it,
never while the platform is halted, with the data class of what the request carries, and not
above the class of its route. A file is sent with the class of files, or with the class its
conversation holds where that is higher. `Indexer` makes the vectors of files in the background,
one file at a time, the newest first, for the conversations that have the file search switched
on; before each request it looks again whether that still holds.

Without a model, or where it refuses, a file is marked `words` and searched by words only; a
model that does not answer is asked again later, and a file that fails `ATTEMPTS` times is marked
too, so it does not hold up the others. What was already made is kept and gone on from.

`Indexer.reconcile` keeps the marks true to the gateway: with another model behind the alias the
vectors are made anew, and a model that comes (back), also at a start, is asked again for the
files marked `words`. So is one that did not answer, `RETRY_AFTER` seconds later.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import time
from collections.abc import Callable
from typing import Any

from papaia_kit.halt import HaltGuard
from sqlalchemy import delete, exists, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.config import Settings
from work_bff.db import Conversation, ConversationServer, FileVectors, MessageFile
from work_bff.engine.classes import highest, of_conversation, route_exceeded
from work_bff.engine.llm import LLMClient, LLMError
from work_bff.files import passages, search
from work_bff.mcp.builtin import FILES_ID

logger = logging.getLogger(__name__)

# Passages in one request to the model.
BATCH = 16
# Seconds between two looks for work nobody announced, and after a failure.
IDLE = 60.0
# Failures of the model for one file before it is searched by words only.
ATTEMPTS = 5
# Seconds until files given up on for a model that did not answer are tried again.
RETRY_AFTER = 3600.0
# The `user` of a model request: a pseudonym of the owner's `sub`.
_Pseudonym = Callable[[str], str]


class Embeddings:
    def __init__(
        self, llm: LLMClient, *, settings: Settings, catalog: Any, halt: HaltGuard
    ) -> None:
        self._llm = llm
        self._model = settings.embedding_model
        self._settings = settings
        self.file_class = settings.file_class
        self._catalog = catalog
        self._halt = halt

    async def class_of(self, db: AsyncSession, conversation_id: str) -> str:
        """The class a request about the files of a conversation names: that of files, or what
        the conversation holds where that is higher. A conversation's class never drops, also
        where a setting is lowered."""
        held = await of_conversation(db, conversation_id, self._settings)
        return highest([self.file_class, held])

    async def mark(self) -> str:
        """What stored vectors belong to: the alias, the model behind it and the cutting of the
        passages."""
        behind = await self._llm.model_behind(self._model)
        digest = hashlib.sha256(behind.encode()).hexdigest()[:16]
        return f"{passages.SPLITTER}:{self._model}:{digest}"

    async def available(self) -> bool:
        """Whether the key has the model; LLMError when the gateway does not say."""
        return bool(self._model) and await self._llm.has_model(self._model)

    def refused(self, data_class: str) -> bool:
        catalog = self._catalog.get() if self._catalog is not None else None
        return route_exceeded(catalog, self._model, data_class) is not None

    def halted(self) -> bool:
        return self._halt.halted()

    async def embed(self, texts: list[str], *, data_class: str, user: str) -> list[list[float]]:
        return await self._llm.embed(
            model=self._model, texts=texts, user=user, data_class=data_class
        )


class FileSearch:
    """`search_files` in one conversation of one person, for the steps of that conversation."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        embeddings: Embeddings,
        *,
        conversation_id: str,
        owner: str,
        user: str,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._embeddings = embeddings
        self._conversation_id = conversation_id
        self._owner = owner
        self._user = user

    @property
    def data_class(self) -> str:
        return self._embeddings.file_class

    async def find(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """The passages that match; `search.BadQuestion` for arguments that ask for nothing."""
        return await search.find(
            self._sessionmaker,
            conversation_id=self._conversation_id,
            owner=self._owner,
            asked=search.question(arguments),
            vectors=self._vector,
        )

    async def _vector(self, query: str) -> tuple[list[float], str] | None:
        """The vector of the model's question, which it wrote with the whole conversation in
        view: it takes the conversation's class, at least that of files. None: by words only."""
        embeddings = self._embeddings
        async with self._sessionmaker() as db:
            data_class = await embeddings.class_of(db, self._conversation_id)
        if embeddings.halted() or embeddings.refused(data_class):
            return None
        try:
            if not await embeddings.available():
                return None
            vectors = await embeddings.embed([query], data_class=data_class, user=self._user)
            mark = await embeddings.mark()
        except LLMError as exc:
            logger.warning("search by words only: %s %s", exc.code, exc.detail[:300])
            return None
        return vectors[0], mark


def _permanent(error: LLMError) -> bool:
    """A refusal that asking again does not change: the request, the key or its data class."""
    return error.status is not None and 400 <= error.status < 500 and error.status != 429


def _switched_on() -> Any:
    """Whether the conversation of a file has the file search switched on."""
    return exists().where(
        ConversationServer.conversation_id == MessageFile.conversation_id,
        ConversationServer.server_id == FILES_ID,
    )


class Indexer:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        embeddings: Embeddings,
        *,
        pseudonym: _Pseudonym,
        may_write: Callable[[], bool],
    ) -> None:
        self._sessionmaker = sessionmaker
        self._embeddings = embeddings
        self._pseudonym = pseudonym
        # Not while the platform is halted or work-db is behind the erasure journal.
        self._may_write = may_write
        self._wake = asyncio.Event()
        self._failures: dict[str, int] = {}
        self._usable = False  # whether the last reconcile found a model to ask
        # Since when a file is given up on because the model did not answer.
        self._gave_up: float | None = None

    def wake(self) -> None:
        """There may be new work: a file was uploaded or the search switched on."""
        self._wake.set()

    async def reconcile(self) -> None:
        """Brings the marks of the files in line with the gateway as it is now. Nothing changes
        while the gateway does not say."""
        embeddings = self._embeddings
        if not self._may_write() or embeddings.halted():
            return
        try:
            usable = await embeddings.available() and not embeddings.refused(embeddings.file_class)
            mark = await embeddings.mark() if usable else ""
        except LLMError as exc:
            logger.warning("search vectors not looked at: %s %s", exc.code, exc.detail[:300])
            return
        state = MessageFile.search_state
        again = self._gave_up is not None and time.monotonic() - self._gave_up >= RETRY_AFTER
        async with self._sessionmaker() as db, db.begin():
            if not usable:
                # The vectors stay, so nothing is made twice when the model is back.
                await db.execute(
                    update(MessageFile).where(state == "ready").values(search_state="words")
                )
            else:
                await db.execute(
                    update(MessageFile)
                    .where(state == "ready", MessageFile.search_model != mark)
                    .values(search_state=None)
                )
                if not self._usable or again:
                    await db.execute(
                        update(MessageFile).where(state == "words").values(search_state=None)
                    )
        self._usable = usable
        if again:
            self._gave_up = None

    async def watch(self) -> None:
        """Runs until cancelled."""
        while True:
            self._wake.clear()
            try:
                await self.reconcile()
                while await self.step():
                    pass
            except Exception:
                logger.exception("making the search vectors of a file failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), IDLE)

    async def step(self) -> bool:
        """Makes the vectors of the newest waiting file; False when there is nothing to do now."""
        if not self._may_write() or self._embeddings.halted():
            return False
        found = await self._next()
        if found is None:
            return False
        file_id, name, page_offsets, owner = found
        try:
            # A gateway that does not say which models there are is no failure of the file.
            available = await self._embeddings.available()
        except LLMError as exc:
            logger.warning("search vectors not made: %s %s", exc.code, exc.detail[:300])
            return False
        if not available:
            await self._mark(file_id, "words")
            return True
        try:
            done = await self._index(file_id, name, page_offsets, owner)
        except LLMError as exc:
            logger.warning("search vectors not made: %s %s", exc.code, exc.detail[:300])
            failures = self._failures.get(file_id, 0) + 1
            self._failures[file_id] = failures
            if not _permanent(exc):
                if failures < ATTEMPTS:
                    return False
                self._gave_up = self._gave_up or time.monotonic()
            await self._mark(file_id, "words")
            done = True
        if done:
            self._failures.pop(file_id, None)
        return done

    async def _next(self) -> tuple[str, str, list[int] | None, str] | None:
        async with self._sessionmaker() as db:
            row = (
                await db.execute(
                    select(
                        MessageFile.id,
                        MessageFile.name,
                        MessageFile.page_offsets,
                        Conversation.owner,
                    )
                    .join(Conversation, Conversation.id == MessageFile.conversation_id)
                    .where(
                        MessageFile.search_state.is_(None),
                        MessageFile.text_chars > 0,
                        _switched_on(),
                    )
                    # What was just attached does not wait for what is stored.
                    .order_by(MessageFile.created_at.desc(), MessageFile.id)
                    .limit(1)
                )
            ).first()
        return None if row is None else (row[0], row[1], row[2], row[3])

    async def _class_of(self, file_id: str) -> str | None:
        """The class the text of the file is sent with now; None where none of it is to be
        sent: the file is gone, or its conversation has the search switched off."""
        async with self._sessionmaker() as db:
            conversation_id = await db.scalar(
                select(MessageFile.conversation_id).where(MessageFile.id == file_id, _switched_on())
            )
            if conversation_id is None:
                return None
            return await self._embeddings.class_of(db, conversation_id)

    async def _mark(self, file_id: str, state: str, **values: Any) -> None:
        async with self._sessionmaker() as db, db.begin():
            await db.execute(
                update(MessageFile)
                .where(MessageFile.id == file_id)
                .values(search_state=state, **values)
            )

    async def _index(
        self, file_id: str, name: str, page_offsets: list[int] | None, owner: str
    ) -> bool:
        async with self._sessionmaker() as db:
            row = (
                await db.execute(
                    select(
                        MessageFile.text,
                        MessageFile.search_model,
                        MessageFile.search_done,
                        MessageFile.search_total,
                    ).where(MessageFile.id == file_id)
                )
            ).first()
        if row is None:
            return True  # deleted meanwhile
        text, model, done, total = row
        cut = await asyncio.to_thread(passages.split, text, page_offsets)
        mark = await self._embeddings.mark()
        # Vectors of another model or cutting are of no use; else go on where it stopped.
        if model != mark or total != len(cut) or done is None:
            done = 0
            async with self._sessionmaker() as db, db.begin():
                await db.execute(delete(FileVectors).where(FileVectors.file_id == file_id))
                await db.execute(
                    update(MessageFile)
                    .where(MessageFile.id == file_id)
                    .values(search_model=mark, search_done=0, search_total=len(cut))
                )
        user = self._pseudonym(owner)
        for first in range(done, len(cut), BATCH):
            if not self._may_write() or self._embeddings.halted():
                return False
            data_class = await self._class_of(file_id)
            if data_class is None:
                return True  # what was made stays; switched on again, it is gone on from
            if self._embeddings.refused(data_class):
                await self._mark(file_id, "words")
                return True
            batch = cut[first : first + BATCH]
            vectors = await self._embeddings.embed(
                [f"{name}\n{text[p.start : p.end]}" for p in batch],
                data_class=data_class,
                user=user,
            )
            data = await asyncio.to_thread(search.pack, vectors)
            try:
                async with self._sessionmaker() as db, db.begin():
                    db.add(FileVectors(file_id=file_id, first=first, count=len(batch), data=data))
                    await db.execute(
                        update(MessageFile)
                        .where(MessageFile.id == file_id)
                        .values(search_done=first + len(batch))
                    )
            except IntegrityError:
                return True  # deleted meanwhile
        await self._mark(file_id, "ready")
        return True
