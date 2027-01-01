"""The server directory (W2 §7): which MCP servers the installation has.

The source is the platform services catalogue `papaia.platform-services/1`, which the core
renders into `<PAPAIA_CONFIG_DIR>/platform/services.json` from the `exposes` declarations of its
modules and add-ons, mounted read-only. It is read with the kit's catalogue reader
(`papaia_kit.catalog.ServicesReader`, the reader the frame uses through `AppState.catalog`),
which checks size, schema and entry hashes and keeps the last valid version while the file is
invalid. Its entries of kind `mcp` are taken; papaia-work does not depend on LibreChat or its
configuration.

Every catalogue entry names an `audience` and is reached in identity mode `exchange` with it: a
token for that audience alone, exchanged for the person's own (§9.3). A server with an
authorization server of its own has no audience and so no catalogue entry; an administrator
adds it by hand (mode `oauth`).

An entry that exists but cannot be used keeps the reason in `blocked`. It is shown to
administrators, offered to nobody, and no token is exchanged for it:
- `not_approved`: the entry's `azp` lists the clients approved for its audience, and the
  workplace's client (`WORK_OIDC_CLIENT_ID`) is not among them. Without `azp` the exchange is
  tried, and the identity provider decides;
- `no_person`: its `identity` does not contain `person`;
- `stopped`: its module is stopped (`state: stopped`).

Servers an administrator adds live only in the database. `reconcile` brings the database in
line with the catalogue: new servers start as "neu", a changed address, audience or entry sends
an approved server back to review, a server gone from the catalogue is "entfernt" and keeps its
approval for 30 days.

**Changed entries.** An approval binds to the entry's hash: the kit's RFC 8785 `content_hash`
of the entry without its run state and without `azp` (`approval_hash`). Any other change
(address, audience, `identity`, operations, title, version) sends an approved or paused server
back to "neu prüfen", as changed server instructions do; the administrator approves it again,
and its tools keep their own approvals and fingerprints. Starting or stopping the module and a
changed `azp` change `blocked` only: a stopped server is usable as before once it runs again,
and a server whose `azp` leaves out the workplace's client reaches nobody until it names it
again. The binding stays local until a later papaia-kit release brings the same value as
`papaia_kit.catalog.approval_hash` (Fidonis/papaia-kit#71); that function then replaces
`approval_hash` here.

**Operations.** The entry's operations with `via: tools` are the proposal for the tool review:
`read` and `check` as reading, `write`, `send` and `delete` as writing. Each tool is still
approved on its own after an administrator listed the tools. A tool the server reports but the
entry does not declare is never offered (kit contract: highest data class, not writable). The
highest `data_class_max` of the operations is the proposed maximum data class of the server; a
writing operation is further held at its own `data_class_max` (`takes_up_to`).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from papaia_kit.catalog import Catalog, Entry, State, content_hash
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import McpServer, as_utc, utcnow
from work_bff.mcp.model import DATA_CLASSES, ToolInfo, class_rank

logger = logging.getLogger(__name__)

REMOVED_KEPT = timedelta(days=30)
# The identity mode of every catalogue entry.
CATALOGUE_MODE = "exchange"
# Why a catalogue entry cannot be used, in the order they are reported.
NOT_APPROVED = "not_approved"
NO_PERSON = "no_person"
STOPPED = "stopped"
# Effects of declared operations proposed as reading; `check` returns no content.
_READING = frozenset({"read", "check"})
# Column sizes of `mcp_servers` an entry has to fit into.
_KEY_MAX = 200
_URL_MAX = 500
# The core's tool servers that send what they are told out of the installation: the model
# gateway treats them as `public` whatever the catalogue says.
_OUTSIDE_AUDIENCES = frozenset({"mcp-firecrawl", "mcp-websearch"})
# What a writing tool of a catalogue server takes while its operation's class is not known.
_UNKNOWN_CLASS = "internal"


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    """One MCP entry of the catalogue, as the directory keeps it."""

    source_key: str
    origin: str
    name: str
    title: str
    description: str
    url: str
    audience: str
    entry_id: str
    provider: str
    version: str
    content_hash: str
    # The hash approvals bind to: the entry without its run state (see the module).
    approval_hash: str
    max_class: str | None = None
    # Declared tools as (name, "read" | "write"), the proposal for the tool review.
    suggested_access: tuple[tuple[str, str], ...] = ()
    # The declared highest data class of each tool as (name, class).
    tool_classes: tuple[tuple[str, str], ...] = ()
    # not_approved | no_person | stopped; None: usable.
    blocked: str | None = None

    def catalogue(self) -> dict[str, Any]:
        """What `McpServer.config["catalogue"]` keeps of the entry."""
        return {
            "entry": self.entry_id,
            "provider": self.provider,
            "version": self.version,
            "content_hash": self.content_hash,
            "approval_hash": self.approval_hash,
            "tool_classes": dict(self.tool_classes),
            "blocked": self.blocked,
        }


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return (slug or "server")[:30]


def told_more_than_taken(
    taking: Iterable[tuple[McpServer, str]], catalog: Catalog | None
) -> set[tuple[str, str]]:
    """Of `taking`, pairs of a server and the highest class a call of one of its tools may carry,
    those to whose calls the model gateway would let more of the memory of the platform; each as
    (server id, that class).

    The gateway knows a server by the front of its tools' names alone and judges every tool of it
    by the catalogue entry of that name, with the highest class of any of its operations (core
    `tools/lib/chat_tools.py`, `catalog_servers`); a name it does not know is told public things
    only. That is too much where an administrator lowered the server's class here, where a
    writing operation takes less than the server (`takes_up_to`), and where a server holds the
    name of an entry it does not follow, such as one added by hand."""
    named: dict[str, list[Entry]] = {}
    for entry in catalog.entries.values() if catalog is not None else ():
        if entry.kind == "mcp":
            named.setdefault(slugify(entry.id), []).append(entry)
    found = set()
    for server, limit in taking:
        entries = named.get(server.slug, [])
        # A name two entries lead to is one the gateway does not know.
        if len(entries) != 1 or entries[0].data.get("audience") in _OUTSIDE_AUDIENCES:
            continue
        entry = entries[0]
        follows = server.source_key == f"platform:{entry.provider}/{entry.id}"
        taken = min(server.max_class, limit, key=class_rank) if follows else DATA_CLASSES[0]
        if any(
            op.get(key) in DATA_CLASSES and class_rank(op[key]) > class_rank(taken)
            for op in entry.data.get("operations", ())
            for key in ("data_class", "data_class_max")
        ):
            found.add((server.id, limit))
    return found


# --- the catalogue --------------------------------------------------------------------------


def _text(value: Any) -> str:
    """German first, English as the fallback."""
    if not isinstance(value, Mapping):
        return ""
    return str(value.get("de") or value.get("en") or "")


def entry_blocked(entry: Entry, client_id: str) -> str | None:
    """Why a catalogue entry cannot be used as it stands; None for a usable one."""
    azp = entry.data.get("azp")
    if azp is not None and client_id not in azp:
        return NOT_APPROVED
    if "person" not in entry.data["identity"]:
        return NO_PERSON
    if entry.state is State.STOPPED:
        return STOPPED
    return None


# Fields an approval does not bind to: the run state (stopping or starting a module) and `azp`
# (the clients the core pairs with the audience; whether the workplace's client is among them
# decides `blocked`). A later papaia-kit release brings this value as
# `papaia_kit.catalog.approval_hash` (Fidonis/papaia-kit#71).
APPROVAL_FREE_FIELDS = ("state", "azp")


def approval_hash(data: Mapping[str, Any]) -> str:
    """The hash an approval binds to: the kit's RFC 8785 `content_hash` of the entry without
    `state` and `azp`. Interim until papaia-kit brings `approval_hash`."""
    return content_hash({k: v for k, v in data.items() if k not in APPROVAL_FREE_FIELDS})


def _directory_entry(entry: Entry, client_id: str) -> DirectoryEntry | None:
    data = entry.data
    source_key = f"platform:{entry.provider}/{entry.id}"
    url = str(data["address"])
    if len(source_key) > _KEY_MAX or len(url) > _URL_MAX:
        logger.warning("MCP entry %.60s left out: id or address too long", entry.id)
        return None
    tools = [op for op in data.get("operations", ()) if op.get("via") == "tools"]
    suggested = tuple(
        (str(op["name"]), "read" if op["effect"] in _READING else "write") for op in tools
    )
    tool_classes = tuple(
        (str(op["name"]), str(op["data_class_max"]))
        for op in tools
        if op["data_class_max"] in DATA_CLASSES
    )
    classes = [data_class for _, data_class in tool_classes]
    return DirectoryEntry(
        source_key=source_key,
        origin=f"{source_key}@{entry.version}"[:_KEY_MAX],
        name=entry.id,
        title=_text(data.get("title")) or entry.id,
        description=_text(data.get("description")),
        url=url,
        audience=str(data["audience"]),
        entry_id=entry.id,
        provider=entry.provider,
        version=entry.version,
        content_hash=entry.content_hash,
        approval_hash=approval_hash(data),
        max_class=max(classes, key=class_rank) if classes else None,
        suggested_access=suggested,
        tool_classes=tool_classes,
        blocked=entry_blocked(entry, client_id),
    )


def read_catalogue(catalog: Catalog | None, *, client_id: str) -> list[DirectoryEntry]:
    """The MCP entries of a catalogue the kit's reader accepted; none without one."""
    if catalog is None:
        return []
    entries: list[DirectoryEntry] = []
    for entry in catalog.entries.values():
        if entry.kind != "mcp":
            continue
        found = _directory_entry(entry, client_id)
        if found is not None:
            entries.append(found)
    return entries


