"""Conversations of the signed-in person and the streamed steps in them."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from functools import partial
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from papaia_kit.authz import Effect
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, selectinload
from sqlalchemy.sql.elements import ColumnElement

from work_bff import paging, preferences, projects, ratings, search, trace_debug
from work_bff.api.analyses import analysis_context
from work_bff.api.mail import mail_context, mail_hint
from work_bff.api.mcp import checked_selection
from work_bff.api.mcp_schemas import ActionDecision
from work_bff.api.preset_schemas import ConversationPresetOut
from work_bff.api.presets import start_from
from work_bff.api.schemas import (
    ConversationCreate,
    ConversationDetail,
    ConversationList,
    ConversationPatch,
    ConversationSearch,
    ConversationSummary,
    DeletedCount,
    FileNote,
    FileOut,
    MailView,
    MessageEdit,
    MessageOut,
    MessageRating,
    MessageSend,
    MessageToolOut,
    ProjectRef,
    Regenerate,
    SearchHit,
    SearchResults,
    SnippetPart,
    ToolPick,
)
from work_bff.audit import operation_event
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.sessions import Principal
from work_bff.config import Settings
from work_bff.db import (
    Conversation,
    ConversationPreset,
    ConversationProject,
    McpServer,
    Message,
    MessageFile,
    MessageTool,
    MessageToolFile,
    PendingAction,
    Preset,
    Project,
    ProjectFile,
    as_utc,
    listed_filter,
    utcnow,
)
from work_bff.engine import attachments
from work_bff.engine.classes import of_conversation, route_classes, takes
from work_bff.engine.llm import LLMError
from work_bff.engine.prompts import Classes, preset_section, system_prompt
from work_bff.engine.turns import (
    Edit,
    PreparedTurn,
    TurnError,
    check_edit,
    message_error,
    own_questions,
    prepare_resume,
    prepare_turn,
    stream_turn,
    tool_dict,
)
from work_bff.erasure import journaled
from work_bff.erasure.applied import store_applied
from work_bff.erasure.person import OWN_CONVERSATIONS, category_ref, message_ref, object_ref
from work_bff.errors import Path, Source, WorkError
from work_bff.files.extract import FileRefused
from work_bff.files.index import FileSearch
from work_bff.frame.preferences import Preferences
from work_bff.frame.texts import frame_texts
from work_bff.guard import Acting, require_effect, require_model, require_route_class
from work_bff.mcp import builtin, choice, directory, knowledge, knowledge_map, sandbox, websearch
from work_bff.mcp.audit import ToolAudit
from work_bff.mcp.knowledge_map import MapGate, is_note
from work_bff.mcp.sandbox import SandboxSession
from work_bff.mcp.service import Offered
from work_bff.mcp.toolbox import McpToolBox, offered_tools
from work_bff.presets import offer
from work_bff.presets.model import localized
from work_bff.retention import delete_after
from work_bff.state import AppState, get_state
from work_bff.trace_content import INSTRUCTIONS, PERSONAL, combined

router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])
State = Annotated[AppState, Depends(get_state)]

_SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    # nginx would otherwise buffer the stream.
    "X-Accel-Buffering": "no",
}


def _summary(conversation: Conversation, retention_days: int) -> ConversationSummary:
    return ConversationSummary(
        id=conversation.id,
        title=conversation.title,
        model=conversation.model,
        created_at=as_utc(conversation.created_at),
        updated_at=as_utc(conversation.updated_at),
        delete_after=delete_after(retention_days, conversation.updated_at),
    )


async def _owned(state: AppState, principal: Principal, conversation_id: str) -> Conversation:
    async with state.db.sessionmaker() as db:
        conversation = await db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.owner == principal.sub
            )
        )
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return conversation


async def _resolve_model(
    state: AppState, requested: str | None, current: str | None, personal: str | None = None
) -> str:
    """The requested model, else the conversation's, the person's default, the organisation's.

    A stored choice can name a model the workplace no longer offers, `papaia-structured` once it
    is off the key. The client repeats it with its requests, where it counts as no request; any
    other model that is not offered is refused."""
    try:
        models = await state.llm.models()
        default = await state.llm.default_model()
    except LLMError as exc:
        raise WorkError.of(Source.LLM, exc.code, Path.MODEL_LIST, detail=exc.detail) from exc
    if requested:
        if requested in models:
            return requested
        if requested not in (current, personal):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="model_not_allowed")
    if current and current in models:
        return current
    if personal and personal in models:
        return personal
    if default is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="no_model")
    return default


async def conversation_class(
    state: AppState, conversation_id: str, *, with_files: bool = False
) -> str:
    """The data class of the conversation: of its next model request and for the tool servers
    it offers. What a person types, its files, the mail for the conversation beside a mailbox,
    and the class it already holds (`engine/classes.py`). `with_files`: the request brings
    files the conversation does not hold yet."""
    async with state.db.sessionmaker() as db:
        return await of_conversation(db, conversation_id, state.settings, with_files=with_files)


@router.get("", response_model=ConversationList)
async def list_conversations(
    principal: CurrentPrincipal,
    state: State,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    page_token: Annotated[str | None, Query(max_length=paging.TOKEN_MAX)] = None,
    sort: Literal["updated", "title"] = "updated",
    order: Literal["asc", "desc"] = "desc",
) -> ConversationList:
    """A page of the person's conversations, by default newest first; `page_token` is the
    `next_page_token` of the page before, taken with the same `sort` and `order`. Under
    `sort=title` it names only the last row, whose title is read again; 422 once that row is
    gone or has changed since (a new title would move the place the list goes on from), and the
    list is read from its start."""
    by_time = sort == "updated"
    down = order == "desc"
    kind = f"{sort}:{order}"
    after = paging.decode(kind, page_token) if page_token else None
    async with state.db.sessionmaker() as db:
        key: ColumnElement[Any] | InstrumentedAttribute[Any] = Conversation.updated_at
        if not by_time:
            key = _title_key(db.get_bind().dialect.name)
        statement = select(Conversation).where(*listed_filter(principal.sub))
        if after is not None:
            value: Any = after.at
            if not by_time:
                last_seen = (
                    await db.execute(
                        select(key, Conversation.updated_at).where(
                            Conversation.id == after.id, Conversation.owner == principal.sub
                        )
                    )
                ).first()
                if last_seen is None or as_utc(last_seen[1]) != after.at:
                    raise paging.bad_page_token()
                value = last_seen[0]
            statement = statement.where(
                paging.after(key, Conversation.id, value, after.id, descending=down)
            )
        statement = statement.order_by(
            key.desc() if down else key.asc(),
            Conversation.id.desc() if down else Conversation.id.asc(),
        )
        rows = list(await db.scalars(statement.limit(limit + 1)))
    following = None
    if len(rows) > limit:
        last = rows[limit - 1]
        following = paging.encode(kind, paging.Position(last.id, as_utc(last.updated_at)))
    days = state.settings.retention_days
    return ConversationList(
        items=[_summary(c, days) for c in rows[:limit]], next_page_token=following
    )


def _title_key(dialect: str) -> ColumnElement[str]:
    """The order by name. The database of the module orders by code point, which puts "Äpfel"
    behind "Zucker"; PostgreSQL's ICU root order does not."""
    if dialect == "postgresql":
        return Conversation.title.collate("und-x-icu")
    return func.lower(Conversation.title)


