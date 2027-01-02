"""What the workplace keeps about a person: the summary, the export and the deletion of a
category, for papaia Me and for the workplace's own export.

The categories are those of the declaration: conversations, analyses and mail accounts. The
summary names counts only, never content. The export (`papaia.work-export/1`, schema
`work-export-1.json` beside this file) is built on every call and never stored.
"""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload, undefer

from work_bff import dashboard, preferences
from work_bff.db import (
    Analysis,
    Conversation,
    ConversationClass,
    ConversationPreset,
    ConversationProject,
    ConversationServer,
    ConversationTrace,
    MailAccount,
    McpAccessGrant,
    McpAccessRequest,
    McpCredential,
    McpPersonDefault,
    McpServer,
    Message,
    MessageFile,
    MessageTool,
    MessageToolFile,
    Preset,
    PresetVersion,
    Project,
    ProjectFile,
    TraceDebugCentral,
    TraceDebugOwn,
    as_utc,
)
from work_bff.erasure.person import OWN_CONVERSATIONS, erase_category
from work_bff.mcp.knowledge_map import is_note
from work_bff.me.declaration import EXPORT_FORMAT

SUMMARY_TEXTS: Mapping[str, Mapping[str, Mapping[str, str]]] = {
    "conversations": {
        "title": {"de": "Gespräche", "en": "Conversations"},
        "purpose": {
            "de": "Damit Sie frühere Gespräche mit den angehängten Dateien wieder öffnen, "
            "fortsetzen und die Dateien durchsuchen lassen können.",
            "en": "So you can open and continue earlier conversations with the files attached "
            "to them, and have the files searched.",
        },
        "retention": {
            "de": "Bis Sie das Gespräch löschen.",
            "en": "Until you delete the conversation.",
        },
    },
    "analyses": {
        "title": {"de": "Analysen", "en": "Analyses"},
        "purpose": {
            "de": "Damit Sie hochgeladene Tabellen mit ihrer Ansicht und dem Gespräch daneben "
            "wieder öffnen können.",
            "en": "So you can reopen uploaded tables with their view and the conversation "
            "beside them.",
        },
        "retention": {
            "de": "Bis Sie die Analyse löschen.",
            "en": "Until you delete the analysis.",
        },
    },
    "mail_accounts": {
        "title": {"de": "Postfächer", "en": "Mailboxes"},
        "purpose": {
            "de": "Damit der Arbeitsplatz Ihre Post lesen und in Ihrem Namen senden kann.",
            "en": "So the workplace can read your mail and send it in your name.",
        },
        "retention": {
            "de": "Bis Sie das Postfach entfernen. Passwörter und Schlüssel liegen "
            "verschlüsselt und werden nie ausgegeben.",
            "en": "Until you remove the mailbox. Passwords and keys are stored encrypted and "
            "never handed out.",
        },
    },
}


async def counts(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> dict[str, int]:
    async with sessionmaker() as db:
        conversations = await db.scalar(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.owner == sub, OWN_CONVERSATIONS)
        )
        analyses = await db.scalar(
            select(func.count()).select_from(Analysis).where(Analysis.owner == sub)
        )
        mail_accounts = await db.scalar(
            select(func.count()).select_from(MailAccount).where(MailAccount.owner == sub)
        )
    return {
        "conversations": int(conversations or 0),
        "analyses": int(analyses or 0),
        "mail_accounts": int(mail_accounts or 0),
    }


