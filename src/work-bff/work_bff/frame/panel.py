"""The module panel: the person's conversations by day (kit shell §12, concept §7)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from papaia_kit.ui.shell import MAX_PANEL_ROWS, PANEL_PERIODS, panel_period


@dataclass(frozen=True, slots=True)
class Row:
    id: str
    title: str
    updated_at: datetime  # aware


def panel(
    rows: Iterable[Row], *, current: str | None, now: datetime, texts: dict[str, str]
) -> dict[str, Any]:
    """The panel input: at most 50 rows, newest first, grouped by the kit's day periods."""
    newest = sorted(rows, key=lambda row: row.updated_at, reverse=True)[:MAX_PANEL_ROWS]
    groups: dict[str, list[dict[str, Any]]] = {period: [] for period in PANEL_PERIODS}
    for row in newest:
        label = row.title.strip() or texts["conversation.untitled"]
        item: dict[str, Any] = {
            "label": label,
            "href": f"/c/{row.id}",
            "actions": [
                {"label": texts["action.rename"], "href": f"/c/{row.id}/rename"},
                {
                    "label": texts["action.delete"],
                    "href": f"/c/{row.id}/delete",
                    "destructive": True,
                },
            ],
        }
        if row.id == current:
            item["current"] = True
        groups[panel_period(row.updated_at, now)].append(item)
    return {
        "label": texts["panel.label"],
        "icon": "messages-square",
        "more": {"label": texts["panel.all"], "href": "/c"},
        "groups": [{"period": period, "items": items} for period, items in groups.items() if items],
    }