@router.post("/search", response_model=SearchResults)
async def search_conversations(
    body: ConversationSearch, principal: CurrentPrincipal, state: State
) -> SearchResults:
    """Search over the titles and messages of the own conversations (`work_bff.search`). A POST
    although it reads: the terms must not stand in the address. No audit row: nothing changes."""
    after = None
    if body.page_token:
        after = paging.decode("search", body.page_token)
    async with state.db.sessionmaker() as db:
        hits, following = await search.search(
            db, principal.sub, body.query, limit=body.limit, after=after
        )
    return SearchResults(
        items=[
            SearchHit(
                **_summary(hit.conversation, state.settings.retention_days).model_dump(),
                message_id=hit.message_id,
                role=hit.role,
                snippet=[SnippetPart(text=p.text, match=p.match) for p in hit.snippet],
            )
            for hit in hits
        ],
        next_page_token=None if following is None else paging.encode("search", following),
    )


@router.get("/{conversation_id}/export")
async def export_conversation(
    conversation_id: str,
    request: Request,
    principal: CurrentPrincipal,
    state: State,
    preferences: Preferences,
) -> Response:
    """The conversation as plain text, as a download (header action "Als Text exportieren")."""
    async with state.db.sessionmaker() as db:
        conversation = await db.scalar(
            select(Conversation)
            .where(Conversation.id == conversation_id, Conversation.owner == principal.sub)
            .options(selectinload(Conversation.messages))
        )
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    searches = await _searches(state, [m.id for m in conversation.messages])
    async with state.db.sessionmaker() as db:
        files = await _files(db, [m.id for m in conversation.messages])
    current = await preferences.current(
        principal, accept_language=request.headers.get("accept-language")
    )
    texts = frame_texts(current.lang)
    title = conversation.title.strip() or texts["conversation.untitled"]
    lines = [title, ""]
    for message in conversation.messages:
        searched = searches.get(message.id, [])
        if not message.content.strip() and not searched:
            continue
        who = texts["export.user"] if message.role == "user" else state.settings.partner_name
        lines.append(f"{who}:")
        if message.content.strip():
            lines.append(message.content.strip())
        if message.id in files:
            names = ", ".join(f.name for f in files[message.id])
            lines.append(f"{texts['export.files']} {names}")
        # What left the installation and what the answer rests on.
        lines += [f"{texts['export.searched']} {query}" for query, _ in searched if query]
        found = [source for _, sources in searched for source in sources]
        pages = {s["url"]: s["title"] for s in found if s.get("kind") != "document"}
        documents = knowledge.joined([s for s in found if s.get("kind") == "document"])
        if pages or documents:
            lines.append(texts["export.sources"])
            lines += [f"- {title}: {url}" for url, title in pages.items()]
            lines += [_document_line(document, texts) for document in documents]
        lines.append("")
    # The name of the file: the title in UTF-8 (RFC 6266), a fixed ASCII name before it.
    name = quote(f"{title[:80]}.txt", safe="")
    disposition = f"attachment; filename=\"conversation.txt\"; filename*=UTF-8''{name}"
    return Response(
        "\n".join(lines),
        media_type="text/plain",
        headers={"Content-Disposition": disposition, "Cache-Control": "no-store"},
    )


def _document_line(document: dict[str, Any], texts: Mapping[str, str]) -> str:
    """A document in the text export: its name with the pages, its collection and what the
    answer cites it by."""
    line = f"- {document['title']}"
    if document["pages"]:
        spans = [str(a) if a == b else f"{a}-{b}" for a, b in document["pages"]]
        single = len(document["pages"]) == 1
        line += f", {texts['export.page' if single else 'export.pages']} {', '.join(spans)}"
    where = texts["export.personal"] if document["personal"] else document["collection"]
    if where:
        line += f" ({where})"
    if document["url"]:
        line += f": {document['url']}"
    return f"{line} [{document['ref']}]"


