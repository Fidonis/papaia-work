"""The start page widgets of the platform catalogue (`work_bff.widgets`): which ones the person
has, and the data of one. Every answer is for the person alone and not to be kept by anything
between work-bff and the page."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status

from work_bff.api.schemas import CatalogWidgetData, CatalogWidgetList, CatalogWidgetOut
from work_bff.auth.deps import CurrentPrincipal
from work_bff.state import AppState, get_state
from work_bff.widgets import WidgetGone

router = APIRouter(prefix="/api/v1/me/widgets", tags=["widgets"])
State = Annotated[AppState, Depends(get_state)]


@router.get("", response_model=CatalogWidgetList)
async def list_widgets(
    principal: CurrentPrincipal, state: State, response: Response
) -> CatalogWidgetList:
    """The catalogue widgets the person has now; no module is asked."""
    response.headers["Cache-Control"] = "no-store"
    offered = await state.widgets.offered(principal) if state.widgets is not None else []
    return CatalogWidgetList(
        items=[
            CatalogWidgetOut.model_validate(
                {
                    "entry": o.widget.entry_id,
                    "widget_id": o.widget.widget_id,
                    "title": o.widget.title,
                    "content_type": o.widget.content_type,
                    "refresh": o.widget.refresh,
                    "link": asdict(o.title_link) if o.title_link else None,
                }
            )
            for o in offered
        ]
    )


@router.get("/{entry}/{widget_id}", response_model=CatalogWidgetData)
async def widget_data(
    entry: str, widget_id: str, principal: CurrentPrincipal, state: State, response: Response
) -> CatalogWidgetData:
    """One widget's data, read as the person. 404: the person has no such widget. A module that
    does not answer is `state: error`, not an error of the workplace."""
    response.headers["Cache-Control"] = "no-store"
    if state.widgets is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    try:
        found = await state.widgets.read(principal, entry, widget_id)
    except WidgetGone:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found") from None
    return CatalogWidgetData.model_validate(asdict(found))
