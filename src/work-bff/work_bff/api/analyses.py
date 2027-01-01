"""Analyses of the signed-in person: upload a file, change the view, read rows, export.

Each analysis has its own conversation. Questions go through the normal conversation routes;
work-engine adds the analysis to the instructions (see `analysis_context`).
"""

from __future__ import annotations

import csv
import io
import re
from datetime import UTC, datetime
from functools import partial
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from papaia_kit.authz import Effect
from sqlalchemy import delete, select
from sqlalchemy.orm import undefer

from work_bff import trace_debug
from work_bff.analysis.context import ModelContext, build_context
from work_bff.analysis.dataset import Cell, Limits, read_file
from work_bff.analysis.views import (
    ViewResult,
    ViewSpec,
    compute,
    default_view,
    filtered_rows,
    is_percent,
    normalize,
    rows_page,
)
from work_bff.api.schemas import (
    AnalysisDetail,
    AnalysisList,
    AnalysisListItem,
    AnalysisPatch,
    AnalysisSummary,
    ColumnInfo,
    DeletedCount,
    ModelContextOut,
    RowsPage,
)
from work_bff.audit import operation_event
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.sessions import Principal
from work_bff.db import Analysis, Conversation, as_utc, new_id, utcnow
from work_bff.erasure import journaled
from work_bff.erasure.applied import store_applied
from work_bff.erasure.person import category_ref, object_ref
from work_bff.frame.preferences import Preferences
from work_bff.guard import require_effect
from work_bff.mcp import builtin
from work_bff.retention import delete_after
from work_bff.state import AppState, get_state

router = APIRouter(prefix="/api/v1/analyses", tags=["analyses"])
State = Annotated[AppState, Depends(get_state)]


def _summary(analysis: Analysis) -> AnalysisSummary:
    return AnalysisSummary(
        id=analysis.id,
        title=analysis.title,
        conversation_id=analysis.conversation_id,
        source_kind=analysis.source_kind,
        source_name=analysis.source_name,
        source_size=analysis.source_size,
        row_count=analysis.row_count,
        column_count=len(analysis.columns),
        created_at=as_utc(analysis.created_at),
        updated_at=as_utc(analysis.updated_at),
    )


def _view(analysis: Analysis) -> ViewSpec:
    return normalize(ViewSpec.model_validate(analysis.view or {}), analysis.columns)


async def _detail(analysis: Analysis) -> AnalysisDetail:
    view = _view(analysis)
    result: ViewResult = await anyio.to_thread.run_sync(
        compute, analysis.columns, analysis.rows, view
    )
    return AnalysisDetail(
        **_summary(analysis).model_dump(),
        source_info=analysis.source_info,
        columns=[ColumnInfo.model_validate(c) for c in analysis.columns],
        view=view,
        result=result,
    )


async def _owned(
    state: AppState, principal: Principal, analysis_id: str, *, with_rows: bool = True
) -> Analysis:
    query = select(Analysis).where(Analysis.id == analysis_id, Analysis.owner == principal.sub)
    if with_rows:
        query = query.options(undefer(Analysis.rows))
    async with state.db.sessionmaker() as db:
        analysis = await db.scalar(query)
    if analysis is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return analysis


def _clean_name(filename: str) -> str:
    name = PureWindowsPath(PurePosixPath(filename).name).name
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return name[:200] or "upload"


def _title(name: str) -> str:
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return re.sub(r"[_]+", " ", stem).strip()[:200] or name[:200]


@router.get("", response_model=AnalysisList)
async def list_analyses(principal: CurrentPrincipal, state: State) -> AnalysisList:
    days = state.settings.retention_days
    async with state.db.sessionmaker() as db:
        rows = await db.execute(
            # With the last change of its conversation: the retention period counts both.
            select(Analysis, Conversation.updated_at)
            .join(Conversation, Conversation.id == Analysis.conversation_id)
            .where(Analysis.owner == principal.sub)
            .order_by(Analysis.updated_at.desc())
        )
        return AnalysisList(
            items=[
                AnalysisListItem(
                    **_summary(analysis).model_dump(),
                    delete_after=delete_after(days, analysis.updated_at, answered),
                )
                for analysis, answered in rows
            ]
        )