async def _searches(
    state: AppState, message_ids: list[str]
) -> dict[str, list[tuple[str, list[dict[str, Any]]]]]:
    """The searches of these messages: by message the terms sent to the web search (empty for
    the knowledge search, whose terms stay in the installation) and the sources."""
    if not message_ids:
        return {}
    async with state.db.sessionmaker() as db:
        rows = list(
            await db.scalars(
                select(MessageTool)
                .where(MessageTool.message_id.in_(message_ids))
                .order_by(MessageTool.position)
            )
        )
        found = await _sources(db, rows, state.settings)
    searches: dict[str, list[tuple[str, list[dict[str, Any]]]]] = {}
    for row in rows:
        query = ""
        if websearch.is_search_call(row.call_name, state.settings.web_search_server):
            query = " ".join(str((row.arguments or {}).get("query") or "").split())
        if query or found.get(row.id):
            searches.setdefault(row.message_id, []).append((query, found[row.id]))
    return searches


@router.delete("", response_model=DeletedCount)
async def delete_all_conversations(principal: CurrentPrincipal, state: State) -> DeletedCount:
    """All conversations of the person; analyses and their conversations stay."""
    acting = await require_effect(state, principal, "delete_all_conversations", Effect.DELETE)
    journal_seq = None
    async with state.db.sessionmaker() as db:
        found = await db.scalar(
            select(Conversation.id)
            .where(Conversation.owner == principal.sub, OWN_CONVERSATIONS)
            .limit(1)
        )
    if found is not None:
        journal_seq = await journaled(
            state.erasure,
            category_ref("conversations", datetime.now(UTC)),
            principal.sub,
            correlation_id=acting.request.correlation_id,
        )
    async with state.db.sessionmaker() as db, db.begin():
        result = await db.execute(
            delete(Conversation).where(Conversation.owner == principal.sub, OWN_CONVERSATIONS)
        )
        deleted = int(getattr(result, "rowcount", 0) or 0)
        await store_applied(db, journal_seq)
        await state.audit.record(
            db, operation_event(acting.principal, acting.request, detail={"count": deleted})
        )
    await trace_debug.drop_deleted(state)
    return DeletedCount(deleted=deleted)


@router.post("", response_model=ConversationSummary, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    body: ConversationCreate, principal: CurrentPrincipal, state: State
) -> ConversationSummary:
    start = None
    if body.preset is not None:
        start = await start_from(
            state,
            principal,
            body.preset,
            own_model=body.model is not None,
            own_tools=body.servers is not None,
        )
    model = None
    if body.model:
        # The start page names the person's default model, also one no longer offered.
        personal = await preferences.load(state.db.sessionmaker, principal.sub)
        model = await _resolve_model(state, body.model, None, personal.default_model)
    if start is not None and model is None:
        model = start.model
    chosen = None
    if state.mcp is not None and body.servers is not None:
        # Chosen on the start page before the conversation existed; checked before it is stored.
        chosen = await checked_selection(state, principal, body.servers)
    elif start is not None:
        # The preset decides, also where it names no server: none is switched on then.
        chosen = start.tools.selection
    # A preset's tool selection and servers the person chose take precedence over the choice.
    auto = body.auto_tools
    if auto is None and body.servers is None:
        auto = (await preferences.load(state.db.sessionmaker, principal.sub)).auto_tools
    conversation = Conversation(
        owner=principal.sub,
        title=body.title.strip(),
        model=model,
        tools_auto=bool(auto)
        and start is None
        and state.mcp is not None
        and state.settings.tool_choice == "on",
        tools_own=body.servers is not None or start is not None,
        without_memory=not body.memory,
    )
    async with state.db.sessionmaker() as db, db.begin():
        db.add(conversation)
        if body.project is not None:
            # Held, so that the project is not deleted before the chat is in it.
            found = await db.scalar(
                select(Project.id)
                .where(Project.id == body.project, Project.owner == principal.sub)
                .with_for_update()
            )
            if found is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
            await db.flush()
            db.add(ConversationProject(conversation_id=conversation.id, project_id=found))
        if start is not None:
            await db.flush()
            if start.own:
                # Its owner may have changed or deleted it since it was read; the lock makes
                # that wait until the conversation holds its version.
                current = await db.scalar(
                    select(Preset.current_version_id)
                    .where(Preset.id == start.preset_id)
                    .with_for_update()
                )
                if current != start.version_id:
                    raise HTTPException(status.HTTP_409_CONFLICT, detail="preset_changed")
            db.add(
                ConversationPreset(
                    conversation_id=conversation.id,
                    preset_id=start.preset_id,
                    version_id=start.version_id,
                    left_out=start.tools.left_out,
                    left_out_other=start.tools.left_out_other,
                    model_left_out=start.model_left_out,
                )
            )
    if state.mcp is not None:
        if chosen is not None:
            await state.mcp.set_selection(conversation.id, chosen)
        else:
            # A new conversation starts with the servers on by default (concept W2 §10.2).
            await state.mcp.apply_defaults(conversation.id, principal)
    return _summary(conversation, state.settings.retention_days)


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: str, principal: CurrentPrincipal, state: State
) -> ConversationDetail:
    async with state.db.sessionmaker() as db:
        conversation = await db.scalar(
            select(Conversation)
            .where(Conversation.id == conversation_id, Conversation.owner == principal.sub)
            .options(selectinload(Conversation.messages))
        )
        if conversation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
        summary = _summary(conversation, state.settings.retention_days)
        ids = [m.id for m in conversation.messages]
        tools = await _tool_lines(db, ids, state.settings)
        files = await _files(db, ids)
        rateable = await ratings.rateable(db, state, conversation_id)
        messages = []
        for m in conversation.messages:
            error, error_class = message_error(m)
            messages.append(
                MessageOut(
                    id=m.id,
                    role=m.role,  # type: ignore[arg-type]  # stored values are user|assistant
                    content=m.content,
                    reasoning=m.reasoning,
                    status=m.status,
                    error=error,
                    error_class=error_class,
                    model=m.model,
                    created_at=as_utc(m.created_at),
                    tools=tools.get(m.id, []),
                    files=[
                        FileOut.model_validate(attachments.file_dict(f))
                        for f in files.get(m.id, [])
                    ],
                    file_notes=[FileNote.model_validate(n) for n in m.file_notes or []],
                    tool_picks=[ToolPick.model_validate(p) for p in m.tool_picks or []],
                    rateable=m.id in rateable,
                    # Stored values are up|down.
                    rating=m.rating if m.id in rateable else None,  # type: ignore[arg-type]
                )
            )
        preset = await offer.kept(db, conversation_id)
        project = await projects.of_chat(db, conversation_id, principal.sub)
    return ConversationDetail(
        **summary.model_dump(),
        messages=messages,
        data_class=await conversation_class(state, conversation_id),
        preset=_preset_out(preset, own_presets=state.settings.own_presets),
        memory=not conversation.without_memory,
        project=None if project is None else ProjectRef(id=project.id, name=project.name),
    )