async def summary(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> dict[str, Any]:
    counted = await counts(sessionmaker, sub)
    return {
        "contract": 2,
        "categories": [
            {
                "id": category,
                "title": dict(texts["title"]),
                "count": counted[category],
                "data_class": "personal",
                "purpose": dict(texts["purpose"]),
                "retention": dict(texts["retention"]),
            }
            for category, texts in SUMMARY_TEXTS.items()
        ],
    }


# What the two consumers of the export take of the workplace: papaia Me of one module (its
# ME_EXPORT_MAX_BYTES, default) and `papaia-ctl person export`. Both leave out a larger answer
# as a whole, so what does not fit of the files is left out of it instead.
ME_EXPORT_MAX_BYTES = 16 * 1024 * 1024
CTL_EXPORT_MAX_BYTES = 100 * 1024 * 1024
# For what surrounds the document on its way.
_EXPORT_HEADROOM = 64 * 1024


async def export_document(
    sessionmaker: async_sessionmaker[AsyncSession],
    sub: str,
    *,
    person: Mapping[str, Any],
    max_bytes: int | None = None,
) -> dict[str, Any]:
    """Everything the workplace stores about the person (`papaia.work-export/1`).

    With `max_bytes` the document stays within it: every file is listed, but content and text
    that do not fit are null and the entry says `left_out`."""
    document, files, of_projects = await _without_files(sessionmaker, sub, person)
    of_tools = await _tool_files(sessionmaker, sub)
    entries = [entry for entry, _ in [*files, *of_projects]] + of_tools
    document["files"] = [entry for entry, _ in files]
    document["project_files"] = [entry for entry, _ in of_projects]
    document["tool_files"] = of_tools
    room = None
    if max_bytes is not None:
        # Measured with every file marked as left out, so the document cannot outgrow it.
        for entry in entries:
            entry["left_out"] = "size_limit"
        room = max_bytes - _size(document) - _EXPORT_HEADROOM
    for entry, text_chars in files:
        room = await _fill(sessionmaker, MessageFile, entry, text_chars, room)
    for entry, text_chars in of_projects:
        room = await _fill(sessionmaker, ProjectFile, entry, text_chars, room)
    for entry in of_tools:
        room = await _fill(sessionmaker, MessageToolFile, entry, 0, room)
    return document


async def export_stream(
    sessionmaker: async_sessionmaker[AsyncSession], sub: str, *, person: Mapping[str, Any]
) -> AsyncIterator[bytes]:
    """The complete export as JSON text, written one file at a time: all files of a person are
    not held in memory together."""
    document, files, of_projects = await _without_files(sessionmaker, sub, person)
    of_tools = await _tool_files(sessionmaker, sub)
    head = json.dumps(document, ensure_ascii=False, indent=2).removesuffix("\n}")

    async def listed(
        model: type[MessageFile | ProjectFile | MessageToolFile],
        rows: list[tuple[dict[str, Any], int]],
    ) -> AsyncIterator[bytes]:
        for index, (entry, text_chars) in enumerate(rows):
            filled = dict(entry)
            await _fill(sessionmaker, model, filled, text_chars, None)
            separator = ",\n" if index else "\n"
            yield (separator + json.dumps(filled, ensure_ascii=False)).encode()

    async def parts() -> AsyncIterator[bytes]:
        yield f'{head},\n  "files": ['.encode()
        async for part in listed(MessageFile, files):
            yield part
        yield b'\n  ],\n  "project_files": ['
        async for part in listed(ProjectFile, of_projects):
            yield part
        yield b'\n  ],\n  "tool_files": ['
        async for part in listed(MessageToolFile, [(entry, 0) for entry in of_tools]):
            yield part
        yield b"\n  ]\n}"

    return parts()


async def _without_files(
    sessionmaker: async_sessionmaker[AsyncSession], sub: str, person: Mapping[str, Any]
) -> tuple[dict[str, Any], list[tuple[dict[str, Any], int]], list[tuple[dict[str, Any], int]]]:
    """The export without the files, and the entries of the files of conversations and of
    projects without content and text, each with the length of its text."""
    async with sessionmaker() as db:
        conversations = list(
            await db.scalars(
                select(Conversation)
                .where(Conversation.owner == sub)
                .options(selectinload(Conversation.messages))
                .order_by(Conversation.created_at)
            )
        )
        held = await db.execute(
            select(ConversationClass.conversation_id, ConversationClass.data_class)
            .join(Conversation, Conversation.id == ConversationClass.conversation_id)
            .where(Conversation.owner == sub)
        )
        classes = {conversation_id: data_class for conversation_id, data_class in held}
        started = await db.execute(
            select(ConversationPreset, PresetVersion)
            .join(PresetVersion, PresetVersion.id == ConversationPreset.version_id)
            .join(Conversation, Conversation.id == ConversationPreset.conversation_id)
            .where(Conversation.owner == sub)
        )
        presets = {
            chosen.conversation_id: {
                "id": chosen.preset_id,
                "title": version.content.get("title") or {},
                "version": version.label,
                "left_out": chosen.left_out,
                "left_out_other": chosen.left_out_other,
                "model_left_out": chosen.model_left_out,
            }
            for chosen, version in started
        }
        analyses = list(
            await db.scalars(
                select(Analysis)
                .where(Analysis.owner == sub)
                .options(undefer(Analysis.rows))
                .order_by(Analysis.created_at)
            )
        )
        mail_accounts = list(
            await db.scalars(
                select(MailAccount).where(MailAccount.owner == sub).order_by(MailAccount.created_at)
            )
        )
    tools = await _tools(sessionmaker, sub)
    own_presets = await _own_presets(sessionmaker, sub)
    settings = await preferences.load(sessionmaker, sub)
    start_page = await dashboard.load(sessionmaker, sub)
    analysis_of = {a.conversation_id: a.id for a in analyses}
    message_index = {m.id: n for c in conversations for n, m in enumerate(c.messages)}
    files = await _files(sessionmaker, sub, message_index)
    person_projects = await _projects(sessionmaker, sub)
    of_projects = await _project_files(sessionmaker, sub)
    traces = await _traces(sessionmaker, sub)
    document: dict[str, Any] = {
        "format": EXPORT_FORMAT,
        "exported_at": datetime.now(UTC).isoformat(),
        "person": dict(person),
        "settings": settings.model_dump(),
        # null: the default start page.
        "dashboard": start_page.model_dump() if start_page is not None else None,
        "conversations": [
            {
                "id": c.id,
                "title": c.title,
                "model": c.model,
                "analysis_id": analysis_of.get(c.id),
                # The highest data class its model requests carried; null before the first.
                "data_class": classes.get(c.id),
                # The preset it was started with, as it was then; null without one.
                "preset": presets.get(c.id),
                # Tool servers are chosen for each of its questions.
                "auto_tools": c.tools_auto,
                # false: held without the memory of the platform.
                "memory": not c.without_memory,
                "created_at": as_utc(c.created_at).isoformat(),
                "updated_at": as_utc(c.updated_at).isoformat(),
                "messages": [
                    {
                        "role": m.role,
                        "content": m.content,
                        "reasoning": m.reasoning,
                        "status": m.status,
                        "model": m.model,
                        "created_at": as_utc(m.created_at).isoformat(),
                        "edited_at": _at(m.edited_at),
                        **_tool_servers(m.tool_picks or []),
                        **({"rating": m.rating} if m.rating else {}),
                    }
                    for m in c.messages
                ],
                **({"traces": traces[c.id]} if c.id in traces else {}),
                **({"debug_excluded": True} if c.debug_excluded else {}),
            }
            for c in conversations
        ],
        "analyses": [
            {
                "id": a.id,
                "title": a.title,
                "conversation_id": a.conversation_id,
                "source": {"kind": a.source_kind, "name": a.source_name, **a.source_info},
                "columns": [c["name"] for c in a.columns],
                "rows": a.rows,
                "view": a.view,
                "created_at": as_utc(a.created_at).isoformat(),
            }
            for a in analyses
        ],
        # Servers and names only: passwords and tokens are never exported.
        "mail_accounts": [
            {
                "id": m.id,
                "kind": m.kind,
                "label": m.label,
                "address": m.address,
                "sender_name": m.sender_name,
                "settings": m.settings,
                "created_at": as_utc(m.created_at).isoformat(),
            }
            for m in mail_accounts
        ],
        **tools,
        "presets": own_presets,
        "projects": person_projects,
        **await _debug(sessionmaker, sub),
    }
    return document, files, of_projects


async def _traces(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> dict[str, list[str]]:
    """The ids of the traces of each conversation that has some."""
    async with sessionmaker() as db:
        rows = await db.execute(
            select(Conversation.id, ConversationTrace.trace_id)
            .join(ConversationTrace, ConversationTrace.conversation_id == Conversation.id)
            .where(Conversation.owner == sub)
            .order_by(ConversationTrace.trace_id)
        )
        found: dict[str, list[str]] = {}
        for conversation_id, trace_id in rows:
            found.setdefault(conversation_id, []).append(trace_id)
    return found


async def _debug(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> dict[str, Any]:
    """Debug the person switched on for their own conversations, and what they did themselves about
    debug of all. Nothing of it says what somebody else did, nor that somebody did. Without any the
    export has neither field."""
    async with sessionmaker() as db:
        own = [
            {
                "conversation_id": row.conversation_id,
                "number": row.number,
                "started_at": as_utc(row.started_at).isoformat(),
                "expires_at": datetime.fromtimestamp(row.expires_at, UTC).isoformat(),
                "ended_at": _at(row.ended_at),
            }
            for row in await db.scalars(
                select(TraceDebugOwn)
                .where(TraceDebugOwn.owner == sub)
                .order_by(TraceDebugOwn.started_at, TraceDebugOwn.id)
            )
        ]
        central: list[dict[str, Any]] = []
        for row in await db.scalars(
            select(TraceDebugCentral)
            .where(
                or_(
                    TraceDebugCentral.requested_by == sub,
                    TraceDebugCentral.approved_by == sub,
                    TraceDebugCentral.ended_by == sub,
                )
            )
            .order_by(TraceDebugCentral.requested_at, TraceDebugCentral.id)
        ):
            if row.requested_by == sub:
                central.append(
                    {"role": "requested", "at": _at(row.requested_at), "reason": row.reason}
                )
            if row.approved_by == sub:
                central.append({"role": "released", "at": _at(row.approved_at)})
            if row.ended_by == sub:
                central.append({"role": "ended", "at": _at(row.ended_at)})
    return {
        **({"debug": own} if own else {}),
        **({"debug_of_all": central} if central else {}),
    }


async def _own_presets(
    sessionmaker: async_sessionmaker[AsyncSession], sub: str
) -> list[dict[str, Any]]:
    """The presets private to the person with every version held: the current one and those a
    conversation was started with."""
    async with sessionmaker() as db:
        presets = list(
            await db.scalars(
                select(Preset).where(Preset.owner == sub).order_by(Preset.created_at, Preset.id)
            )
        )
        versions = list(
            await db.scalars(
                select(PresetVersion)
                .join(Preset, Preset.id == PresetVersion.preset_id)
                .where(Preset.owner == sub)
                .order_by(PresetVersion.number)
            )
        )
    return [
        {
            "id": preset.id,
            "created_at": as_utc(preset.created_at).isoformat(),
            "updated_at": as_utc(preset.updated_at).isoformat(),
            "versions": [
                {
                    "version": v.label,
                    "current": v.id == preset.current_version_id,
                    "title": v.content.get("title") or {},
                    "description": v.content.get("description") or {},
                    "instructions": v.content.get("instructions") or {},
                    "tools": v.content.get("tools") or [],
                    "model": v.content.get("model"),
                    "examples": v.content.get("examples") or {},
                    "created_at": as_utc(v.created_at).isoformat(),
                }
                for v in versions
                if v.preset_id == preset.id
            ],
        }
        for preset in presets
    ]


async def _files(
    sessionmaker: async_sessionmaker[AsyncSession], sub: str, message_index: Mapping[str, int]
) -> list[tuple[dict[str, Any], int]]:
    """The entries of the files of the person's conversations, without content and text."""
    async with sessionmaker() as db:
        rows = await db.scalars(
            select(MessageFile)
            .join(Conversation, Conversation.id == MessageFile.conversation_id)
            .where(Conversation.owner == sub)
            .order_by(MessageFile.created_at, MessageFile.position)
        )
        return [
            (
                {
                    "id": f.id,
                    "conversation_id": f.conversation_id,
                    "message": message_index.get(f.message_id or ""),
                    "name": f.name,
                    "media_type": f.media_type,
                    "size": f.size,
                    "pages": f.pages,
                    "truncated": f.truncated,
                    "text": None,
                    "content": None,
                    "created_at": as_utc(f.created_at).isoformat(),
                },
                f.text_chars,
            )
            for f in rows
        ]


async def _projects(
    sessionmaker: async_sessionmaker[AsyncSession], sub: str
) -> list[dict[str, Any]]:
    """The person's projects with the conversations that belong to them; their files stand in
    `project_files`."""
    async with sessionmaker() as db:
        projects = list(
            await db.scalars(
                select(Project).where(Project.owner == sub).order_by(Project.created_at, Project.id)
            )
        )
        memberships = (
            await db.execute(
                select(ConversationProject.project_id, ConversationProject.conversation_id)
                .join(Project, Project.id == ConversationProject.project_id)
                .where(Project.owner == sub)
                .order_by(ConversationProject.conversation_id)
            )
        ).all()
    return [
        {
            "id": project.id,
            "name": project.name,
            "instructions": project.instructions,
            "conversations": [c for p, c in memberships if p == project.id],
            "created_at": as_utc(project.created_at).isoformat(),
            "updated_at": as_utc(project.updated_at).isoformat(),
        }
        for project in projects
    ]


async def _project_files(
    sessionmaker: async_sessionmaker[AsyncSession], sub: str
) -> list[tuple[dict[str, Any], int]]:
    """The entries of the files of the person's projects, without content and text."""
    async with sessionmaker() as db:
        rows = await db.scalars(
            select(ProjectFile)
            .join(Project, Project.id == ProjectFile.project_id)
            .where(Project.owner == sub)
            .order_by(ProjectFile.created_at, ProjectFile.id)
        )
        return [
            (
                {
                    "id": f.id,
                    "project_id": f.project_id,
                    "name": f.name,
                    "media_type": f.media_type,
                    "size": f.size,
                    "pages": f.pages,
                    "truncated": f.truncated,
                    "text": None,
                    "content": None,
                    "created_at": as_utc(f.created_at).isoformat(),
                },
                f.text_chars,
            )
            for f in rows
        ]


async def _tool_files(
    sessionmaker: async_sessionmaker[AsyncSession], sub: str
) -> list[dict[str, Any]]:
    """The entries of the files tool calls produced in the person's conversations, without
    content."""
    async with sessionmaker() as db:
        rows = await db.scalars(
            select(MessageToolFile)
            .join(Conversation, Conversation.id == MessageToolFile.conversation_id)
            .where(Conversation.owner == sub)
            .order_by(MessageToolFile.created_at, MessageToolFile.position)
        )
        return [
            {
                "id": f.id,
                "conversation_id": f.conversation_id,
                "name": f.name,
                "media_type": f.media_type,
                "size": f.size,
                "content": None,
                "created_at": as_utc(f.created_at).isoformat(),
            }
            for f in rows
        ]


def _size(value: object) -> int:
    """An upper bound of `value` in JSON: escaped to ASCII, as the command line writes it,
    which is never shorter than UTF-8."""
    return len(json.dumps(value, separators=(",", ":")))


async def _fill(
    sessionmaker: async_sessionmaker[AsyncSession],
    model: type[MessageFile | ProjectFile | MessageToolFile],
    entry: dict[str, Any],
    text_chars: int,
    room: int | None,
) -> int | None:
    """Puts content and text of a file (a produced file has no text) into its entry, each if it
    fits into `room` bytes
    (None: there is no limit); returns what is left of the room."""
    async with sessionmaker() as db:
        row = model.id == entry["id"]
        # Checked before it is read: base64 takes 4 bytes for 3.
        if room is None or 4 * ((entry["size"] + 2) // 3) <= room:
            data = await db.scalar(select(model.data).where(row))
            if data is not None:
                entry["content"] = base64.b64encode(data).decode("ascii")
                room = None if room is None else room - len(entry["content"])
        # A character takes at least one byte.
        if not issubclass(model, MessageToolFile) and (room is None or text_chars <= room):
            text = await db.scalar(select(model.text).where(row))
            if text is not None and (room is None or _size(text) <= room):
                entry["text"] = text
                room = None if room is None else room - _size(text)
    if entry["content"] is not None and entry.get("text", "") is not None:
        entry.pop("left_out", None)
    return room


def _tool_servers(picks: list[dict[str, Any]]) -> dict[str, Any]:
    """The tool servers of an answer: the chosen ones and, only where there are any, the notes
    on those the knowledge map did not let through."""
    notes = [{k: p[k] for k in ("title", "reason", "count") if k in p} for p in picks if is_note(p)]
    chosen = {"tool_picks": [p["title"] for p in picks if not is_note(p)]}
    return {**chosen, "tools_not_offered": notes} if notes else chosen


def _at(value: datetime | None) -> str | None:
    return as_utc(value).isoformat() if value is not None else None


async def _tools(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> dict[str, Any]:
    """Tool calls with their arguments and results, sign-ins to tools (never secrets), the choice
    of tools and access requests (never who decided) of the person."""
    async with sessionmaker() as db:
        calls = (
            await db.execute(
                select(MessageTool, Message.conversation_id)
                .join(Message, MessageTool.message_id == Message.id)
                .join(Conversation, Message.conversation_id == Conversation.id)
                .where(Conversation.owner == sub)
                .options(undefer(MessageTool.result))
                .order_by(MessageTool.created_at, MessageTool.position)
            )
        ).all()
        sign_ins = list(
            await db.scalars(
                select(McpCredential)
                .where(McpCredential.sub == sub)
                .order_by(McpCredential.connected_at)
            )
        )
        defaults = list(
            await db.scalars(select(McpPersonDefault).where(McpPersonDefault.sub == sub))
        )
        chosen = list(
            await db.scalars(
                select(ConversationServer)
                .join(Conversation, ConversationServer.conversation_id == Conversation.id)
                .where(Conversation.owner == sub)
                .order_by(ConversationServer.conversation_id, ConversationServer.server_id)
            )
        )
        requests = list(
            await db.scalars(
                select(McpAccessRequest)
                .where(McpAccessRequest.sub == sub)
                .order_by(McpAccessRequest.created_at)
            )
        )
        grants = list(
            await db.scalars(
                select(McpAccessGrant)
                .where(McpAccessGrant.sub == sub)
                .order_by(McpAccessGrant.granted_at)
            )
        )
        server_ids: set[str] = set()
        for rows in (sign_ins, defaults, chosen, requests, grants):
            server_ids.update(row.server_id for row in rows)
        titles = {
            server.id: server.title
            for server in await db.scalars(select(McpServer).where(McpServer.id.in_(server_ids)))
        }
    return {
        "tool_calls": [
            {
                "conversation_id": conversation_id,
                "server_id": call.server_id,
                "server": call.server_title,
                "tool": call.tool,
                "tool_title": call.tool_title,
                "access": call.access,
                "status": call.status,
                "arguments": call.arguments,
                # null: no text of the tool is kept for the call.
                "result": call.result,
                "created_at": as_utc(call.created_at).isoformat(),
            }
            for call, conversation_id in calls
        ],
        "tool_sign_ins": [
            {
                "server_id": c.server_id,
                "server": titles.get(c.server_id, ""),
                "kind": c.kind,
                "account": c.account,
                "scopes": c.scopes.split(),
                "connected_at": as_utc(c.connected_at).isoformat(),
                "last_used_at": _at(c.last_used_at),
            }
            for c in sign_ins
        ],
        "tool_choices": {
            "defaults": [
                {"server_id": d.server_id, "server": titles.get(d.server_id, ""), "on": d.on}
                for d in sorted(defaults, key=lambda d: (titles.get(d.server_id, ""), d.server_id))
            ],
            "conversations": [
                {
                    "conversation_id": c.conversation_id,
                    "server_id": c.server_id,
                    "server": titles.get(c.server_id, ""),
                    "tools": c.tools,
                }
                for c in chosen
            ],
        },
        "tool_access": {
            "requests": [
                {
                    "server_id": r.server_id,
                    "server": titles.get(r.server_id, ""),
                    "name": r.name,
                    "reason": r.reason,
                    "state": r.state,
                    "created_at": as_utc(r.created_at).isoformat(),
                    "decided_at": _at(r.decided_at),
                }
                for r in requests
            ],
            "grants": [
                {
                    "server_id": g.server_id,
                    "server": titles.get(g.server_id, ""),
                    "granted_at": as_utc(g.granted_at).isoformat(),
                }
                for g in grants
            ],
        },
    }


async def erase(db: AsyncSession, category: str, sub: str) -> tuple[int, list[str]]:
    """Delete one category of the person in the open transaction; return the number deleted and
    the ids of removed mail accounts."""
    erased = await erase_category(db, category, sub)
    return erased.counts.get(category, 0), erased.mail_account_ids
