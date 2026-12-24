"""Who may see and start a preset, and what a conversation started with one gets.

A preset with an owner is private to that person: nobody else sees or starts it, administrators
included, and every answer to them is the one for a preset that does not exist.

A preset never widens rights: of its tool servers a person gets those they may use and that are
approved, of its model only one the workplace offers them. The rest is left out and said.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from work_bff.auth.sessions import Principal
from work_bff.db import ConversationPreset, McpServer, Preset, PresetVersion
from work_bff.engine.classes import takes
from work_bff.mcp import websearch
from work_bff.mcp.service import McpService
from work_bff.presets.model import PresetContent

_SERVER_PREFIX = "server:"
# Tool servers that are part of the workplace itself: they follow the person's defaults, so
# that choosing a preset does not switch them off.
_BUILTIN = "builtin"


def offered_to(preset: Preset, roles: Sequence[str]) -> bool:
    """Whether the preset is among the choice of a person with these roles."""
    return (
        preset.owner is None
        and preset.state == "enabled"
        and preset.removed_at is None
        and (not preset.roles or bool(set(preset.roles) & set(roles)))
    )


def may_start(preset: Preset, roles: Sequence[str], *, sub: str, admin: bool) -> bool:
    """A person's own preset only its owner; of the organisation's also one that is not offered
    an administrator, to test it."""
    if preset.owner is not None:
        return preset.owner == sub
    if offered_to(preset, roles):
        return True
    return admin and preset.removed_at is None


async def find(
    db: AsyncSession, key: str, roles: Sequence[str], *, sub: str, admin: bool
) -> Preset | None:
    """The preset of an address as the person may start it, None else.

    Links of other modules carry no dots (kit `contract/pages.md`): there the id stands with
    hyphens instead. Only presets the person may start count, so that one they do not see never
    takes the address of another; of two, the one in their choice."""
    preset = await db.get(Preset, key)
    if preset is not None or "." in key:
        if preset is None or not may_start(preset, roles, sub=sub, admin=admin):
            return None
        return preset
    organisation = select(Preset).where(
        Preset.owner.is_(None), func.replace(Preset.id, ".", "-") == key
    )
    found = list(await db.scalars(organisation))
    matches = [p for p in found if offered_to(p, roles)] or [
        p for p in found if may_start(p, roles, sub=sub, admin=admin)
    ]
    return matches[0] if len(matches) == 1 else None


async def content_of(db: AsyncSession, version_id: str) -> PresetContent:
    version = await db.get(PresetVersion, version_id)
    if version is None:
        # Its owner deleted or saved the preset since its row was read.
        raise HTTPException(status.HTTP_409_CONFLICT, detail="preset_changed")
    return PresetContent.model_validate(version.content)


def tool_ref(server: McpServer) -> str:
    """How a preset names a server: by its catalogue entry, which stays when the server is
    removed and comes back; one added by hand by its id."""
    if server.source_key is None:
        return f"{_SERVER_PREFIX}{server.id}"
    entry = (server.config or {}).get("catalogue", {}).get("entry")
    return str(entry or server.source_key.rsplit("/", 1)[-1])


def servers_by_ref(servers: Sequence[McpServer]) -> dict[str, McpServer]:
    """The server a reference means; of two with the same one, the approved one."""
    found: dict[str, McpServer] = {}
    for server in sorted(servers, key=lambda s: (s.state == "approved", s.updated_at)):
        found[tool_ref(server)] = server
    return found


@dataclass(slots=True)
class ToolPlan:
    """The servers a conversation starts with, and what it starts without."""

    selection: dict[str, list[str] | None] = field(default_factory=dict)
    available: list[str] = field(default_factory=list)
    # Titles of servers the person knows of; the others are only counted.
    left_out: list[str] = field(default_factory=list)
    left_out_other: int = 0


async def plan_tools(
    mcp: McpService | None, principal: Principal, refs: Sequence[str], *, limit: int
) -> ToolPlan:
    plan = ToolPlan()
    if mcp is None:
        plan.left_out_other = len(refs)
        return plan
    async with mcp.sessionmaker() as db:
        rows = list(await db.scalars(select(McpServer)))
    by_ref = servers_by_ref(rows)
    granted, _ = await mcp.granted(principal.sub)
    usable: list[McpServer] = []
    for ref in refs:
        server = by_ref.get(ref)
        if server is None or not mcp.offered(server):
            plan.left_out_other += 1
        elif mcp.allowed(server, principal.roles, granted):
            usable.append(server)
        elif server.access == "request":
            plan.left_out.append(server.title)
        else:
            plan.left_out_other += 1
    states = await asyncio.gather(*(mcp.person_server(principal, s) for s in usable))
    count = 0
    for state in states:
        if state.refused:
            plan.left_out_other += 1
        elif count + len(state.tools) > limit:
            plan.left_out.append(state.server.title)
        else:
            count += len(state.tools)
            plan.selection[state.server.id] = None
            plan.available.append(state.server.title)
    builtin = [s for s in rows if s.origin == _BUILTIN and mcp.offered(s)]
    if builtin:
        own = await mcp.defaults(principal)
        for server in builtin:
            if websearch.starts_on(
                server, own, mcp.settings.web_search_server, mcp.settings.web_search_default
            ):
                plan.selection[server.id] = None
    return plan


@dataclass(slots=True)
class ToolChoices:
    """The tool servers a person may put into a preset of their own, by reference."""

    usable: dict[str, McpServer] = field(default_factory=dict)
    # Those they may ask access to: named where a draft leaves them out.
    requestable: dict[str, McpServer] = field(default_factory=dict)

    def split(self, refs: Sequence[str]) -> tuple[list[str], list[str], int]:
        """The references to keep, the titles to name of the others, and how many more."""
        kept = [ref for ref in refs if ref in self.usable]
        named = [self.requestable[ref].title for ref in refs if ref in self.requestable]
        return kept, named, len(refs) - len(kept) - len(named)


async def tool_choices(
    mcp: McpService | None, principal: Principal, *, data_class: str
) -> ToolChoices:
    """`data_class`: the class of typed text, which a server has to take to be of any use."""
    choices = ToolChoices()
    if mcp is None:
        return choices
    async with mcp.sessionmaker() as db:
        rows = list(await db.scalars(select(McpServer)))
    granted, _ = await mcp.granted(principal.sub)
    allowed: dict[str, McpServer] = {}
    for ref, server in servers_by_ref(rows).items():
        if server.origin == _BUILTIN or not mcp.offered(server):
            continue
        if not takes(server.max_class, data_class):
            continue
        if mcp.allowed(server, principal.roles, granted):
            allowed[ref] = server
        elif server.access == "request":
            choices.requestable[ref] = server
    states = await asyncio.gather(*(mcp.person_server(principal, s) for s in allowed.values()))
    choices.usable = {
        ref: server
        for (ref, server), state in zip(allowed.items(), states, strict=True)
        if not state.refused
    }
    return choices


def is_builtin(server: McpServer) -> bool:
    return server.origin == _BUILTIN


@dataclass(slots=True, frozen=True)
class Kept:
    """The preset of a conversation as it was started."""

    chosen: ConversationPreset
    label: str
    content: PresetContent
    # A preset of the person's own.
    own: bool


async def kept(db: AsyncSession, conversation_id: str) -> Kept | None:
    # In one statement: the owner of an own preset may delete it at any moment.
    found = await db.execute(
        select(ConversationPreset, PresetVersion, Preset.owner)
        .join(PresetVersion, PresetVersion.id == ConversationPreset.version_id)
        .join(Preset, Preset.id == PresetVersion.preset_id)
        .where(ConversationPreset.conversation_id == conversation_id)
    )
    row = found.one_or_none()
    if row is None:
        return None
    chosen, version, owner = row
    content = PresetContent.model_validate(version.content)
    return Kept(chosen, version.label, content, owner is not None)