def _preset_out(kept: offer.Kept | None, *, own_presets: bool) -> ConversationPresetOut | None:
    if kept is None:
        return None
    return ConversationPresetOut(
        id=kept.chosen.preset_id,
        title=kept.content.title,
        version=kept.label,
        left_out=kept.chosen.left_out,
        left_out_other=kept.chosen.left_out_other,
        model_left_out=kept.chosen.model_left_out,
        own=kept.own,
        off=kept.own and not own_presets,
    )


async def _knowledge_lines(db: AsyncSession, rows: list[MessageTool], entry: str) -> set[str]:
    """The tool lines among `rows` that are knowledge searches (`mcp/knowledge.py`)."""
    asked = {r.id: r.server_id for r in rows if r.server_id and r.tool in knowledge.TOOLS}
    if not entry or not asked:
        return set()
    servers = await db.scalars(select(McpServer).where(McpServer.id.in_(set(asked.values()))))
    known = {s.id for s in servers if knowledge.is_knowledge(s, entry)}
    return {line for line, server_id in asked.items() if server_id in known}


async def _files(db: AsyncSession, message_ids: list[str]) -> dict[str, list[MessageFile]]:
    """The files of these messages, by message, in their order."""
    rows = await db.scalars(
        select(MessageFile)
        .where(MessageFile.message_id.in_(message_ids))
        .order_by(MessageFile.position)
    )
    files: dict[str, list[MessageFile]] = {}
    for row in rows:
        files.setdefault(str(row.message_id), []).append(row)
    return files


async def _sources(
    db: AsyncSession, rows: list[MessageTool], settings: Settings
) -> dict[str, list[dict[str, Any]]]:
    """The sources of the web, knowledge and file searches among `rows`, by tool line. Their
    results alone are read."""
    documents = await _knowledge_lines(db, rows, settings.knowledge_server)
    documents |= {r.id for r in rows if r.server_id == builtin.FILES_ID}
    found: dict[str, list[dict[str, Any]]] = {
        r.id: []
        for r in rows
        if r.id in documents or websearch.is_search_call(r.call_name, settings.web_search_server)
    }
    done = [r.id for r in rows if r.id in found and r.status == "done"]
    if done:
        query = select(MessageTool.id, MessageTool.result).where(MessageTool.id.in_(done))
        for row_id, result in await db.execute(query):
            read = knowledge.sources if row_id in documents else websearch.sources
            found[row_id] = read(result)
    return found


async def _calculations(db: AsyncSession, rows: list[MessageTool]) -> dict[str, dict[str, Any]]:
    """The answers of the calculation tools among `rows`, by tool line."""
    lines = [r.id for r in rows if r.server_id == builtin.SERVER_ID]
    found: dict[str, dict[str, Any]] = {}
    if lines:
        query = select(MessageTool.id, MessageTool.result).where(MessageTool.id.in_(lines))
        for row_id, result in await db.execute(query):
            answer = json.loads(result) if result else None
            if isinstance(answer, dict):
                found[row_id] = answer
    return found


async def _sandbox_views(
    db: AsyncSession, rows: list[MessageTool], entry: str
) -> dict[str, dict[str, Any]]:
    """Output, files and differences of the calls in the sandbox among `rows`, by tool line."""
    lines = {r.id: r for r in rows if sandbox.is_sandbox_call(r.call_name, entry)}
    if not lines:
        return {}
    query = select(MessageTool.id, MessageTool.result).where(MessageTool.id.in_(lines))
    results = {row_id: result for row_id, result in await db.execute(query)}
    files: dict[str, list[dict[str, Any]]] = {}
    made = await db.execute(
        select(
            MessageToolFile.message_tool_id,
            MessageToolFile.id,
            MessageToolFile.name,
            MessageToolFile.media_type,
            MessageToolFile.size,
        )
        .where(MessageToolFile.message_tool_id.in_(lines))
        .order_by(MessageToolFile.position)
    )
    for line_id, file_id, name, media_type, size in made:
        files.setdefault(line_id, []).append(sandbox.listed(file_id, name, media_type, size))
    return {
        row_id: sandbox.display(
            str(row.call_name).rsplit("__", 1)[-1], results.get(row_id), files.get(row_id, [])
        )
        for row_id, row in lines.items()
        if row.status == "done"
    }


async def _tool_lines(
    db: AsyncSession, message_ids: list[str], settings: Settings
) -> dict[str, list[MessageToolOut]]:
    if not message_ids:
        return {}
    rows = list(
        await db.scalars(
            select(MessageTool)
            .where(MessageTool.message_id.in_(message_ids))
            .order_by(MessageTool.position)
        )
    )
    actions = {
        a.message_tool_id: a.id
        for a in await db.scalars(
            select(PendingAction).where(PendingAction.message_tool_id.in_([r.id for r in rows]))
        )
    }
    sources = await _sources(db, rows, settings)
    results = await _calculations(db, rows)
    views = await _sandbox_views(db, rows, settings.sandbox_server)
    lines: dict[str, list[MessageToolOut]] = {}
    for row in rows:
        lines.setdefault(row.message_id, []).append(
            MessageToolOut(
                **tool_dict(
                    row,
                    actions.get(row.id),
                    sources.get(row.id),
                    results.get(row.id),
                    views.get(row.id),
                )
            )
        )
    return lines