@router.post("", response_model=AnalysisDetail, status_code=status.HTTP_201_CREATED)
async def upload(
    request: Request,
    principal: CurrentPrincipal,
    state: State,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
    locale: Annotated[str, Query(max_length=10)] = "de",
) -> AnalysisDetail:
    """The file is the request body as it is (no multipart), so its size can be capped early."""
    limit = state.settings.analysis_max_bytes
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="file_too_large")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="file_too_large")
    if not data:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="file_empty")

    limits = Limits(
        max_rows=state.settings.analysis_max_rows,
        max_columns=state.settings.analysis_max_columns,
    )
    # A DatasetError becomes the envelope in work_bff.error_handlers.
    dataset = await anyio.to_thread.run_sync(partial(read_file, bytes(data), limits, locale))

    name = _clean_name(filename)
    title = _title(name)
    conversation = Conversation(id=new_id(), owner=principal.sub, title=title)
    analysis = Analysis(
        owner=principal.sub,
        title=title,
        conversation_id=conversation.id,
        source_kind="upload",
        source_name=name,
        source_size=len(data),
        source_info=dataset.info,
        columns=dataset.columns,
        row_count=len(dataset.rows),
        rows=dataset.rows,
        view=default_view(dataset.columns).model_dump(),
    )
    async with state.db.sessionmaker() as db, db.begin():
        db.add(conversation)
        await db.flush()
        db.add(analysis)
        await builtin.start_file_search(db, conversation.id, principal.sub)
    return await _detail(analysis)


@router.get("/{analysis_id}", response_model=AnalysisDetail)
async def get_analysis(
    analysis_id: str, principal: CurrentPrincipal, state: State
) -> AnalysisDetail:
    return await _detail(await _owned(state, principal, analysis_id))


@router.patch("/{analysis_id}", response_model=AnalysisDetail)
async def patch_analysis(
    analysis_id: str, body: AnalysisPatch, principal: CurrentPrincipal, state: State
) -> AnalysisDetail:
    analysis = await _owned(state, principal, analysis_id)
    async with state.db.sessionmaker() as db, db.begin():
        # A deletion locks the conversation first, also one by age: the change waits for it and
        # finds nothing, or the deletion sees the change and keeps the analysis.
        conversation = await db.get(Conversation, analysis.conversation_id, with_for_update=True)
        stored = await db.get(Analysis, analysis.id)
        if stored is None or conversation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
        if body.title is not None:
            stored.title = body.title.strip()
            analysis.title = stored.title
            conversation.title = stored.title
        if body.view is not None:
            stored.view = normalize(body.view, analysis.columns).model_dump()
            analysis.view = stored.view
        stored.updated_at = utcnow()
        analysis.updated_at = stored.updated_at
    return await _detail(analysis)


@router.delete("/{analysis_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_analysis(analysis_id: str, principal: CurrentPrincipal, state: State) -> Response:
    analysis = await _owned(state, principal, analysis_id, with_rows=False)
    acting = await require_effect(state, principal, "delete_analysis", Effect.DELETE)
    journal_seq = await journaled(
        state.erasure,
        object_ref("analysis", analysis.id),
        principal.sub,
        correlation_id=acting.request.correlation_id,
    )
    async with state.db.sessionmaker() as db, db.begin():
        # The analysis goes with its conversation (ON DELETE CASCADE).
        await db.execute(delete(Conversation).where(Conversation.id == analysis.conversation_id))
        await store_applied(db, journal_seq)
        await state.audit.record(
            db,
            operation_event(
                acting.principal,
                acting.request,
                object_ref={"type": "analysis", "id": analysis_id},
            ),
        )
    await trace_debug.drop_deleted(state)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("", response_model=DeletedCount)
async def delete_all_analyses(principal: CurrentPrincipal, state: State) -> DeletedCount:
    acting = await require_effect(state, principal, "delete_all_analyses", Effect.DELETE)
    journal_seq = None
    async with state.db.sessionmaker() as db:
        found = await db.scalar(select(Analysis.id).where(Analysis.owner == principal.sub).limit(1))
    if found is not None:
        journal_seq = await journaled(
            state.erasure,
            category_ref("analyses", datetime.now(UTC)),
            principal.sub,
            correlation_id=acting.request.correlation_id,
        )
    async with state.db.sessionmaker() as db, db.begin():
        ids = list(
            await db.scalars(
                select(Analysis.conversation_id).where(Analysis.owner == principal.sub)
            )
        )
        if ids:
            await db.execute(delete(Conversation).where(Conversation.id.in_(ids)))
        await store_applied(db, journal_seq)
        await state.audit.record(
            db, operation_event(acting.principal, acting.request, detail={"count": len(ids)})
        )
    await trace_debug.drop_deleted(state)
    return DeletedCount(deleted=len(ids))


@router.get("/{analysis_id}/rows", response_model=RowsPage)
async def get_rows(
    analysis_id: str,
    principal: CurrentPrincipal,
    state: State,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    sort: Annotated[str | None, Query(max_length=255)] = None,
    desc: bool = False,
) -> RowsPage:
    analysis = await _owned(state, principal, analysis_id)
    total, page = await anyio.to_thread.run_sync(
        partial(
            rows_page,
            analysis.columns,
            analysis.rows,
            _view(analysis),
            offset=offset,
            limit=limit,
            sort=sort,
            descending=desc,
        )
    )
    return RowsPage(total=total, offset=offset, rows=page)


def _context(analysis: Analysis, locale: str, budget: int) -> ModelContext:
    view = _view(analysis)
    return build_context(
        title=analysis.title,
        file_name=analysis.source_name,
        columns=analysis.columns,
        rows=analysis.rows,
        view=view,
        result=compute(analysis.columns, analysis.rows, view),
        locale=locale,
        budget=budget,
        source_info=analysis.source_info,
    )


@router.get("/{analysis_id}/model-context", response_model=ModelContextOut)
async def model_context(
    analysis_id: str,
    principal: CurrentPrincipal,
    state: State,
    locale: Annotated[str, Query(max_length=10)] = "de",
) -> ModelContextOut:
    """Exactly what goes to the model with the next question (shown under "Abfrage anzeigen")."""
    analysis = await _owned(state, principal, analysis_id)
    context = await anyio.to_thread.run_sync(
        _context, analysis, locale, state.settings.analysis_context_chars
    )
    return ModelContextOut(
        text=context.text,
        rows_sent=context.rows_sent,
        rows_total=context.rows_total,
        chars=len(context.text),
    )


async def analysis_context(
    state: AppState, owner: str, conversation_id: str, locale: str
) -> str | None:
    """The analysis text for a conversation that belongs to an analysis, else None."""
    async with state.db.sessionmaker() as db:
        analysis = await db.scalar(
            select(Analysis)
            .where(Analysis.conversation_id == conversation_id, Analysis.owner == owner)
            .options(undefer(Analysis.rows))
        )
    if analysis is None:
        return None
    context = await anyio.to_thread.run_sync(
        _context, analysis, locale, state.settings.analysis_context_chars
    )
    return context.text


def _csv_number(value: float | int, decimal_comma: bool) -> str:
    text = str(value) if isinstance(value, int) else f"{value:.6f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") if decimal_comma else text


