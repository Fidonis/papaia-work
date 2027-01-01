"""The route table of the kit's frame for the front end.

work-bff writes the frame of the page that loads; after that the front end changes the route
itself and updates the frame through `pkShell.update`. So that both say the same, the front end
asks here for every page the person may open, in the person's language: title, navigation row,
the path parameter of the conversation in the panel and the header actions, with the texts the
kit's frame uses beside them. Once it has mounted, the front end renders the rows of the module
panel itself, grouped by day in the same zone as work-bff's (`time_zone`).

`catalog` carries the user interface entries of the platform catalogue (each service's id,
state and `ui[]` as read by the kit's reader), so that the front end resolves the return
parameter `from` with the kit's `resolveFrom` as work-bff does.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from papaia_kit.catalog import Catalog
from papaia_kit.ui import messages
from papaia_kit.ui.shell import ASSET_ROOT

from work_bff import trace_central
from work_bff.api.schemas import FrameAction, FrameOut, FramePage, FramePanel, FrameState
from work_bff.auth.deps import CurrentPrincipal
from work_bff.frame.pages import PAGES, Action
from work_bff.frame.preferences import Preferences
from work_bff.frame.shell import plain
from work_bff.frame.texts import frame_texts
from work_bff.state import AppState, get_state

router = APIRouter(prefix="/api/v1/frame", tags=["frame"])
State = Annotated[AppState, Depends(get_state)]


def _action(action: Action, texts: dict[str, str]) -> FrameAction:
    return FrameAction(
        label=texts[action.label_key],
        href=action.href,
        post=action.post,
        destructive=action.destructive,
    )


def frame_catalog(catalog: Catalog | None) -> dict[str, Any] | None:
    """The catalogue's user interface entries in the shape the kit's `readCatalog` reads."""
    if catalog is None:
        return None
    services = [
        {
            "id": entry.id,
            **({"state": str(entry.state)} if entry.state is not None else {}),
            "ui": plain(entry.data["ui"]),
        }
        for entry in catalog.entries.values()
        if entry.data.get("ui")
    ]
    return {"services": services}


@router.get("", response_model=FrameOut)
async def frame(
    request: Request, principal: CurrentPrincipal, state: State, preferences: Preferences
) -> FrameOut:
    current = await preferences.current(
        principal,
        accept_language=request.headers.get("accept-language"),
        cookie_header=request.headers.get("cookie"),
    )
    texts = frame_texts(current.lang)
    admin = state.settings.admin_role in principal.roles
    mail = state.mail is not None
    traces = bool(state.settings.traces_url)
    confirm = trace_central.rights(state, principal).approve
    return FrameOut(
        lang=current.lang,
        sprite=f"{ASSET_ROOT}/icons/sprite.svg",
        more_label=messages.text("patterns", current.lang, "row_actions"),
        not_found=FrameState(
            title=messages.text("states", current.lang, "not_found.title"),
            text=messages.text("states", current.lang, "not_found.text"),
            todo=messages.text("states", current.lang, "not_found.todo"),
        ),
        untitled=texts["conversation.untitled"],
        time_zone=current.time_zone.key,
        panel=FramePanel(rename=texts["action.rename"], delete=texts["action.delete"]),
        catalog=frame_catalog(state.catalog.get() if state.catalog is not None else None),
        pages=[
            FramePage(
                path=page.path,
                title=texts[page.title_key],
                nav=page.nav,
                panel_param=page.panel_param,
                primary_action=_action(page.primary, texts) if page.primary else None,
                more_actions=[
                    _action(action, texts)
                    for action in page.actions(own_presets=state.settings.own_presets)
                ],
                dialog=page.dialog,
            )
            for page in PAGES
            if page.allowed(admin=admin, mail=mail, traces=traces, confirm=confirm)
        ],
    )