@router.patch("/{conversation_id}", response_model=ConversationSummary)
async def patch_conversation(
    conversation_id: str, body: ConversationPatch, principal: CurrentPrincipal, state: State
) -> ConversationSummary:
    model = await _resolve_model(state, body.model, None) if body.model else None
    async with state.db.sessionmaker() as db, db.begin():
        conversation = await db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.owner == principal.sub
            )
        )
        if conversation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
        if body.title is not None:
            conversation.title = body.title.strip()
        if model is not None:
            conversation.model = model
        if body.memory is not None:
            conversation.without_memory = not body.memory
        conversation.updated_at = utcnow()
    return _summary(conversation, state.settings.retention_days)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: str, principal: CurrentPrincipal, state: State
) -> Response:
    acting = await require_effect(state, principal, "delete_conversation", Effect.DELETE)
    async with state.db.sessionmaker() as db:
        found = await db.scalar(
            select(Conversation.id).where(
                Conversation.id == conversation_id, Conversation.owner == principal.sub
            )
        )
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    journal_seq = await journaled(
        state.erasure,
        object_ref("conversation", found),
        principal.sub,
        correlation_id=acting.request.correlation_id,
    )
    async with state.db.sessionmaker() as db, db.begin():
        result = await db.execute(
            delete(Conversation).where(
                Conversation.id == conversation_id, Conversation.owner == principal.sub
            )
        )
        await store_applied(db, journal_seq)
        if getattr(result, "rowcount", 0):
            await state.audit.record(
                db,
                operation_event(
                    acting.principal,
                    acting.request,
                    object_ref={"type": "conversation", "id": conversation_id},
                ),
            )
    if not getattr(result, "rowcount", 0):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    await trace_debug.drop_deleted(state)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _file_terms(
    state: AppState, model: str, *, vision: bool, search: bool, no_tools: bool
) -> attachments.Terms:
    settings = state.settings
    catalog = state.catalog.get() if state.catalog is not None else None
    return attachments.Terms(
        data_class=settings.file_class,
        char_budget=attachments.char_budget(settings.file_context_chars, catalog, model),
        picture_max_bytes=settings.file_picture_max_bytes,
        vision=vision,
        search=search,
        no_tools=no_tools,
    )


def _check_content(state: AppState, content: str) -> None:
    if len(content) > state.settings.max_message_chars:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="message_too_long")
    if not content.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="message_empty")


@router.post("/{conversation_id}/messages")
async def post_message(
    conversation_id: str,
    body: MessageSend,
    request: Request,
    principal: CurrentPrincipal,
    state: State,
) -> StreamingResponse:
    _check_content(state, body.content)
    if len(body.files) > state.settings.files_per_message:
        raise FileRefused("too_many_files")
    return await _run(
        state,
        principal,
        conversation_id,
        body.model,
        body.locale,
        body.content,
        body.mail,
        files=body.files,
        gone=request.is_disconnected,
        notices=trace_debug.notices(request.headers.get(trace_debug.NOTICE_HEADER)),
    )


@router.put("/{conversation_id}/messages/{message_id}/rating", response_model=MessageRating)
async def rate_answer(
    conversation_id: str,
    message_id: str,
    body: MessageRating,
    principal: CurrentPrincipal,
    state: State,
) -> MessageRating:
    """The person's rating of an answer. 404 for every answer that cannot be rated: one of another
    person, without a trace, or not finished. No audit row: it would name who rated."""
    await _owned(state, principal, conversation_id)
    if not await ratings.rate(state, conversation_id, message_id, body.rating):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return body


@router.post("/{conversation_id}/messages/{message_id}/edit")
async def edit_message(
    conversation_id: str,
    message_id: str,
    body: MessageEdit,
    request: Request,
    principal: CurrentPrincipal,
    state: State,
) -> StreamingResponse:
    """An own message with new text, sent again: every later message is removed."""
    _check_content(state, body.content)
    edit = Edit(message_id=message_id, last_message_id=body.last_message_id, at=utcnow())
    return await _run(
        state,
        principal,
        conversation_id,
        body.model,
        body.locale,
        body.content,
        body.mail,
        edit,
        gone=request.is_disconnected,
        notices=trace_debug.notices(request.headers.get(trace_debug.NOTICE_HEADER)),
    )


@router.post("/{conversation_id}/regenerate")
async def regenerate(
    conversation_id: str,
    body: Regenerate,
    request: Request,
    principal: CurrentPrincipal,
    state: State,
) -> StreamingResponse:
    return await _run(
        state,
        principal,
        conversation_id,
        body.model,
        body.locale,
        None,
        body.mail,
        gone=request.is_disconnected,
        notices=trace_debug.notices(request.headers.get(trace_debug.NOTICE_HEADER)),
    )