def catalogue_of(server: McpServer) -> Mapping[str, Any] | None:
    """The catalogue entry a server follows, as the last reconciliation saw it."""
    value = (server.config or {}).get("catalogue") if server.source_key else None
    return value if isinstance(value, Mapping) else None


def blocked(server: McpServer) -> str | None:
    """Why the server's catalogue entry cannot be used now; None for a usable server."""
    entry = catalogue_of(server)
    reason = entry.get("blocked") if entry is not None else None
    return str(reason) if reason else None


def declared(server: McpServer) -> frozenset[str] | None:
    """The tools the server's catalogue entry declares; None for a server added by hand."""
    if catalogue_of(server) is None:
        return None
    return frozenset((server.config or {}).get("suggested_access") or {})


def is_declared(server: McpServer | None, tool: str) -> bool:
    """Whether the catalogue entry the server follows declares `tool`."""
    return server is not None and tool in (declared(server) or ())


def proposed_access(server: McpServer, info: ToolInfo) -> str:
    """``read`` or ``write`` as proposed now for a tool as the server sends it: from the
    catalogue's operations, for a server added by hand from the server's own hint. Anything
    that is not clearly reading is ``write``."""
    suggested = (server.config or {}).get("suggested_access") or {}
    access = suggested.get(info.name)
    if access is None and declared(server) is None and info.read_only_hint is True:
        return "read"
    return "read" if access == "read" else "write"


