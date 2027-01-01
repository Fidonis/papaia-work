"""What the installation records for the telemetry add-on, for administrators with WORK_ADMIN_ROLE
(*Verwaltung > Telemetrie*). Without WORK_TRACES_URL there is nothing to set: 404."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from papaia_kit.authz import Effect
from pydantic import BaseModel, ConfigDict

from work_bff import trace_mode
from work_bff.api.mcp_admin import Admin
from work_bff.guard import require_effect
from work_bff.state import AppState, get_state
from work_bff.tracing import Mode

router = APIRouter(prefix="/api/v1/admin/telemetry", tags=["telemetry"])


class Telemetry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Mode


def _with_receiver(
    _: Admin,  # first: without the role nobody learns whether there is a receiver
    state: Annotated[AppState, Depends(get_state)],
) -> AppState:
    if not state.settings.traces_url:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return state


State = Annotated[AppState, Depends(_with_receiver)]


@router.get("", response_model=Telemetry)
async def get_telemetry(state: State) -> Telemetry:
    return Telemetry(mode=state.tracer.mode)


@router.put("", response_model=Telemetry)
async def put_telemetry(body: Telemetry, principal: Admin, state: State) -> Telemetry:
    """The audit row names the new mode in its operation: the contract has no place for values."""
    if body.mode != state.tracer.mode:
        operation = f"set_trace_mode_{body.mode}"
        acting = await require_effect(state, principal, operation, Effect.WRITE)
        await trace_mode.change(state, acting, body.mode)
    return Telemetry(mode=state.tracer.mode)