async def _run(
    state: AppState,
    principal: Principal,
    conversation_id: str,
    requested_model: str | None,
    locale: str,
    content: str | None,
    mail: MailView | None = None,
    edit: Edit | None = None,
    files: list[str] | None = None,
    *,
    gone: Callable[[], Awaitable[bool]],
    notices: frozenset[str],
) -> StreamingResponse:
    conversation = await _owned(state, principal, conversation_id)
    acting: Acting | None = None
    if edit is not None:
        # An edit removes messages: a deletion, refused and audited like one.
        acting = await require_effect(state, principal, "edit_message", Effect.DELETE)
    require_model(state)
    personal = await preferences.load(state.db.sessionmaker, principal.sub)
    model = await _resolve_model(state, requested_model, conversation.model, personal.default_model)
    if not state.turn_locks.try_acquire(conversation_id):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="turn_running")
    try:
        trace = await trace_debug.start(
            state, trace_debug.Place(principal.sub, conversation_id), notices
        )
        if edit is not None:
            await check_edit(state.db.sessionmaker, conversation_id, edit)
        # What the context holds, for the traces of debug: a table, a mailbox, or a fixed hint.
        extra_class: str | None = state.settings.file_class
        extra = await analysis_context(state, principal.sub, conversation_id, locale)
        if extra is None:
            extra_class = state.settings.mail_data_class
            extra = await mail_context(state, principal.sub, conversation_id, mail, locale)
        extra_class = combined([PERSONAL, extra_class])
        # A conversation beside an analysis or a mailbox has no room for a preview.
        beside = extra is not None
        if extra is None:
            extra, extra_class = await mail_hint(state, principal.sub, locale), INSTRUCTIONS
        data_class = await conversation_class(state, conversation_id, with_files=bool(files))
        require_route_class(state, model, data_class)
        picks: list[dict[str, Any]] = []
        # Tokens of the choice: they count as the answer's.
        spent: dict[str, int] = {}
        auto = (
            conversation.tools_auto
            and state.settings.tool_choice == "on"
            and state.mcp is not None
            and await state.llm.supports_tools(model)
        )
        gate = None
        questions: list[str] = []
        asked: set[str] = set()
        if state.mcp is not None and state.mcp.knowledge_map is not None:
            # Bound to the knowledge map: it limits the servers offered, the chosen ones and
            # those the person switched on, and every call of a tool is checked against it.
            gate = state.mcp.knowledge_map.gate(principal, data_class)
        if auto:
            questions, asked = await own_questions(
                state.db.sessionmaker, conversation_id, content, edit
            )
        if auto and state.mcp is not None:
            choosing = choice.choose(
                state.mcp,
                state.llm,
                principal,
                selection=await state.mcp.selection(conversation_id),
                own_selection=conversation.tools_own,
                questions=questions,
                asked=asked,
                model=model,
                data_class=data_class,
                locale=locale,
                user=state.crypto.pseudonym(principal.sub),
                usage=spent,
                gate=gate,
                trace=trace,
                asked_now=content is not None,
            )
            picks = await choice.unless_gone(gone, choosing)
        if gate is not None and state.mcp is not None and await state.llm.supports_tools(model):
            # What the person switched on that the map does not let through: they get the reason.
            _, removed = await gate.restrict(
                await state.mcp.selection(conversation_id), say_absent=conversation.tools_own
            )
            picks = knowledge_map.with_notes(picks, removed)
        toolbox, servers = await _toolbox(
            state,
            principal,
            conversation_id,
            model,
            data_class,
            picks,
            files=files or [],
            gate=gate,
            locale=locale,
        )
        offering = toolbox is not None and len(toolbox) > 0
        searching = toolbox is not None and toolbox.file_search
        send_results = await state.llm.supports_tools(model)
        no_tools = (
            not send_results
            and state.settings.file_search == "on"
            and state.mcp is not None
            and builtin.FILES_ID in await state.mcp.selection(conversation_id)
        )
        async with state.db.sessionmaker() as db:
            preset = await offer.kept(db, conversation_id)
        # Switched off, a person's own instructions are not sent; their preset is kept.
        if preset is not None and preset.own and not state.settings.own_presets:
            preset = None
        texts = None
        if preset is not None:
            texts = (
                localized(preset.content.title, locale),
                localized(preset.content.instructions, locale),
            )
        own = preset is not None and preset.own
        system = partial(
            system_prompt,
            name=state.settings.partner_name,
            locale=locale,
            override=state.settings.system_prompt,
            today=date.today(),
            notes=personal.notes(),
            extra=extra or "",
            tools=offering,
            servers=servers,
            web_search=toolbox is not None and toolbox.web_search,
            knowledge=toolbox is not None and toolbox.knowledge,
            calculation=toolbox is not None and toolbox.calculation,
            sandbox=toolbox is not None and toolbox.sandbox,
            file_search=searching,
            preset=texts,
            own_preset=own,
            html_preview=not beside,
            classes=Classes(state.settings.text_class, state.settings.file_class, extra_class),
        )
        prepare = partial(
            prepare_turn,
            state.db.sessionmaker,
            conversation_id=conversation_id,
            owner=principal.sub,
            model=model,
            shown_model=await state.llm.shown_name(model),
            content=content,
            system=system,
            char_budget=state.settings.context_char_budget,
            result_budget=state.settings.context_result_chars,
            send_results=send_results,
            data_class=data_class,
            file_terms=_file_terms(
                state,
                model,
                vision=await state.llm.vision(model),
                search=searching,
                no_tools=no_tools,
            ),
            files=files or [],
            tool_picks=picks,
            own_section=preset_section(*texts, locale, own=True) if own and texts else "",
            locale=locale,
            trace=trace,
            # Without a receiver of traces nothing changes, and no class is kept.
            text_class=state.settings.text_class if state.settings.traces_url else None,
        )
        if edit is None or acting is None:
            turn = await prepare()
        else:
            turn = await _prepare_edit(state, principal, conversation_id, edit, acting, prepare)
        turn.toolbox = toolbox if offering else None
        turn.max_calls = state.settings.mcp_max_calls
        turn.token_budget = state.settings.turn_token_budget
        turn.usage = spent
    except BaseException:
        state.turn_locks.release(conversation_id)
        raise
    return _stream(state, principal, turn)


