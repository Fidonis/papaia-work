"""The offered models and the health probe."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from work_bff.api.schemas import ModelList
from work_bff.auth.deps import CurrentPrincipal
from work_bff.engine.classes import route_classes
from work_bff.engine.llm import LLMError
from work_bff.errors import Path, Source, WorkError
from work_bff.state import AppState, get_state

router = APIRouter(tags=["meta"])
State = Annotated[AppState, Depends(get_state)]


@router.get("/healthz", include_in_schema=False)
async def healthz(state: State) -> JSONResponse:
    """ok, or with the erasure journal the start gate's view: degraded while it is checked
    against the local copy only, down (503) while work-db is behind the journal."""
    health = state.erasure.gate.health() if state.erasure is not None else "ok"
    return JSONResponse({"status": health}, status_code=503 if health == "down" else 200)


@router.get("/api/v1/models", response_model=ModelList)
async def models(_: CurrentPrincipal, state: State) -> ModelList:
    try:
        offered = await state.llm.models()
        default = await state.llm.default_model()
        no_tools = await state.llm.no_tools()
    except LLMError as exc:
        raise WorkError.of(Source.LLM, exc.code, Path.MODEL_LIST, detail=exc.detail) from exc
    routes = route_classes(state.catalog.get() if state.catalog is not None else None)
    return ModelList(
        models=offered,
        default=default,
        no_tools=no_tools,
        route_classes={m: routes[m] for m in offered if m in routes},
        input_class=state.settings.input_data_class,
        mail_class=state.settings.mail_data_class,
    )
