"""The offered models, the health probe and the metrics the core's `doctor` reads."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response

from work_bff.api.schemas import ModelList
from work_bff.auth.deps import CurrentPrincipal
from work_bff.engine.classes import route_classes
from work_bff.engine.llm import LLMError
from work_bff.errors import Path, Source, WorkError
from work_bff.state import AppState, get_state

router = APIRouter(tags=["meta"])
State = Annotated[AppState, Depends(get_state)]

# The Prometheus text format (0.0.4) the core's `doctor` reads.
METRICS_MEDIA_TYPE: Final = "text/plain; version=0.0.4; charset=utf-8"
# The gauge of the kit contract (`contract/exposes.md`, section Health): the age of the
# revocation list the module last applied. work-bff applies none yet: the kit has no loader of
# the signed list, and the check chain of papaia Me's module API skips that step
# (`me/access.py`). So the gauge is declared without a value, which `doctor` reports as a
# module that does not report it, instead of an age nobody measured.
METRICS: Final = (
    "# HELP revocations_age_seconds Age of the revocation list this module last applied,"
    " in seconds.\n"
    "# TYPE revocations_age_seconds gauge\n"
)


@router.get("/healthz", include_in_schema=False)
async def healthz(state: State) -> JSONResponse:
    """ok, or with the erasure journal the start gate's view: degraded while it is checked
    against the local copy only, down (503) while work-db is behind the journal."""
    health = state.erasure.gate.health() if state.erasure is not None else "ok"
    return JSONResponse({"status": health}, status_code=503 if health == "down" else 200)


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """The module's metrics for `doctor` on the stack network, without sign-in and outside the
    start gate, like `/healthz`. work-web does not forward the path, so it is never public."""
    return Response(METRICS, media_type=METRICS_MEDIA_TYPE, headers={"Cache-Control": "no-store"})


@router.get("/api/v1/models", response_model=ModelList)
async def models(_: CurrentPrincipal, state: State) -> ModelList:
    try:
        offered = await state.llm.models()
        default = await state.llm.default_model()
        names = await state.llm.shown()
        no_tools = await state.llm.no_tools()
        vision = await state.llm.seeing()
    except LLMError as exc:
        raise WorkError.of(Source.LLM, exc.code, Path.MODEL_LIST, detail=exc.detail) from exc
    routes = route_classes(state.catalog.get() if state.catalog is not None else None)
    return ModelList(
        models=offered,
        default=default,
        names=names,
        no_tools=no_tools,
        route_classes={m: routes[m] for m in offered if m in routes},
        text_class=state.settings.text_class,
        mail_class=state.settings.mail_data_class,
        file_class=state.settings.file_class,
        vision=vision,
    )