async def _prepare_edit(
    state: AppState,
    principal: Principal,
    conversation_id: str,
    edit: Edit,
    acting: Acting,
    prepare: Callable[..., Awaitable[PreparedTurn]],
) -> PreparedTurn:
    """The removal as a deletion of the person's data: its journal line first, then the applied
    seq and the audit row in the transaction that removes the messages."""
    journal_seq = await journaled(
        state.erasure,
        message_ref(edit.message_id, edit.at),
        principal.sub,
        correlation_id=acting.request.correlation_id,
    )

    async def record(db: AsyncSession, removed: int) -> None:
        await store_applied(db, journal_seq)
        event = operation_event(
            acting.principal,
            acting.request,
            object_ref={"type": "conversation", "id": conversation_id},
            detail={"count": removed},
        )
        await state.audit.record(db, event)

    try:
        return await prepare(edit=edit, record_edit=record)
    except TurnError:
        # The conversation went meanwhile: nothing is left that the line would still remove.
        async with state.db.sessionmaker() as db, db.begin():
            await store_applied(db, journal_seq)
        raise


async def _bound_resume(
    state: AppState, conversation: Conversation, gate: MapGate, turn: PreparedTurn
) -> None:
    """The step after a decision under the knowledge map: a confirmed write runs only if the
    map still allows it, and the answer says what is not offered now. The notes taken over from
    the paused answer are those of its question and stay there."""
    mcp = state.mcp
    if mcp is None:
        return
    # Also the servers chosen for the question, which the step goes on with.
    picked = [p["server_id"] for p in turn.tool_picks if not is_note(p)]
    selection = {
        **(dict.fromkeys(picked) if conversation.tools_auto else {}),
        **await mcp.selection(conversation.id),
    }
    _, notes = await gate.restrict(selection, say_absent=conversation.tools_own)
    resume = turn.resume
    # A write above the workplace's own limit is not run for that reason, whatever the map says.
    if resume is not None and resume.confirmed and takes(resume.ref.limit, turn.data_class):
        ref = resume.ref
        reason = await gate.refusal(await mcp.server(ref.server_id), ref.tool)
        if reason is not None:
            resume.refused = reason
            notes.append(knowledge_map.note(ref.server_id, ref.server_title, reason, hand=True))
    picks = knowledge_map.with_notes([p for p in turn.tool_picks if not is_note(p)], notes)
    if picks == turn.tool_picks:
        return
    turn.tool_picks = picks
    # Kept with the answer, so the reasons are still there after a reload.
    async with state.db.sessionmaker() as db, db.begin():
        assistant = await db.get(Message, turn.assistant_id)
        if assistant is not None:
            assistant.tool_picks = list(picks) or None


def _stream(state: AppState, principal: Principal, turn: PreparedTurn) -> StreamingResponse:
    turn.trace.release()
    if state.deletions is not None:
        # An edit or a new answer may have removed answers, whose traces go as well.
        state.deletions.wake()
    events = stream_turn(
        turn,
        sessionmaker=state.db.sessionmaker,
        llm=state.llm,
        pseudonym=state.crypto.pseudonym(principal.sub),
        locks=state.turn_locks,
        # Every model call of the step, also those after a tool, asks the platform halt.
        check_model=lambda: require_model(state),
        memory=None
        if state.memory is None
        else partial(state.memory.headers, principal, turn.conversation_id),
    )
    return StreamingResponse(events, media_type="text/event-stream", headers=_SSE_HEADERS)


async def _toolbox(
    state: AppState,
    principal: Principal,
    conversation_id: str,
    model: str,
    data_class: str | None,
    picks: list[dict[str, Any]],
    *,
    files: Sequence[str] = (),
    gate: MapGate | None = None,
    locale: str = "de",
) -> tuple[McpToolBox | None, list[tuple[str, str]]]:
    """The tools of the servers switched on in the conversation (concept W2 §10.3) that take
    content of the conversation's `data_class` (None: of all of them; the engine applies the
    class at every model call), and the approved instructions of those servers. `picks` are the
    servers chosen for this question, offered beside those switched on; entries of it with a
    `reason` are notes for the person, no picks. With the knowledge map bound (`gate`), only
    servers it lets through are offered."""
    mcp = state.mcp
    if mcp is None:
        return None, []
    selection = await mcp.selection(conversation_id)
    picked = {p["server_id"] for p in picks if not is_note(p)}
    # What the person switched on for single tools stays as they did.
    selection = {**dict.fromkeys(picked), **selection}
    offered: list[Offered] = []
    servers: list[tuple[str, str]] = []
    if selection and await state.llm.supports_tools(model):
        if gate is not None:
            selection, _ = await gate.restrict(selection)
        people = await mcp.person_servers(principal)
        if picked:
            # Under the tool limit the chosen servers come before the rest, behind what the
            # person wants on in any case. The choice made sure they fit.
            own = await mcp.defaults(principal)
            people.sort(
                key=lambda p: (
                    0 if choice.kept_on(p.server, own) else 1 if p.server.id in picked else 2
                )
            )
        offered, used = offered_tools(people, selection, conversation_class=data_class)
        if not await _searchable(state, conversation_id, files):
            offered = [t for t in offered if t.server_id != builtin.FILES_ID]
        # The file search before the others, so the limit of tools does not take it away.
        offered.sort(key=lambda t: t.server_id != builtin.FILES_ID)
        offered = offered[: state.settings.mcp_max_tools]
        if gate is not None:
            # Before the names for the gateway below: a tool the map holds lower takes less.
            offered = await gate.held(offered, {p.server.id: p.server for p in people})
        servers = [(p.server.title, p.instructions) for p in used]
        if state.memory is not None and state.memory.on:
            offered = _unknown_to_the_gateway(state, offered, [p.server for p in people])
    toolbox = McpToolBox(
        mcp,
        principal,
        offered,
        result_chars=state.settings.mcp_result_chars,
        writes=ToolAudit(state, principal),
        web_search=state.settings.web_search_server,
        # Read again for each call: the class of a route may change with the catalogue.
        route_class=lambda: route_classes(
            state.catalog.get() if state.catalog is not None else None
        ).get(model),
        knowledge_search=state.settings.knowledge_server,
        bound=gate.refusal if gate is not None else None,
        sandbox_server=state.settings.sandbox_server,
        locale=locale,
        quiet_errors=bool(state.settings.traces_url),
        session=SandboxSession(
            mcp,
            principal,
            state.db.sessionmaker,
            conversation_id=conversation_id,
            file_class=state.settings.file_class,
            quota=state.settings.files_person_max_bytes,
        ),
        files=FileSearch(
            state.db.sessionmaker,
            state.embeddings,
            conversation_id=conversation_id,
            owner=principal.sub,
            user=state.crypto.pseudonym(principal.sub),
        ),
    )
    return toolbox, servers