@router.get("/{analysis_id}/export.csv")
async def export_csv(
    analysis_id: str,
    request: Request,
    principal: CurrentPrincipal,
    state: State,
    preferences: Preferences,
    scope: Literal["view", "rows"] = "view",
    locale: Annotated[str | None, Query(max_length=10)] = None,
) -> Response:
    """The open view or its filtered rows as CSV; German uses ";" and decimal comma for Excel.

    Without `locale` (the page header's links) in the person's language, as the frame shows it.
    """
    analysis = await _owned(state, principal, analysis_id)
    if locale is None:
        accept = request.headers.get("accept-language")
        locale = (await preferences.current(principal, accept_language=accept)).lang
    view = _view(analysis)
    german = not locale.startswith("en")

    def build() -> str:
        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=";" if german else ",", lineterminator="\r\n")

        def cell(value: Cell, percent: bool = False) -> str:
            if value is None:
                return ""
            if isinstance(value, int | float):
                # Shares as Excel reads them back as percentages: "51,2%".
                return (
                    _csv_number(value * 100, german) + "%"
                    if percent
                    else _csv_number(value, german)
                )
            return value

        if scope == "rows":
            rows = filtered_rows(analysis.columns, analysis.rows, view)
            shares = [is_percent(c) for c in analysis.columns]
            writer.writerow([c["name"] for c in analysis.columns])
            writer.writerows(
                [[cell(v, p) for v, p in zip(row, shares, strict=False)] for row in rows]
            )
        else:
            result = compute(analysis.columns, analysis.rows, view)
            measure = next((c for c in analysis.columns if c["name"] == view.measure), None)
            share = is_percent(measure)
            label = view.x or ("Alle Zeilen" if german else "All rows")
            total_label = "Gesamt" if german else "Total"
            if result.series:
                writer.writerow([label, *result.series, total_label])
            else:
                writer.writerow([label, view.measure or ("Anzahl" if german else "Count")])
            for i, category in enumerate(result.categories):
                values = [cell(v, share) for v in result.values[i]] if result.series else []
                writer.writerow([category, *values, cell(result.totals[i], share)])
        return "﻿" + buffer.getvalue()

    body = await anyio.to_thread.run_sync(build)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    safe = re.sub(r"[^\w.-]+", "-", analysis.title, flags=re.ASCII).strip("-") or "analyse"
    suffix = "zeilen" if scope == "rows" else "ansicht"
    if not german:
        suffix = "rows" if scope == "rows" else "view"
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{safe}-{suffix}-{stamp}.csv"',
            "Cache-Control": "no-store",
        },
    )