def takes_up_to(server: McpServer, tool: str, access: str) -> str:
    """The highest data class of content a call of `tool` may carry: the server's maximum class,
    and for a writing operation of the catalogue never above its `data_class_max`, which is the
    class declared by the provider or lowered by the operator. Writing is what the catalogue or
    the administrator says it is. Reading operations follow the server's class alone."""
    entry = catalogue_of(server)
    proposed = (server.config or {}).get("suggested_access") or {}
    if entry is None or (access == "read" and proposed.get(tool) != "write"):
        return server.max_class
    operation_class = (entry.get("tool_classes") or {}).get(tool)
    if operation_class not in DATA_CLASSES:
        operation_class = _UNKNOWN_CLASS
    return min(server.max_class, str(operation_class), key=class_rank)


# --- reconciliation -------------------------------------------------------------------------


async def _unique_slug(db: AsyncSession, name: str, taken: set[str]) -> str:
    base = slugify(name)
    slug, n = base, 2
    while slug in taken:
        slug = f"{base[:27]}-{n}"
        n += 1
    taken.add(slug)
    return slug


def _match(rows: list[McpServer], entries: list[DirectoryEntry]) -> dict[str, McpServer]:
    """The row each entry follows: by its source key, else an unclaimed row at its address
    (an entry whose provider or id changed keeps its approval state)."""
    by_key = {r.source_key: r for r in rows if r.source_key}
    by_url = {r.url: r for r in rows if r.source_key}
    matched: dict[str, McpServer] = {}
    claimed: set[str] = set()
    for entry in entries:
        row = by_key.get(entry.source_key)
        if row is not None and row.id not in claimed:
            matched[entry.source_key] = row
            claimed.add(row.id)
    for entry in entries:
        row = by_url.get(entry.url)
        if entry.source_key not in matched and row is not None and row.id not in claimed:
            matched[entry.source_key] = row
            claimed.add(row.id)
    return matched


