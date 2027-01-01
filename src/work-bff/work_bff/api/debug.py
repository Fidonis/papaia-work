"""The notices of debug for the open pages (`GET /api/v1/debug`), and debug of one's own
conversations (`work_bff.trace_debug`): for one of them, or for all. Only the signed-in person's,
whatever role they have. Without WORK_TRACES_URL, and until the workplace shows the notices
(`NOTICE_SHOWN` in `trace_debug` and `trace_central`), there is none: 404."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from papaia_kit.authz import Effect
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import select

from work_bff import trace_central, trace_debug, trace_deletions, tracing
from work_bff.auth.deps import CurrentPrincipal, WatchingPrincipal
from work_bff.db import Conversation
from work_bff.guard import acting_as, require_effect
from work_bff.state import AppState, get_state
from work_bff.trace_content import Readable
from work_bff.trace_debug import Place

router = APIRouter(tags=["telemetry"])
State = Annotated[AppState, Depends(get_state)]


class Notice(BaseModel):
    """Debug that is on. A page that shows it names `id` with each message (`NOTICE_HEADER`)."""

    id: str
    expires_at: AwareDatetime
    # The same end for a browser whose clock is wrong.
    seconds_left: int


class CentralNotice(Notice):
    # Up to this class texts can be read; which those are in this installation says `readable`.
    max_class: Literal["internal", "personal"]
    readable: Readable
    # A person can take a conversation out of it.
    can_exclude: bool


class Notices(BaseModel):
    """What every page of the workplace tells the signed-in person."""

    # Debug of all conversations of the workplace, and of all of their own.
    central: CentralNotice | None
    own: Notice | None
    # What debug of one's own shows, also before it is switched on.
    own_readable: Readable
    # People may take a conversation out, also after debug of all has ended.
    can_exclude: bool
    # A request for debug of all conversations waits for this person to release it.
    waiting: bool


class OwnDebug(BaseModel):
    # False while the installation records nothing: then it cannot be switched on.
    available: bool
    active: bool
    # The conversation was taken out of debug of all.
    excluded: bool
    # And was recorded since under debug of one's own, which taking it out again deletes.
    recorded_since: bool
    # What a page that shows this names with each message (`NOTICE_HEADER`).
    notice: str | None
    expires_at: AwareDatetime | None
    seconds_left: int | None
    # Of one conversation: what the person passes on. Still there after the end.
    number: str | None
    # Why it is not active any more; None while it is, and if it never was.
    ended: trace_debug.Ended | None


def _everything(principal: CurrentPrincipal, state: State) -> Place:
    if not trace_debug.delivered(state.settings):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return Place(principal.sub)


Everything = Annotated[Place, Depends(_everything)]


async def _of(state: AppState, conversation_id: str, everything: Place) -> Place:
    async with state.db.sessionmaker() as db:
        found = await db.scalar(
            select(Conversation.id).where(
                Conversation.id == conversation_id, Conversation.owner == everything.owner
            )
        )
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return Place(everything.owner, found)


async def _conversation(conversation_id: str, everything: Everything, state: State) -> Place:
    return await _of(state, conversation_id, everything)


OwnConversation = Annotated[Place, Depends(_conversation)]


async def _watched(conversation_id: str, principal: WatchingPrincipal, state: State) -> Place:
    """Read again and again while the notice is on the page, as the notices for everybody."""
    return await _of(state, conversation_id, _everything(principal, state))


WatchedConversation = Annotated[Place, Depends(_watched)]


def _left(expires_at: int) -> int:
    return max(0, expires_at - tracing.clock())


@router.get("/api/v1/debug", response_model=Notices)
async def get_notices(principal: WatchingPrincipal, state: State) -> Notices:
    """Asked by every open page again and again: it does not keep the session alive."""
    if not trace_debug.there(state.settings):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    central = trace_central.standing(state.tracer)
    own = None
    if trace_debug.delivered(state.settings):
        own = await trace_debug.look(state, Place(principal.sub))
    return Notices(
        central=CentralNotice(
            id=central.id,
            expires_at=datetime.fromtimestamp(central.expires_at, UTC),
            seconds_left=_left(central.expires_at),
            max_class=central.max_class,
            readable=trace_debug.readable(state.settings, central.max_class),
            can_exclude=trace_deletions.can_exclude(state),
        )
        if central is not None
        else None,
        own=Notice(
            id=own.notice,
            expires_at=datetime.fromtimestamp(own.expires_at, UTC),
            seconds_left=_left(own.expires_at),
        )
        if own is not None and own.notice is not None and own.expires_at is not None
        else None,
        own_readable=trace_debug.readable(state.settings),
        can_exclude=trace_deletions.can_exclude(state),
        waiting=await trace_central.waits_for(state, principal),
    )


async def _state(state: AppState, place: Place) -> OwnDebug:
    found = await trace_debug.look(state, place)
    ends = found.expires_at
    return OwnDebug(
        available=found.available,
        active=ends is not None,
        excluded=found.excluded,
        recorded_since=found.recorded_since,
        notice=found.notice,
        expires_at=datetime.fromtimestamp(ends, UTC) if ends is not None else None,
        seconds_left=_left(ends) if ends is not None else None,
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
async def get_one(place: WatchedConversation, state: State) -> OwnDebug:
    return await _state(state, place)


@router.put("/api/v1/conversations/{conversation_id}/debug", response_model=OwnDebug)
async def put_one(place: OwnConversation, principal: CurrentPrincipal, state: State) -> OwnDebug:
    return await _on(state, principal, place)


@router.delete("/api/v1/conversations/{conversation_id}/debug", response_model=OwnDebug)
async def delete_one(place: OwnConversation, principal: CurrentPrincipal, state: State) -> OwnDebug:
    return await _off(state, principal, place)


@router.post("/api/v1/conversations/{conversation_id}/debug/exclusion", response_model=OwnDebug)
async def exclude(place: OwnConversation, principal: CurrentPrincipal, state: State) -> OwnDebug:
    """Takes the conversation out of debug of all, for good. What was recorded of it is deleted in
    the background, also of one that was taken out before. Also while the platform is halted."""
    if not trace_deletions.can_exclude(state):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="exclusion_off")
    acting = await acting_as(state, principal, "exclude_from_debug", Effect.WRITE)
    await trace_deletions.exclude(state, acting, str(place.conversation_id))
    return await _state(state, place)
