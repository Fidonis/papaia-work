"""What the installation records for the telemetry add-on, for administrators with WORK_ADMIN_ROLE
(*Verwaltung > Telemetrie*). Without WORK_TRACES_URL there is nothing to set: 404.

`…/debug` is debug of all conversations (`work_bff.trace_central`): an administrator asks for it,
who holds WORK_CONFIRM_ROLE releases it, and both may end it. 404 while there is none."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from papaia_kit.authz import Effect
from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

from work_bff import trace_central, trace_debug, trace_deletions, trace_mode
from work_bff.api.mcp_admin import Admin
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.sessions import Principal
from work_bff.db import as_utc
from work_bff.guard import require_effect
from work_bff.state import AppState, get_state
from work_bff.trace_content import Readable
from work_bff.tracing import Mode, Problem

router = APIRouter(prefix="/api/v1/admin/telemetry", tags=["telemetry"])


class TelemetryMode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Mode


class Telemetry(TelemetryMode):
    # Off since then, because a backup of work-db was restored.
    restored_at: AwareDatetime | None = None
    # Off and not to be switched on yet: what follows that restore has failed and is tried again.
    held: bool | None = None
    # The file that cannot be used, while nothing is sent for that reason.
    resting: Problem | None = None
    # Ratings of answers are not passed on, because the file with their secret cannot be used.
    ratings_resting: bool | None = None
    # Traces of deleted conversations that the receiver has not deleted yet, and that it is not
    # asked, because the secret for it is not set or cannot be used.
    deletions_open: int | None = None
    deletions_resting: bool | None = None
    # People may take a conversation out of debug of all; None where there is none.
    exclusion: bool | None = None
    # There is debug of all conversations (`…/debug`), or there would be if the second person had a
    # role of their own (WORK_CONFIRM_ROLE).
    central_debug: Literal["on", "no_role"] | None = None


def _with_receiver(
    _: Admin,  # first: without the role nobody learns whether there is a receiver
    state: Annotated[AppState, Depends(get_state)],
) -> AppState:
    if not state.settings.traces_url:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return state


State = Annotated[AppState, Depends(_with_receiver)]


async def _telemetry(state: AppState) -> Telemetry:
    await trace_mode.adopt(state.db.sessionmaker, state.tracer, state.settings)
    central: Literal["on", "no_role"] | None = None
    if trace_central.delivered(state.settings):
        central = "on" if trace_central.has_role(state.settings) else "no_role"
    return Telemetry(
        mode=state.tracer.mode,
        restored_at=await trace_mode.restored_at(state.db.sessionmaker),
        held=state.tracer.held or None,
        resting=state.tracer.resting(),
        ratings_resting=(state.ratings is not None and state.ratings.resting()) or None,
        deletions_open=await trace_deletions.count_open(state.db.sessionmaker) or None,
        deletions_resting=(state.deletions is None or state.deletions.resting()) or None,
        exclusion=state.tracer.exclusion if central == "on" else None,
        central_debug=central,
    )


@router.get("", response_model=Telemetry, response_model_exclude_none=True)
async def get_telemetry(state: State) -> Telemetry:
    return await _telemetry(state)


@router.put("", response_model=Telemetry, response_model_exclude_none=True)
async def put_telemetry(body: TelemetryMode, principal: Admin, state: State) -> Telemetry:
    """The audit row names the new mode in its operation: the contract has no place for values."""
    if body.mode != state.tracer.mode:
        operation = f"set_trace_mode_{body.mode}"
        acting = await require_effect(state, principal, operation, Effect.WRITE)
        await trace_mode.change(state, acting, body.mode)
    return await _telemetry(state)


class Exclusion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed: bool


@router.put("/exclusion", response_model=Telemetry, response_model_exclude_none=True)
async def put_exclusion(body: Exclusion, principal: Admin, state: State) -> Telemetry:
    """Whether people may take a conversation out of debug of all."""
    if body.allowed != state.tracer.exclusion:
        operation = f"set_debug_exclusion_{'on' if body.allowed else 'off'}"
        acting = await require_effect(state, principal, operation, Effect.WRITE)
        await trace_mode.allow_exclusion(state, acting, body.allowed)
    return await _telemetry(state)


# --- debug of all conversations ----------------------------------------------------------------


class DebugRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class DebugRequestOut(BaseModel):
    id: str
    state: Literal["open", "active", "declined", "ended"]
    # None some time after the end, and once the data of the person was erased.
    reason: str | None
    # None once the data of that person was erased.
    requested_by: str | None
    requested_at: AwareDatetime
    approved_by: str | None
    approved_at: AwareDatetime | None
    self_approved: bool
    expires_at: AwareDatetime | None
    ended_at: AwareDatetime | None
    ended: trace_central.Ended | None


class CentralDebug(BaseModel):
    # False while the installation records nothing: then it can be neither asked for nor released.
    available: bool
    # A second person has to release it.
    four_eyes: bool
    may_request: bool
    # The signed-in person may release the request that waits.
    may_approve: bool
    # What everybody's texts show under the classes of this installation.
    readable: Readable
    latest: DebugRequestOut | None


async def _with_debug(
    principal: CurrentPrincipal, state: Annotated[AppState, Depends(get_state)]
) -> AppState:
    roles = (state.settings.admin_role, state.settings.confirm_role)
    if not any(role in principal.roles for role in roles):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="missing_role")
    if not trace_central.rights(state, principal).any:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return state


DebugState = Annotated[AppState, Depends(_with_debug)]


async def _debug(state: AppState, principal: Principal) -> CentralDebug:
    row = await trace_central.latest(state)
    rights = trace_central.rights(state, principal)
    four_eyes = trace_central.four_eyes(state.catalog)
    shown = None
    if row is not None:
        now: Literal["open", "active", "declined", "ended"] = "open"
        if row.ended_at is not None:
            now = "declined" if row.ended == "declined" else "ended"
        elif row.expires_at is not None:
            now = "active"
        ends = row.expires_at
        shown = DebugRequestOut.model_validate(
            {
                "id": row.id,
                "state": now,
                "reason": row.reason,
                "requested_by": row.requested_by_name or row.requested_by,
                "requested_at": as_utc(row.requested_at),
                "approved_by": row.approved_by_name or row.approved_by,
                "approved_at": as_utc(row.approved_at) if row.approved_at else None,
                "self_approved": row.self_approved,
                "expires_at": datetime.fromtimestamp(ends, UTC) if ends is not None else None,
                "ended_at": as_utc(row.ended_at) if row.ended_at else None,
                "ended": row.ended,
            }
        )
    own = row is not None and row.requested_by == principal.sub
    return CentralDebug(
        available=state.tracer.records(state.tracer.period),
        four_eyes=four_eyes,
        may_request=rights.request,
        may_approve=(
            shown is not None
            and shown.state == "open"
            and (not four_eyes and rights.any if own else rights.approve)
        ),
        readable=trace_debug.readable(state.settings, state.settings.central_max_class),
        latest=shown,
    )


@router.get("/debug", response_model=CentralDebug)
async def get_debug(principal: CurrentPrincipal, state: DebugState) -> CentralDebug:
    return await _debug(state, principal)


@router.post("/debug", response_model=CentralDebug)
async def post_debug(body: DebugRequest, principal: Admin, state: DebugState) -> CentralDebug:
    """Released at once while one person is enough."""
    await trace_central.request(state, principal, body.reason)
    return await _debug(state, principal)


@router.post("/debug/{request_id}/approve", response_model=CentralDebug)
async def approve_debug(
    request_id: str, principal: CurrentPrincipal, state: DebugState
) -> CentralDebug:
    await trace_central.approve(state, principal, request_id)
    return await _debug(state, principal)


@router.delete("/debug", response_model=CentralDebug)
async def delete_debug(principal: CurrentPrincipal, state: DebugState) -> CentralDebug:
    """Ends it, or turns down the request that waits."""
    await trace_central.end(state, principal)
    return await _debug(state, principal)
