"""The calculation tools of the workplace (`calc/tools.py`) as an entry of the server list.

They run in work-bff: no server, no network, no token. They have a row in `mcp_servers` with a
fixed id all the same, so that they are switched per conversation, taken into a person's defaults
and offered to the model on the same way as the tools of a server.

- **On and off**: `WORK_CALCULATION_TOOLS` (default `on`). On, new conversations start with them
  unless the person chose otherwise; off, they are offered nowhere. There is nothing to approve,
  so the administration of servers does not list the row.
- **Data class**: the arguments stay in the process, so the entry takes content of every class. A
  result says nothing the conversation does not hold already and raises no class: it is `public`,
  and the conversation keeps its own.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import McpServer, utcnow
from work_bff.mcp.model import DATA_CLASSES

SERVER_ID = "builtin-calculation"
TITLES = {"de": "Rechnen", "en": "Calculation"}
RESULT_CLASS = DATA_CLASSES[0]
_SLUG = "calc"


def is_builtin(server_id: str | None) -> bool:
    return server_id == SERVER_ID


async def ensure(sessionmaker: async_sessionmaker[AsyncSession], *, on: bool) -> bool:
    """Brings the row in line with the setting; returns whether it changed."""
    state = "approved" if on else "paused"
    async with sessionmaker() as db:
        row = await db.get(McpServer, SERVER_ID)
        if row is not None:
            if row.state == state:
                return False
            row.state = state
            row.updated_at = utcnow()
            await db.commit()
            return True
        if not on:
            return False
        slug, n = _SLUG, 2
        while await db.scalar(select(McpServer.id).where(McpServer.slug == slug)):
            slug, n = f"{_SLUG}-{n}", n + 1
        db.add(
            McpServer(
                id=SERVER_ID,
                slug=slug,
                origin="builtin",
                title=TITLES["de"],
                description="Ausdrücke, Kalenderdaten, Einheiten und Tabellen genau berechnen",
                url="",
                internal=True,
                mode="none",
                mode_hint="none",
                max_class=DATA_CLASSES[-1],
                state=state,
                health="reachable",
                default_on=True,
            )
        )
        try:
            await db.commit()
        except IntegrityError:
            return False  # another process added it at the same moment
    return True