async def reconcile(
    sessionmaker: async_sessionmaker[AsyncSession],
    entries: list[DirectoryEntry],
    *,
    on_when_new: Collection[str] = (),
    class_limit: Callable[[McpServer], str | None] | None = None,
) -> int:
    """Brings `mcp_servers` in line with the catalogue; returns how many rows changed. An entry
    with an id of `on_when_new` is found with "on in new conversations" set. Where `class_limit`
    names a class for a server, its maximum is held at or below it, also once approved."""
    now = utcnow()
    changes = 0
    async with sessionmaker() as db, db.begin():
        rows = list(await db.scalars(select(McpServer)))
        taken = {r.slug for r in rows}
        matched = _match(rows, entries)
        seen: set[str] = set()
        for entry in entries:
            row = matched.get(entry.source_key)
            if row is None:
                row = McpServer(
                    slug=await _unique_slug(db, entry.name, taken),
                    origin=entry.origin,
                    source_key=entry.source_key,
                    title=entry.title,
                    description=entry.description,
                    url=entry.url,
                    internal=True,
                    mode=CATALOGUE_MODE,
                    mode_hint=CATALOGUE_MODE,
                    audience=entry.audience,
                    max_class=entry.max_class or "internal",
                    default_on=bool(entry.entry_id) and entry.entry_id in on_when_new,
                    state="new",
                    config=_config(entry, {}),
                )
                row.max_class = _within(row, class_limit)
                db.add(row)
                await db.flush()
                logger.info("MCP server found: %s (%s)", entry.title, entry.origin)
                changes += 1
                seen.add(row.id)
                continue
            seen.add(row.id)
            config = dict(row.config or {})
            bound = (config.get("catalogue") or {}).get("approval_hash")
            # A row from before the kit's catalogue has no hash yet: address, mode and audience
            # alone tell whether it changed.
            changed = (
                row.url != entry.url
                or row.mode_hint != CATALOGUE_MODE
                or row.audience != entry.audience
                or (bound is not None and bound != entry.approval_hash)
            )
            before = (
                row.state,
                row.origin,
                row.audience,
                row.mode,
                config.get("catalogue"),
                row.max_class,
            )
            row.origin = entry.origin
            row.source_key = entry.source_key
            row.audience = entry.audience
            # The mode of a catalogue entry is not the administrator's choice.
            row.mode = CATALOGUE_MODE
            row.mode_hint = CATALOGUE_MODE
            row.config = _config(entry, config)
            if row.state == "removed":
                row.removed_at = None
                row.state = (
                    "approved"
                    if row.approved_at and not changed
                    else ("review" if row.approved_at else "new")
                )
            elif changed and row.state in ("approved", "paused"):
                row.state = "review"
                logger.warning(
                    "MCP server %s changed in the catalogue; approval suspended", row.slug
                )
            if changed:
                row.url = entry.url
            if row.state == "new":
                row.title = entry.title
                row.description = entry.description
                if entry.max_class:
                    row.max_class = entry.max_class
            row.max_class = _within(row, class_limit)
            after = (
                row.state,
                row.origin,
                row.audience,
                row.mode,
                entry.catalogue(),
                row.max_class,
            )
            if changed or before != after:
                row.updated_at = now
                changes += 1
        for row in rows:
            if row.source_key and row.id not in seen and row.state != "removed":
                row.state = "removed"
                row.removed_at = now
                row.updated_at = now
                changes += 1
                logger.info("MCP server gone from the catalogue: %s", row.slug)
        # Not evaluated against the loaded rows: their stored times come back without a zone.
        await db.execute(
            delete(McpServer)
            .where(McpServer.state == "removed", McpServer.removed_at < now - REMOVED_KEPT)
            .execution_options(synchronize_session=False)
        )
    return changes


def _within(server: McpServer, class_limit: Callable[[McpServer], str | None] | None) -> str:
    """The server's maximum class, lowered to its limit where it has one."""
    limit = class_limit(server) if class_limit is not None else None
    if limit is None or class_rank(server.max_class) <= class_rank(limit):
        return server.max_class
    return limit


def _config(entry: DirectoryEntry, current: dict[str, Any]) -> dict[str, Any]:
    config = dict(current)
    config["source_title"] = entry.title
    config["suggested_access"] = dict(entry.suggested_access)
    config["catalogue"] = entry.catalogue()
    return config


def removed_long_ago(row: McpServer) -> bool:
    return bool(row.removed_at and as_utc(row.removed_at) < utcnow() - REMOVED_KEPT)
