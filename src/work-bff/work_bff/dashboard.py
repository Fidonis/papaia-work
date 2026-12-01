"""The start page of a person: which widgets it shows, where and how large.

The layout is a grid of `COLUMNS` columns and rows of one fixed height. Each widget has a place
(`x`, `y` in cells from the top left, `w`, `h` in cells) and a few settings of its kind; the
front end draws it and reads its data again as the person whenever the page opens. A widget
stores what to show (an analysis, a mail folder), never the data itself (concept §9.3).

Closed types only: an unknown kind or field is refused, places must stay on the grid and must
not overlap.
"""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import DashboardLayout, utcnow

logger = logging.getLogger(__name__)

COLUMNS = 12
MAX_ROWS = 400
MAX_HEIGHT = 16
MAX_WIDGETS = 24
NOTE_MAX = 4000

WidgetId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")]
RecordId = Annotated[str, Field(pattern=r"^[0-9a-fA-F-]{36}$")]
# Folder ids of the mail module are URL-safe base64 of the protocol's own id.
FolderId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,1024}$")]
Limit = Annotated[int, Field(ge=3, le=20)]


class _Widget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: WidgetId
    x: int = Field(ge=0, lt=COLUMNS)
    y: int = Field(ge=0, lt=MAX_ROWS)
    w: int = Field(ge=1, le=COLUMNS)
    h: int = Field(ge=1, le=MAX_HEIGHT)
    # Empty: the kind's own title in the person's language.
    title: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def _on_grid(self) -> _Widget:
        if self.x + self.w > COLUMNS or self.y + self.h > MAX_ROWS:
            raise ValueError("widget leaves the grid")
        return self

    def overlaps(self, other: _Widget) -> bool:
        return (
            self.x < other.x + other.w
            and other.x < self.x + self.w
            and self.y < other.y + other.h
            and other.y < self.y + self.h
        )


class ServicesWidget(_Widget):
    """Tiles for the areas of the workplace the person may use."""

    type: Literal["services"]


class RecentWidget(_Widget):
    """The newest conversations."""

    type: Literal["recent"]
    limit: Limit = 6


class AnalysesWidget(_Widget):
    """The newest analyses."""

    type: Literal["analyses"]
    limit: Limit = 5


class AnalysisWidget(_Widget):
    """One analysis pinned to the start page: its figures and chart, read again on opening."""

    type: Literal["analysis"]
    # None: not chosen yet.
    analysis_id: RecordId | None = None


class MailWidget(_Widget):
    """The newest messages of one mail folder."""

    type: Literal["mail"]
    # None: the person's first account, and its inbox.
    account_id: RecordId | None = None
    folder_id: FolderId | None = None
    unread_only: bool = False
    limit: Limit = 6


class NoteWidget(_Widget):
    """A note of the person, kept with the layout."""

    type: Literal["note"]
    text: str = Field(default="", max_length=NOTE_MAX)


Widget = Annotated[
    ServicesWidget | RecentWidget | AnalysesWidget | AnalysisWidget | MailWidget | NoteWidget,
    Field(discriminator="type"),
]


class Dashboard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    widgets: list[Widget] = Field(max_length=MAX_WIDGETS)

    @model_validator(mode="after")
    def _consistent(self) -> Dashboard:
        ids = [w.id for w in self.widgets]
        if len(set(ids)) != len(ids):
            raise ValueError("widget ids must be unique")
        for i, first in enumerate(self.widgets):
            for second in self.widgets[i + 1 :]:
                if first.overlaps(second):
                    raise ValueError(f"widgets {first.id!r} and {second.id!r} overlap")
        return self


def default_dashboard(*, mail: bool) -> Dashboard:
    """The start page before the person changes it, after the mock-up's start page."""
    widgets: list[_Widget] = [ServicesWidget(type="services", id="services", x=0, y=0, w=8, h=4)]
    if mail:
        widgets += [
            MailWidget(type="mail", id="mail", x=8, y=0, w=4, h=4),
            RecentWidget(type="recent", id="recent", x=8, y=4, w=4, h=4),
        ]
    else:
        widgets.append(RecentWidget(type="recent", id="recent", x=8, y=0, w=4, h=8))
    widgets += [
        AnalysesWidget(type="analyses", id="analyses", x=0, y=4, w=4, h=4),
        NoteWidget(type="note", id="note", x=4, y=4, w=4, h=4),
    ]
    return Dashboard.model_validate({"widgets": [w.model_dump() for w in widgets]})


async def load(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> Dashboard | None:
    """The person's own layout, or None while they keep the default."""
    async with sessionmaker() as db:
        row = await db.get(DashboardLayout, sub)
    if row is None:
        return None
    try:
        return Dashboard.model_validate({"widgets": row.data.get("widgets", [])})
    except ValidationError:
        logger.warning("stored start page of a person no longer validates; using the default")
        return None


async def save(
    sessionmaker: async_sessionmaker[AsyncSession], sub: str, dashboard: Dashboard
) -> None:
    data = {"version": 1, **dashboard.model_dump()}
    async with sessionmaker() as db, db.begin():
        row = await db.get(DashboardLayout, sub)
        if row is None:
            db.add(DashboardLayout(sub=sub, data=data, updated_at=utcnow()))
        else:
            row.data = data
            row.updated_at = utcnow()


async def delete(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> None:
    async with sessionmaker() as db, db.begin():
        row = await db.get(DashboardLayout, sub)
        if row is not None:
            await db.delete(row)
