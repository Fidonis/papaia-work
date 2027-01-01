"""The platform halt (papaia-kit `papaia_kit.halt`) and the audit row of each effect.

Every write, send and delete of work-bff asks `require_effect` first: it builds the kit's
principal and request, refuses the effect while the platform is halted (one `denied` audit
row, the envelope `PK-HALT-001`, HTTP 503) and returns what the effect's own audit row needs.
Switching debug off is the exception (`acting_as`): it only ends something and stays possible.
A confirmed writing tool of an MCP server asks it too, under the server's catalogue entry
(`work_bff.mcp.audit`). Every model call asks `require_model`, also each one inside a step's
tool loop. Without `PAPAIA_HALT_DIR` the guard is off (stand-alone operation); with
`PAPAIA_MODE=suite` the folder is required at start-up. `require_route_class` refuses a model
call whose data class is above the class of the model's route.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends
from fastapi import Request as HttpRequest
from papaia_kit.authz import Effect, Principal, Request
from papaia_kit.correlation import new_correlation_id
from papaia_kit.halt import Action, HaltGuard, PlatformHalted

from work_bff.audit import CATALOG_ID, WRITER, kit_principal, kit_request, operation_event
from work_bff.auth.deps import current_principal
from work_bff.auth.sessions import Principal as SessionPrincipal
from work_bff.correlation import current_correlation_id
from work_bff.engine.classes import route_exceeded
from work_bff.errors import Source, WorkError
from work_bff.state import AppState, get_state


def _returned_with_the_refusal(_row: dict[str, Any]) -> None:
    """The guard's audit hook. It is synchronous, while work-db is written asynchronously:
    the guard also hands the row back in `PlatformHalted.audit_row`, and `require_effect`
    writes it from there before the refusal leaves work-bff."""


def make_guard() -> HaltGuard:
    return HaltGuard.from_env(audit=_returned_with_the_refusal, writer=WRITER)


@dataclass(frozen=True, slots=True)
class Acting:
    """The kit's view of one effect: who does it and what it is."""

    principal: Principal
    request: Request


def _correlation_id() -> str:
    return current_correlation_id() or new_correlation_id()


async def acting_as(
    state: AppState,
    principal: SessionPrincipal,
    operation: str,
    effect: Effect,
    *,
    catalog_id: str = CATALOG_ID,
) -> Acting:
    """The acting identity of an effect the platform halt does not stop: one that ends something.
    Every other effect asks `require_effect`."""
    correlation_id = _correlation_id()
    tokens = await state.sessions.tokens(principal.session_id_hash)
    return Acting(
        principal=kit_principal(
            principal,
            tokens,
            client_id=state.settings.oidc_client_id or WRITER,
            correlation_id=correlation_id,
        ),
        request=kit_request(
            operation, effect, correlation_id=correlation_id, catalog_id=catalog_id
        ),
    )


async def require_effect(
    state: AppState,
    principal: SessionPrincipal,
    operation: str,
    effect: Effect,
    *,
    catalog_id: str = CATALOG_ID,
) -> Acting:
    """Refuse `effect` while the platform is halted; otherwise return the acting identity.

    `catalog_id` names the catalogue entry the operation belongs to: `work` for the workplace's
    own effects, a server's entry for a tool it runs.
    """
    acting = await acting_as(state, principal, operation, effect, catalog_id=catalog_id)
    try:
        state.halt.require(
            Action(str(effect)),
            correlation_id=acting.principal.correlation_id,
            principal=acting.principal,
            request=acting.request,
        )
    except PlatformHalted as halted:
        if halted.audit_row is not None:
            await state.audit.record_alone(halted.audit_row, state.db.sessionmaker)
        raise
    return acting


def require_model(state: AppState) -> None:
    """Refuse a model call while the platform is halted (no audit row of its own)."""
    state.halt.require(Action.MODEL, correlation_id=_correlation_id())


def require_route_class(state: AppState, model: str, data_class: str) -> None:
    """Refuse a model call above the class of the model's route where the platform catalogue
    names it (`engine/classes.py`), before anything is stored or sent: the workplace's own
    check, which the gateway repeats with `class_exceeded`."""
    catalog = state.catalog.get() if state.catalog is not None else None
    route = route_exceeded(catalog, model, data_class)
    if route is not None:
        raise WorkError.of(
            Source.LLM, "class_exceeded", detail=f"{model}: {data_class} above {route}"
        )


def audited(
    operation: str,
    effect: Effect,
    *,
    object_type: str | None = None,
    param: str | None = None,
) -> Any:
    """Route dependency for an effect that a service carries out on its own.

    Before the route runs: the halt check of `require_effect`. After the route returned
    without an error: one `allowed` row in a transaction of its own, naming the object by
    the path parameter `param`. A route that fails leaves no row.
    """

    async def dependency(
        request: HttpRequest,
        principal: Annotated[SessionPrincipal, Depends(current_principal)],
        state: Annotated[AppState, Depends(get_state)],
    ) -> AsyncIterator[Acting]:
        acting = await require_effect(state, principal, operation, effect)
        yield acting
        object_ref = None
        if object_type is not None and param is not None:
            object_ref = {"type": object_type, "id": str(request.path_params[param])}
        await state.audit.record_alone(
            operation_event(acting.principal, acting.request, object_ref=object_ref),
            state.db.sessionmaker,
        )

    return Depends(dependency)
