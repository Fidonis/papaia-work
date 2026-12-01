"""The server directory (W2 §7): which MCP servers the installation has.

The source is the platform services catalogue `papaia.platform-services/1`, which the core
renders into `<PAPAIA_CONFIG_DIR>/platform/services.json` from the `exposes` declarations of its
modules and add-ons, mounted read-only. Its entries of kind `mcp` are read; papaia-work does not
depend on LibreChat or its configuration.

Servers an administrator adds live only in the database. `reconcile` brings the database in
line with the sources: new servers start as "neu", a changed address or authentication sends an
approved server back to review, a server gone from its source is "entfernt" and keeps its
approval for 30 days.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import McpServer, as_utc, utcnow
from work_bff.mcp.model import DATA_CLASSES

logger = logging.getLogger(__name__)

REMOVED_KEPT = timedelta(days=30)


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    source_key: str
    origin: str
    name: str
    title: str
    description: str
    url: str
    mode_hint: str
    audience: str | None = None
    max_class: str | None = None
    # mode "none": send the person's address and subject (attribution only, internal hosts).
    identity_headers: bool = False
    # mode "key": the header the key goes into.
    key_header: str | None = None
    # platform catalogue: tools the source marks as reading or writing.
    suggested_access: tuple[tuple[str, str], ...] = ()


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return (slug or "server")[:30]


# --- sources --------------------------------------------------------------------------------


def read_platform_services(path: str) -> list[DirectoryEntry]:
    """MCP entries of `papaia.platform-services/1`.

    An entry marked `consumable: false` is left out, except one with `auth: own_oauth`: the
    catalogue never marks those consumable, because no platform token reaches them, and that is
    exactly the case of a server with a sign-in of its own (mode `oauth`)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("platform services catalogue not readable: %s", exc)
        return []
    if not isinstance(data, dict) or data.get("format") != "papaia.platform-services/1":
        logger.warning("platform services catalogue has an unknown format")
        return []
    entries: list[DirectoryEntry] = []
    for raw in data.get("services") or []:
        if not isinstance(raw, dict) or raw.get("kind") != "mcp" or not raw.get("url"):
            continue
        auth = raw.get("auth")
        if raw.get("consumable") is False and auth != "own_oauth":
            logger.info("MCP server %s not consumable: %s", raw.get("id"), raw.get("reason"))
            continue
        if auth == "oidc_bearer":
            mode = "exchange" if raw.get("token_exchange") else "forward"
        elif auth == "own_oauth":
            mode = "oauth"
        else:
            mode = "none"
        addon = str(raw.get("addon") or "core")
        service_id = str(raw.get("id") or "")
        title = raw.get("title") if isinstance(raw.get("title"), dict) else {}
        description = raw.get("description") if isinstance(raw.get("description"), dict) else {}
        max_class = raw.get("max_class")
        suggested = tuple(
            (str(t.get("name")), "write" if t.get("access") == "write" else "read")
            for t in raw.get("suggested_tools") or []
            if isinstance(t, dict) and t.get("name")
        )
        entries.append(
            DirectoryEntry(
                source_key=f"platform:{addon}/{service_id}",
                origin=f"platform:{addon}/{service_id}@{raw.get('version') or ''}",
                name=service_id,
                title=str((title or {}).get("de") or (title or {}).get("en") or service_id),
                description=str(
                    (description or {}).get("de") or (description or {}).get("en") or ""
                ),
                url=str(raw["url"]),
                mode_hint=mode,
                audience=str(raw["audience"]) if raw.get("audience") else None,
                max_class=max_class if max_class in DATA_CLASSES else None,
                suggested_access=suggested,
            )
        )
    return entries


def read_sources(*, directory_file: str) -> list[DirectoryEntry]:
    """The entries of the platform services catalogue; none while it is not configured."""
    return read_platform_services(directory_file) if directory_file else []


# --- reconciliation -------------------------------------------------------------------------


async def _unique_slug(db: AsyncSession, name: str, taken: set[str]) -> str:
    base = slugify(name)
    slug, n = base, 2
    while slug in taken:
        slug = f"{base[:27]}-{n}"
        n += 1
    taken.add(slug)
    return slug


async def reconcile(
    sessionmaker: async_sessionmaker[AsyncSession], entries: list[DirectoryEntry]
) -> int:
    """Brings `mcp_servers` in line with the sources; returns how many rows changed."""
    now = utcnow()
    changes = 0
    async with sessionmaker() as db, db.begin():
        rows = list(await db.scalars(select(McpServer)))
        taken = {r.slug for r in rows}
        by_key = {r.source_key: r for r in rows if r.source_key}
        by_url = {r.url: r for r in rows if r.source_key}
        seen: set[str] = set()
        for entry in entries:
            row = by_key.get(entry.source_key) or by_url.get(entry.url)
            if row is None:
                row = McpServer(
                    slug=await _unique_slug(db, entry.name, taken),
                    origin=entry.origin,
                    source_key=entry.source_key,
                    title=entry.title,
                    description=entry.description,
                    url=entry.url,
                    internal=True,
                    mode=entry.mode_hint,
                    mode_hint=entry.mode_hint,
                    audience=entry.audience,
                    max_class=entry.max_class or "internal",
                    state="new",
                    config=_config(entry, {}),
                )
                db.add(row)
                await db.flush()
                logger.info("MCP server found: %s (%s)", entry.title, entry.origin)
                changes += 1
                seen.add(row.id)
                continue
            seen.add(row.id)
            changed = row.url != entry.url or row.mode_hint != entry.mode_hint
            before = (row.state, row.origin, row.source_key, row.audience)
            row.origin = entry.origin
            row.source_key = entry.source_key
            row.audience = entry.audience or row.audience
            row.config = _config(entry, row.config or {})
            if row.state == "removed":
                row.removed_at = None
                row.state = (
                    "approved"
                    if row.approved_at and not changed
                    else ("review" if row.approved_at else "new")
                )
            elif changed and row.state in ("approved", "paused"):
                row.state = "review"
                logger.warning("MCP server %s changed in its source; approval suspended", row.slug)
            if changed:
                row.url = entry.url
                row.mode_hint = entry.mode_hint
                if row.state in ("new", "review"):
                    row.mode = entry.mode_hint
            if row.state == "new":
                row.title = entry.title
                row.description = entry.description
                if entry.max_class:
                    row.max_class = entry.max_class
            if changed or before != (row.state, row.origin, row.source_key, row.audience):
                row.updated_at = now
                changes += 1
        for row in rows:
            if row.source_key and row.id not in seen and row.state != "removed":
                row.state = "removed"
                row.removed_at = now
                row.updated_at = now
                changes += 1
                logger.info("MCP server gone from its source: %s", row.slug)
        await db.execute(
            delete(McpServer).where(
                McpServer.state == "removed", McpServer.removed_at < now - REMOVED_KEPT
            )
        )
    return changes


def _config(entry: DirectoryEntry, current: dict[str, Any]) -> dict[str, Any]:
    config = dict(current)
    config["source_title"] = entry.title
    if entry.identity_headers:
        config.setdefault("identity_headers", True)
    if entry.key_header:
        config.setdefault("key_header", entry.key_header)
    if entry.suggested_access:
        config["suggested_access"] = dict(entry.suggested_access)
    return config


def removed_long_ago(row: McpServer) -> bool:
    return bool(row.removed_at and as_utc(row.removed_at) < utcnow() - REMOVED_KEPT)