def _unknown_to_the_gateway(
    state: AppState, offered: list[Offered], servers: list[McpServer]
) -> list[Offered]:
    """The model gateway decides by a tool's name what its call may carry of the memory of the
    platform. A tool it would tell more than the tool takes here gets a name that no catalogue
    entry has (`x_`), so the gateway treats its server as public."""
    catalog = state.catalog.get() if state.catalog is not None else None
    by_id = {server.id: server for server in servers}
    taking = [(tool, tool.input_class or tool.max_class) for tool in offered]
    hidden = directory.told_more_than_taken(
        [(by_id[tool.server_id], limit) for tool, limit in taking], catalog
    )
    return [
        replace(tool, server_slug=f"x_{tool.server_slug}")
        if (tool.server_id, limit) in hidden
        else tool
        for tool, limit in taking
    ]


async def _searchable(state: AppState, conversation_id: str, new: Sequence[str]) -> bool:
    """Whether the conversation holds a file with text to search: a sent one, one of those
    the message carries, or one of its project."""
    async with state.db.sessionmaker() as db:
        found = await db.scalar(
            select(MessageFile.id)
            .where(
                MessageFile.conversation_id == conversation_id,
                MessageFile.text_chars > 0,
                or_(MessageFile.message_id.is_not(None), MessageFile.id.in_(new)),
            )
            .limit(1)
        )
        if found is None:
            found = await db.scalar(
                select(ProjectFile.id)
                .join(
                    ConversationProject,
                    ConversationProject.project_id == ProjectFile.project_id,
                )
                .where(
                    ConversationProject.conversation_id == conversation_id,
                    ProjectFile.text_chars > 0,
                )
                .limit(1)
            )
    return found is not None


async def _takes_over(
    state: AppState, principal: Principal, conversation: Conversation
) -> Callable[[str], tuple[str, str] | None]:
    """For the step after a decision on a write: the model, and its shown name, that takes over
    where the paused step's model is no longer offered. None keeps that model, also where the
    model list cannot be read: a decision never fails on it."""
    try:
        offered = await state.llm.models()
        personal = await preferences.load(state.db.sessionmaker, principal.sub)
        other = await _resolve_model(state, None, conversation.model, personal.default_model)
        shown = await state.llm.shown_name(other)
    except (LLMError, WorkError, HTTPException):
        return lambda _: None
    return lambda paused: None if paused in offered else (other, shown)


@router.post("/{conversation_id}/actions/{action_id}")
async def decide(
    conversation_id: str,
    action_id: str,
    body: ActionDecision,
    principal: CurrentPrincipal,
    state: State,
) -> StreamingResponse:
    """The person's decision on a write: the step goes on with the write run or skipped.

    No halt check of its own: the confirmed write and every model call of the step are checked
    where they happen, so a write refused by the platform halt leaves its denied row and shows
    as the tool line's error. No check of the route's class either: the step keeps the model of
    the paused one, so a refusal would leave the decision without a way on; a call above the
    route is refused by the gateway after the decided write, as `turn.failed`."""
    conversation = await _owned(state, principal, conversation_id)
    if not state.turn_locks.try_acquire(conversation_id):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="turn_running")
    try:
        data_class = await conversation_class(state, conversation_id)
        turn = await prepare_resume(
            state.db.sessionmaker,
            conversation_id=conversation_id,
            owner=principal.sub,
            action_id=action_id,
            confirmed=body.decision == "confirm",
            data_class=data_class,
            own_presets=state.settings.own_presets,
            takes_over=await _takes_over(state, principal, conversation),
            tracer=state.tracer,
            keeps_class=bool(state.settings.traces_url),
        )
        # The confirmed write runs even if its server is no longer switched on, but not on a
        # server below the conversation's class (`stream_turn`). No class filter here: the
        # engine applies it at each model call, and the step, which holds tool calls, can
        # still name the tools where no server is left.
        # The servers chosen for the question go on with it, unless the person has made their
        # own selection since: then that one counts alone.
        picks = turn.tool_picks if conversation.tools_auto else []
        gate = None
        mcp = state.mcp
        if mcp is not None and mcp.knowledge_map is not None:
            # The map's limits hold for the rest of the step as for the first, asked for the
            # class the step has now.
            gate = mcp.knowledge_map.gate(principal, turn.data_class)
        turn.toolbox, _ = await _toolbox(
            state,
            principal,
            conversation_id,
            turn.model,
            None,
            picks,
            gate=gate,
            locale=body.locale,
        )
        if gate is not None:
            await _bound_resume(state, conversation, gate, turn)
        turn.max_calls = state.settings.mcp_max_calls
        turn.token_budget = state.settings.turn_token_budget
    except BaseException:
        state.turn_locks.release(conversation_id)
        raise
    return _stream(state, principal, turn)
