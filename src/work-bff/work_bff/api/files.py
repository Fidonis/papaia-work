"""Files of a conversation: upload one to send it with the next message, remove one that was not
sent, open one again, and keep a sent one among the person's own documents (`files/keep.py`).

The file is the request body as it is (no multipart), so its size can be capped early; its name
comes percent-encoded in `X-File-Name`, not in the address, which access logs keep. Reading
it can take minutes (OCR of a scan), longer than a proxy waits for a silent answer, so the
upload answers with a stream: comments while the file is read, then `file.stored` with the file,
or `file.refused` with the error envelope. What can be refused before (the conversation, the
size, the room of the person, too many uploads of one person at once) is answered as an error.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import partial
from typing import Annotated, Any
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from papaia_kit.authz import Effect
from sqlalchemy import delete, select
from sqlalchemy.orm import undefer
from starlette.types import Receive, Scope, Send

from work_bff.api.schemas import FileOut
from work_bff.audit import operation_event
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.sessions import Principal
from work_bff.db import Conversation, McpServer, MessageFile
from work_bff.engine.attachments import file_dict
from work_bff.engine.classes import of_conversation
from work_bff.engine.turns import sse
from work_bff.error_handlers import file_refusal, refusal
from work_bff.errors import Source, Target, translate
from work_bff.files import keep, store
from work_bff.files.extract import Content, FileRefused
from work_bff.guard import Acting, audited, require_effect
from work_bff.mcp.audit import OBJECT_TYPE, catalog_id
from work_bff.mcp.service import McpService
from work_bff.state import AppState, get_state

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/conversations/{conversation_id}/files", tags=["files"])
State = Annotated[AppState, Depends(get_state)]

# Seconds between two comments of the upload's stream while the file is read.
KEEPALIVE = 15.0
# Uploads one person may have in work at a time: each holds its file in memory while it waits for
# the extraction, which everybody shares. The composer sends one file after the other.
PER_PERSON = 2


class _Upload(StreamingResponse):
    """Gives the person's place back when the answer ends, however it ends: the generator's
    own `finally` does not run where it was never started."""

    def __init__(self, *args: Any, release: Callable[[], None], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._release = release

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._release()


def _release(uploads: Counter[str], sub: str) -> None:
    uploads[sub] -= 1
    if uploads[sub] <= 0:
        del uploads[sub]


@router.post("", response_class=StreamingResponse)
async def upload(
    conversation_id: str,
    request: Request,
    principal: CurrentPrincipal,
    state: State,
    x_file_name: Annotated[str, Header(min_length=1, max_length=4096)],
) -> StreamingResponse:
    async with state.db.sessionmaker() as db:
        found = await db.scalar(
            select(Conversation.id).where(
                Conversation.id == conversation_id, Conversation.owner == principal.sub
            )
        )
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")

    async def add(name: str, data: bytes, content: Content) -> FileOut:
        row = await store.add(
            state.db.sessionmaker,
            state.files_lock,
            owner=principal.sub,
            conversation_id=conversation_id,
            name=name,
            data=data,
            content=content,
            quota=state.settings.files_person_max_bytes,
        )
        state.indexer.wake()
        return FileOut.model_validate(file_dict(row))

    return await receive(request, state, principal, x_file_name, add)


async def receive(
    request: Request,
    state: AppState,
    principal: Principal,
    x_file_name: str,
    add: Callable[[str, bytes, Content], Awaitable[FileOut]],
) -> StreamingResponse:
    """The upload of one file, for a conversation or a project: the body is read, then the file,
    and `add` keeps it. What can be refused before the answer starts is refused as an error."""
    if state.uploads[principal.sub] >= PER_PERSON:
        # Read and thrown away, so the answer arrives instead of a broken connection.
        async for _ in request.stream():
            pass
        raise FileRefused("busy")
    state.uploads[principal.sub] += 1
    release = partial(_release, state.uploads, principal.sub)
    try:
        limit = await state.extractor.max_bytes(state.settings.file_max_bytes)
        data = await _body(request, limit)
        await store.sweep(state.db.sessionmaker)
        async with state.db.sessionmaker() as db:
            used = await store.used(db, principal.sub)
        if used + len(data) > state.settings.files_person_max_bytes:
            raise FileRefused("storage_full")
        name = store.clean_name(unquote(x_file_name))
        return _Upload(
            _read_and_keep(request, state, name, data, add),
            release=release,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
        )
    except BaseException:
        release()
        raise


async def _body(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise FileRefused("file_too_large")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise FileRefused("file_too_large")
    if not data:
        raise FileRefused("file_empty")
    return bytes(data)


async def _read_and_keep(
    request: Request,
    state: AppState,
    name: str,
    data: bytes,
    add: Callable[[str, bytes, Content], Awaitable[FileOut]],
) -> AsyncIterator[bytes]:
    reading = asyncio.create_task(state.extractor.read(data))
    try:
        while not reading.done():
            yield b": reading\n\n"
            await asyncio.wait({reading}, timeout=KEEPALIVE)
        stored = await add(name, data, reading.result())
        yield sse("file.stored", stored.model_dump())
    except FileRefused as exc:
        yield sse("file.refused", file_refusal(request, exc).to_dict())
    except Exception as exc:
        # The status is sent: the failure goes into the stream, as the envelope of a 500.
        logger.exception("reading an uploaded file failed")
        envelope = refusal(request, Target("PK-INTERNAL-001"), cause=type(exc).__name__)
        yield sse("file.refused", envelope.to_dict())
    finally:
        # The person stopped the upload: the file is not read on.
        reading.cancel()


@router.delete(
    "/{file_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[audited("discard_file", Effect.DELETE, object_type="file", param="file_id")],
)
async def discard(
    conversation_id: str, file_id: str, principal: CurrentPrincipal, state: State
) -> Response:
    """Remove a file that was uploaded and not sent, and so free its room. A sent file belongs
    to its message and goes with it."""
    own = select(Conversation.id).where(
        Conversation.id == conversation_id, Conversation.owner == principal.sub
    )
    here = (MessageFile.id == file_id, MessageFile.conversation_id.in_(own))
    async with state.db.sessionmaker() as db, db.begin():
        removed = await db.scalar(
            delete(MessageFile)
            .where(*here, MessageFile.message_id.is_(None))
            .returning(MessageFile.id)
        )
        if removed is None:
            sent = await db.scalar(select(MessageFile.id).where(*here))
            if sent is not None:
                raise HTTPException(status.HTTP_409_CONFLICT, detail="file_sent")
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{file_id}")
async def download(
    conversation_id: str, file_id: str, principal: CurrentPrincipal, state: State
) -> Response:
    """The file as the person brought it, always as a download: it is foreign content and is
    never shown as a page of the workplace."""
    async with state.db.sessionmaker() as db:
        row = await db.scalar(
            select(MessageFile)
            .join(Conversation, Conversation.id == MessageFile.conversation_id)
            .where(
                MessageFile.id == file_id,
                MessageFile.conversation_id == conversation_id,
                Conversation.owner == principal.sub,
            )
            .options(undefer(MessageFile.data))
        )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    # The name in UTF-8 (RFC 6266), a fixed ASCII name before it.
    disposition = f"attachment; filename=\"file\"; filename*=UTF-8''{quote(row.name, safe='')}"
    return Response(
        row.data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": disposition,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


async def _sent_file(
    state: AppState, principal: Principal, conversation_id: str, file_id: str
) -> tuple[MessageFile, str]:
    """A file the person sent, with its text and the class of its conversation."""
    async with state.db.sessionmaker() as db:
        row = await db.scalar(
            select(MessageFile)
            .join(Conversation, Conversation.id == MessageFile.conversation_id)
            .where(
                MessageFile.id == file_id,
                MessageFile.conversation_id == conversation_id,
                MessageFile.message_id.is_not(None),
                Conversation.owner == principal.sub,
            )
            .options(undefer(MessageFile.text))
        )
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
        data_class = await of_conversation(db, conversation_id, state.settings, with_files=True)
    return row, data_class


async def _own_documents(state: AppState, principal: Principal) -> tuple[McpService, McpServer]:
    server = await keep.server_of(state.mcp, principal)
    if state.mcp is None or server is None:
        raise FileRefused("keep_off")
    return state.mcp, server


def _hold(
    keeping: dict[str, set[str]], sub: str, file_id: str, *, limit: int | None = None
) -> Callable[[], None]:
    """Marks a file as in work for its person and returns what gives it back. Refused while
    the file is in work already and, with `limit`, while that many files are. It does not await:
    requests arriving together see each other."""
    held = keeping.get(sub, set())
    if file_id in held or (limit is not None and len(held) >= limit):
        raise FileRefused("keep_busy")
    keeping.setdefault(sub, set()).add(file_id)

    def release() -> None:
        files = keeping.get(sub, set())
        files.discard(file_id)
        if not files:
            keeping.pop(sub, None)

    return release


def _kept(state: AppState, release: Callable[[], None], task: asyncio.Task[None]) -> None:
    state.background.discard(task)
    release()
    # Read here: a person who left the page reads no answer. A refusal is in the audit row.
    error = None if task.cancelled() else task.exception()
    if error is not None and not isinstance(error, FileRefused):
        logger.error("keeping a file failed", exc_info=error)


async def _record(state: AppState, acting: Acting, server: McpServer, error: str | None) -> None:
    """The caller row of a call that changed the person's documents, as for a confirmed tool."""
    event = operation_event(
        acting.principal,
        acting.request,
        result="error" if error else "allowed",
        object_ref={"type": OBJECT_TYPE, "id": server.id},
        error_code=error,
        role="caller",
    )
    try:
        await state.audit.record_alone(event, state.db.sessionmaker)
    except Exception:
        # The server has acted by now (see `mcp/audit.py`).
        logger.exception("audit row of a kept file not written")


