"""Debug of one's own conversations (`work_bff.trace_debug`): for one of them, or for all. Only the
signed-in person's, whatever role they have. Without WORK_TRACES_URL, and until the workplace shows
the notice of debug (`trace_debug.NOTICE_SHOWN`), there is none: 404."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from papaia_kit.authz import Effect
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import select

from work_bff import trace_debug
from work_bff.auth.deps import CurrentPrincipal
from work_bff.db import Conversation
from work_bff.guard import acting_as, require_effect
from work_bff.state import AppState, get_state
from work_bff.trace_debug import Place

router = APIRouter(tags=["telemetry"])
State = Annotated[AppState, Depends(get_state)]


class OwnDebug(BaseModel):
    # False while the installation records nothing: then it cannot be switched on.
    available: bool
    active: bool
    expires_at: AwareDatetime | None
    # Of one conversation: what the person passes on. Still there after the end.
    number: str | None
    # Why it is not active any more; None while it is, and if it never was.
    ended: trace_debug.Ended | None


def _everything(principal: CurrentPrincipal, state: State) -> Place:
    if not trace_debug.delivered(state.settings):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return Place(principal.sub)


Everything = Annotated[Place, Depends(_everything)]


async def _conversation(conversation_id: str, everything: Everything, state: State) -> Place:
    async with state.db.sessionmaker() as db:
        found = await db.scalar(
            select(Conversation.id).where(
                Conversation.id == conversation_id, Conversation.owner == everything.owner
            )
        )
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return Place(everything.owner, found)


OwnConversation = Annotated[Place, Depends(_conversation)]


async def _state(state: AppState, place: Place) -> OwnDebug:
    found = await trace_debug.look(state, place)
    ends = found.expires_at
    return OwnDebug(
        available=found.available,
        active=ends is not None,
        expires_at=datetime.fromtimestamp(ends, UTC) if ends is not None else None,
        number=found.number,
        ended=found.ended,
    )


async def _on(state: AppState, principal: CurrentPrincipal, place: Place) -> OwnDebug:
    acting = await require_effect(state, principal, "set_own_debug_on", Effect.WRITE)
    await trace_debug.switch_on(state, place, acting)
    return await _state(state, place)


async def _off(state: AppState, principal: CurrentPrincipal, place: Place) -> OwnDebug:
    # Also while the platform is halted: a person can always end it.
    acting = await acting_as(state, principal, "set_own_debug_off", Effect.WRITE)
    await trace_debug.switch_off(state, place, acting)
    return await _state(state, place)


@router.get("/api/v1/me/debug", response_model=OwnDebug)
async def get_all(place: Everything, state: State) -> OwnDebug:
    return await _state(state, place)


@router.put("/api/v1/me/debug", response_model=OwnDebug)
async def put_all(place: Everything, principal: CurrentPrincipal, state: State) -> OwnDebug:
    return await _on(state, principal, place)


@router.delete("/api/v1/me/debug", response_model=OwnDebug)
async def delete_all(place: Everything, principal: CurrentPrincipal, state: State) -> OwnDebug:
    return await _off(state, principal, place)


@router.get("/api/v1/conversations/{conversation_id}/debug", response_model=OwnDebug)
async def get_one(place: OwnConversation, state: State) -> OwnDebug:
    return await _state(state, place)


@router.put("/api/v1/conversations/{conversation_id}/debug", response_model=OwnDebug)
async def put_one(place: OwnConversation, principal: CurrentPrincipal, state: State) -> OwnDebug:
    return await _on(state, principal, place)


@router.delete("/api/v1/conversations/{conversation_id}/debug", response_model=OwnDebug)
async def delete_one(place: OwnConversation, principal: CurrentPrincipal, state: State) -> OwnDebug:
    return await _off(state, principal, place)
