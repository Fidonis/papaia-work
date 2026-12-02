"""The module panel: the person's conversations by day (kit shell §12, concept §7).

The document carries the panel as the server knows it when the page loads: the newest 50 of
the conversations the list shows, by the kit's day groups in `WORK_TIME_ZONE`, each with the
actions rename and delete (links to their pages).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from papaia_kit.ui.shell import MAX_PANEL_ROWS, PANEL_PERIODS, panel_period
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import as_utc, listed_conversations
from work_bff.frame.shell import label


@dataclass(frozen=True, slots=True)
class Row:
    id: str
    title: str
    updated_at: datetime  # aware


async def recent_rows(sessionmaker: async_sessionmaker[AsyncSession], owner: str) -> list[Row]:
    """The person's newest conversations, with the filter of the conversation list."""
    async with sessionmaker() as db:
        found = await db.scalars(listed_conversations(owner).limit(MAX_PANEL_ROWS))
        return [Row(c.id, c.title, as_utc(c.updated_at)) for c in found]


def panel(
    rows: Iterable[Row], *, current: str | None, now: datetime, texts: dict[str, str]
) -> dict[str, Any]:
    """The panel input: at most 50 rows, newest first, grouped by the kit's day periods.

    `current` is the href (`/c/<id>`) of the conversation the page shows, or None.
    """
    newest = sorted(rows, key=lambda row: row.updated_at, reverse=True)[:MAX_PANEL_ROWS]
    groups: dict[str, list[dict[str, Any]]] = {period: [] for period in PANEL_PERIODS}
    for row in newest:
        href = f"/c/{row.id}"
        item: dict[str, Any] = {
            "label": label(row.title, texts["conversation.untitled"]),
            "href": href,
            "actions": [
                {"label": texts["action.rename"], "href": f"{href}/rename"},
                {"label": texts["action.delete"], "href": f"{href}/delete", "destructive": True},
            ],
        }
        if href == current:
            item["current"] = True
        groups[panel_period(row.updated_at, now)].append(item)
    return {
        "label": texts["panel.label"],
        "icon": "messages-square",
        "more": {"label": texts["panel.all"], "href": "/c"},
        "groups": [{"period": period, "items": items} for period, items in groups.items() if items],
    }
