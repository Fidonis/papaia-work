"""The files tool calls of a conversation produced (`message_tool_files`): downloads for the
person, and pictures the conversation shows. Both are foreign content."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import undefer

from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.sessions import Principal
from work_bff.db import Conversation, MessageToolFile
from work_bff.mcp.sandbox import PICTURE_TYPES
from work_bff.state import AppState, get_state

router = APIRouter(prefix="/api/v1/conversations/{conversation_id}/results", tags=["files"])
State = Annotated[AppState, Depends(get_state)]

_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
}


async def _own(
    state: AppState, principal: Principal, conversation_id: str, file_id: str
) -> MessageToolFile:
    async with state.db.sessionmaker() as db:
        row = await db.scalar(
            select(MessageToolFile)
            .join(Conversation, Conversation.id == MessageToolFile.conversation_id)
            .where(
                MessageToolFile.id == file_id,
                MessageToolFile.conversation_id == conversation_id,
                Conversation.owner == principal.sub,
            )
            .options(undefer(MessageToolFile.data))
        )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return row


@router.get("/{file_id}")
async def download(
    conversation_id: str, file_id: str, principal: CurrentPrincipal, state: State
) -> Response:
    """Always as a download: it is never shown as a page of the workplace."""
    row = await _own(state, principal, conversation_id, file_id)
    disposition = f"attachment; filename=\"file\"; filename*=UTF-8''{quote(row.name, safe='')}"
    return Response(
        row.data,
        media_type="application/octet-stream",
        headers={**_HEADERS, "Content-Disposition": disposition},
    )


@router.get("/{file_id}/picture")
async def picture(
    conversation_id: str, file_id: str, principal: CurrentPrincipal, state: State
) -> Response:
    """A raster picture, told by its content when it was stored, to show in the conversation."""
    row = await _own(state, principal, conversation_id, file_id)
    if row.media_type not in PICTURE_TYPES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return Response(row.data, media_type=row.media_type, headers=_HEADERS)