@router.post("/{file_id}/keep", response_class=StreamingResponse)
async def keep_file(
    conversation_id: str,
    file_id: str,
    request: Request,
    principal: CurrentPrincipal,
    state: State,
) -> StreamingResponse:
    """Keep a sent file among the person's own documents. A long text takes minutes, so the
    answer is a stream like the upload's: `file.kept`, or `file.refused` with the envelope."""
    file, data_class = await _sent_file(state, principal, conversation_id, file_id)
    service, server = await _own_documents(state, principal)
    release = _hold(state.keeping, principal.sub, file_id, limit=PER_PERSON)
    try:
        acting = await require_effect(
            state, principal, keep.ADD, Effect.WRITE, catalog_id=catalog_id(server)
        )
    except BaseException:
        release()
        raise

    async def store_it() -> None:
        # Whatever ends the call, also a shutdown, the server may have acted: a row is written.
        error: str | None = "PK-INTERNAL-001"
        try:
            await keep.keep(service, principal, server, file, data_class)
            error = None
        except FileRefused as exc:
            error = translate(Source.FILE, exc.code).code
            raise
        finally:
            await _record(state, acting, server, error)

    # Not cancelled when the person leaves the page: the server would finish all the same,
    # and the row of what it did would be missing.
    storing = asyncio.create_task(store_it())
    state.background.add(storing)
    storing.add_done_callback(partial(_kept, state, release))

    async def events() -> AsyncIterator[bytes]:
        try:
            while not storing.done():
                yield b": storing\n\n"
                await asyncio.wait({storing}, timeout=KEEPALIVE)
            storing.result()
            yield sse("file.kept", {"id": file_id})
        except FileRefused as exc:
            yield sse("file.refused", file_refusal(request, exc).to_dict())
        except Exception as exc:
            envelope = refusal(request, Target("PK-INTERNAL-001"), cause=type(exc).__name__)
            yield sse("file.refused", envelope.to_dict())

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@router.delete("/{file_id}/keep", status_code=status.HTTP_204_NO_CONTENT)
async def drop_file(
    conversation_id: str, file_id: str, principal: CurrentPrincipal, state: State
) -> Response:
    """Take a kept file out of the person's own documents again."""
    await _sent_file(state, principal, conversation_id, file_id)
    service, server = await _own_documents(state, principal)
    # Not while the file is still being kept: the document would come back after the removal.
    release = _hold(state.keeping, principal.sub, file_id)
    try:
        acting = await require_effect(
            state, principal, keep.DELETE, Effect.DELETE, catalog_id=catalog_id(server)
        )
        # A row also where the call ends unexpectedly, as for keeping.
        error: str | None = "PK-INTERNAL-001"
        try:
            await keep.drop(service, principal, server, file_id)
            error = None
        except FileRefused as exc:
            error = translate(Source.FILE, exc.code).code
            raise
        finally:
            await _record(state, acting, server, error)
    finally:
        release()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
