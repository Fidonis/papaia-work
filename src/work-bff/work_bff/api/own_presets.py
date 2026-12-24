"""A person's own presets: private to them, written, changed and deleted by them alone.

Every route reads and writes the caller's own rows only; an id that is not theirs, another
person's or a preset of the organisation, answers like one that does not exist. Nothing here
widens rights: what a person can put into a preset is what they may use, and what a preset
names and they may no longer use is left out when it is used (`presets/offer.py`).

With WORK_OWN_PRESETS off nothing can be written or drafted. The list, reading one and deleting
stay, so that people keep hold of what they wrote.

Every change writes one audit row in its transaction, naming the preset and never its content; a
deletion is written into the erasure journal before it happens.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.exceptions import RequestValidationError
from papaia_kit.authz import Effect
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from work_bff.api.preset_schemas import (
    Language,
    OwnPreset,
    OwnPresetChange,
    OwnPresetDraft,
    OwnPresetList,
    OwnPresetOptions,
    OwnPresetSummary,
    OwnPresetText,
    OwnPresetWrite,
    OwnToolChoice,
    OwnToolRef,
)
from work_bff.api.presets import (
    model_for,
    offered_models,
    record_preset,
    require_own_presets,
    same_revision,
)
from work_bff.audit import operation_event
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.sessions import Principal
from work_bff.db import (
    Conversation,
    ConversationPreset,
    McpServer,
    Preset,
    PresetVersion,
    new_id,
    utcnow,
)
from work_bff.engine.classes import route_exceeded
from work_bff.erasure import journaled
from work_bff.erasure.applied import store_applied
from work_bff.erasure.person import erase_preset, object_ref
from work_bff.errors import WorkError
from work_bff.guard import require_effect
from work_bff.presets import offer
from work_bff.presets.model import (
    ID_MAX,
    LANGUAGES,
    TITLE_MAX,
    TOOLS_MAX,
    PresetContent,
    localized,
)
from work_bff.state import AppState, get_state

router = APIRouter(prefix="/api/v1/own-presets", tags=["presets"])
State = Annotated[AppState, Depends(get_state)]

# The most presets one person keeps.
OWN_MAX = 50
# Own presets are written here like the administration's, so that the import of the core's file
# leaves them alone (`presets/source.py`).
_MANUAL = "manual"


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")


async def _own(db: AsyncSession, preset_id: str, sub: str, *, lock: bool = False) -> Preset:
    statement = select(Preset).where(Preset.id == preset_id, Preset.owner == sub)
    if lock:
        statement = statement.with_for_update()
    preset = await db.scalar(statement)
    if preset is None:
        raise _not_found()
    return preset


async def _choices(state: AppState, principal: Principal) -> offer.ToolChoices:
    return await offer.tool_choices(state.mcp, principal, data_class=state.settings.text_class)


async def _models(state: AppState) -> list[str]:
    """The models the person could put into a preset: those that take typed text."""
    catalog = state.catalog.get() if state.catalog is not None else None
    return [
        model
        for model in await offered_models(state)
        if route_exceeded(catalog, model, state.settings.text_class) is None
    ]


async def _check_choices(
    state: AppState, principal: Principal, content: PresetContent, held: PresetContent | None
) -> None:
    """Refuse a tool server or model the person may not use, unless the preset holds it
    already: what was allowed when it was written stays until the person takes it out."""
    kept = set(held.tools) if held else set()
    if set(content.tools) - kept:
        kept |= set((await _choices(state, principal)).usable)
        if not set(content.tools) <= kept:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="unknown_tool")
    if content.model and (held is None or content.model != held.model):
        allowed, _ = await model_for(state, content.model)
        if allowed is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="model_not_allowed")


def _language(content: PresetContent) -> Language:
    return "en" if "en" in content.title and "de" not in content.title else "de"


async def _out(
    state: AppState, principal: Principal, preset: Preset, content: PresetContent
) -> OwnPreset:
    language = _language(content)
    choices = await _choices(state, principal) if content.tools else offer.ToolChoices()
    available = True
    if content.model:
        try:
            available = (await model_for(state, content.model))[0] is not None
        except WorkError:
            # Without the model gateway nothing is known; the preset can still be changed.
            available = True
    return OwnPreset(
        id=preset.id,
        language=language,
        title=content.title.get(language, ""),
        description=content.description.get(language, ""),
        instructions=content.instructions.get(language, ""),
        tools=[
            OwnToolRef(ref=ref, title=choices.usable[ref].title if ref in choices.usable else None)
            for ref in content.tools
        ],
        model=content.model,
        model_available=available,
        examples=content.examples.get(language, []),
        revision=preset.current_version_id,
    )


@router.get("", response_model=OwnPresetList)
async def list_own(principal: CurrentPrincipal, state: State) -> OwnPresetList:
    async with state.db.sessionmaker() as db:
        rows = await db.execute(
            select(Preset.id, PresetVersion.content)
            .join(PresetVersion, PresetVersion.id == Preset.current_version_id)
            .where(Preset.owner == principal.sub)
        )
        items = [
            OwnPresetSummary(
                id=preset_id,
                title=localized(content.get("title") or {}, "de"),
                description=localized(content.get("description") or {}, "de"),
            )
            for preset_id, content in rows
        ]
    items.sort(key=lambda p: (p.title.casefold(), p.id))
    return OwnPresetList(enabled=state.settings.own_presets, limit=OWN_MAX, items=items)


@router.get("/options", response_model=OwnPresetOptions)
async def options(principal: CurrentPrincipal, state: State) -> OwnPresetOptions:
    require_own_presets(state)
    choices = await _choices(state, principal)
    try:
        models = await _models(state)
    except WorkError:
        # Without the model gateway a preset can still be written.
        models = []
    tools = [OwnToolChoice(ref=ref, title=s.title) for ref, s in choices.usable.items()]
    return OwnPresetOptions(
        tools=sorted(tools, key=lambda t: (t.title.casefold(), t.ref)), models=models
    )


@dataclass(slots=True)
class _Source:
    """What a draft is made of, before the person's rights are applied to it."""

    title: str = ""
    description: str = ""
    instructions: str = ""
    examples: list[str] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    model: str | None = None
    whole_servers: bool = False


def _texts(content: PresetContent, language: Language) -> _Source:
    examples = content.examples.get(language)
    if examples is None:
        examples = next((content.examples[k] for k in LANGUAGES if k in content.examples), [])
    return _Source(
        title=localized(content.title, language),
        description=localized(content.description, language),
        instructions=localized(content.instructions, language),
        examples=examples,
        refs=list(content.tools),
        model=content.model,
    )


def _may_read(preset: Preset, principal: Principal) -> bool:
    """Whether a draft may take over the texts: the person's own, or offered to them."""
    return preset.owner == principal.sub or offer.offered_to(preset, principal.roles)


async def _from_preset(
    state: AppState, principal: Principal, preset_id: str, language: Language
) -> _Source:
    await state.presets.refresh()
    async with state.db.sessionmaker() as db:
        preset = await db.scalar(select(Preset).where(Preset.id == preset_id))
        if preset is None or not _may_read(preset, principal):
            raise _not_found()
        return _texts(await offer.content_of(db, preset.current_version_id), language)


async def _from_conversation(
    state: AppState, principal: Principal, conversation_id: str, language: Language
) -> _Source:
    """The settings of the conversation: its model, the servers switched on and, when it was
    started with a preset the person may still read, that preset's texts."""
    async with state.db.sessionmaker() as db:
        conversation = await db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.owner == principal.sub
            )
        )
        if conversation is None:
            raise _not_found()
        source = _Source()
        kept = await offer.kept(db, conversation_id)
        if kept is not None:
            preset = await db.get(Preset, kept.chosen.preset_id)
            if preset is not None and _may_read(preset, principal):
                source = _texts(kept.content, language)
        source.title = conversation.title or source.title
        source.model = conversation.model
        source.refs = []
    if state.mcp is None:
        return source
    selection = await state.mcp.selection(conversation_id)
    chosen = [server_id for server_id, tools in selection.items() if tools != []]
    async with state.db.sessionmaker() as db:
        servers = await db.scalars(
            select(McpServer).where(McpServer.id.in_(chosen)).order_by(McpServer.title)
        )
        # The web search and its like are not part of a preset: they follow the person's own
        # defaults.
        picked = [s for s in servers if not offer.is_builtin(s)]
    source.refs = list(dict.fromkeys(offer.tool_ref(s) for s in picked))
    source.whole_servers = any(selection[s.id] is not None for s in picked)
    return source


@router.get("/draft", response_model=OwnPresetDraft)
async def draft(
    principal: CurrentPrincipal,
    state: State,
    copy: Annotated[str | None, Query(max_length=ID_MAX)] = None,
    conversation: Annotated[str | None, Query(max_length=36)] = None,
    language: Language = "de",
) -> OwnPresetDraft:
    """What a new preset starts from: a copy of an offered or own preset (`copy`), or the
    settings of a conversation of the person (`conversation`). Nothing is stored."""
    require_own_presets(state)
    if (copy is None) == (conversation is None):
        raise RequestValidationError(
            [{"type": "one_source", "loc": ("query", "copy"), "msg": "copy or conversation"}]
        )
    if copy is not None:
        source = await _from_preset(state, principal, copy, language)
    else:
        source = await _from_conversation(state, principal, conversation or "", language)
    choices = await _choices(state, principal) if source.refs else offer.ToolChoices()
    refs, left_out, left_out_other = choices.split(source.refs)
    left_out_other += len(refs[TOOLS_MAX:])
    try:
        model, model_left_out = await model_for(state, source.model)
    except WorkError:
        # Without the model gateway the draft names none: saving one would have to ask it.
        model, model_left_out = None, source.model
    return OwnPresetDraft(
        content=OwnPresetText(
            language=language,
            title=source.title[:TITLE_MAX],
            description=source.description,
            instructions=source.instructions,
            tools=refs[:TOOLS_MAX],
            model=model,
            examples=source.examples,
        ),
        left_out=left_out,
        left_out_other=left_out_other,
        model_left_out=model_left_out,
        whole_servers=source.whole_servers,
    )


@router.post("", response_model=OwnPreset, status_code=status.HTTP_201_CREATED)
async def create(body: OwnPresetWrite, principal: CurrentPrincipal, state: State) -> OwnPreset:
    require_own_presets(state)
    acting = await require_effect(state, principal, "create_own_preset", Effect.WRITE)
    content = body.content()
    await _check_choices(state, principal, content, None)
    preset = Preset(
        id=str(uuid.uuid4()),
        owner=principal.sub,
        source_type=_MANUAL,
        state="enabled",
        current_version_id=new_id(),
    )
    # Counted and added in one go, so that two requests do not both take the last place.
    async with state.own_presets_lock, state.db.sessionmaker() as db, db.begin():
        held = await db.scalar(
            select(func.count()).select_from(Preset).where(Preset.owner == principal.sub)
        )
        if int(held or 0) >= OWN_MAX:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="preset_limit")
        db.add(preset)
        await db.flush()
        db.add(
            PresetVersion(
                id=preset.current_version_id,
                preset_id=preset.id,
                number=1,
                label="1",
                content=content.stored(),
            )
        )
        await db.flush()
        await record_preset(state, db, acting, preset.id)
    return await _out(state, principal, preset, content)


@router.get("/{preset_id}", response_model=OwnPreset)
async def get_own(preset_id: str, principal: CurrentPrincipal, state: State) -> OwnPreset:
    async with state.db.sessionmaker() as db:
        preset = await _own(db, preset_id, principal.sub)
        content = await offer.content_of(db, preset.current_version_id)
    return await _out(state, principal, preset, content)


@router.put("/{preset_id}", response_model=OwnPreset)
async def change(
    preset_id: str, body: OwnPresetChange, principal: CurrentPrincipal, state: State
) -> OwnPreset:
    """A new version of the preset. Conversations started with an earlier one keep it; a version
    no conversation holds is deleted."""
    require_own_presets(state)
    acting = await require_effect(state, principal, "change_own_preset", Effect.WRITE)
    async with state.db.sessionmaker() as db:
        preset = await _own(db, preset_id, principal.sub)
        held = await offer.content_of(db, preset.current_version_id)
    content = body.content()
    await _check_choices(state, principal, content, held)
    async with state.db.sessionmaker() as db, db.begin():
        preset = await _own(db, preset_id, principal.sub, lock=True)
        same_revision(body.revision, preset.current_version_id)
        current = await db.get_one(PresetVersion, preset.current_version_id)
        if content.stored() != current.content:
            number = current.number + 1
            version = PresetVersion(
                id=new_id(),
                preset_id=preset.id,
                number=number,
                label=str(number),
                content=content.stored(),
            )
            db.add(version)
            await db.flush()
            preset.current_version_id = version.id
            preset.updated_at = utcnow()
            await db.flush()
        # Also those a deleted conversation was the last to hold.
        held_by_conversation = (
            select(ConversationPreset.conversation_id)
            .where(ConversationPreset.version_id == PresetVersion.id)
            .exists()
        )
        await db.execute(
            delete(PresetVersion).where(
                PresetVersion.preset_id == preset.id,
                PresetVersion.id != preset.current_version_id,
                ~held_by_conversation,
            )
        )
        await record_preset(state, db, acting, preset.id)
    return await _out(state, principal, preset, content)


@router.delete("/{preset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove(preset_id: str, principal: CurrentPrincipal, state: State) -> Response:
    """Deleted for good, with every version: conversations started with it go on without its
    instructions. Possible also while own presets are switched off."""
    acting = await require_effect(state, principal, "delete_own_preset", Effect.DELETE)
    async with state.db.sessionmaker() as db:
        found = (await _own(db, preset_id, principal.sub)).id
    journal_seq = await journaled(
        state.erasure,
        object_ref("preset", found),
        principal.sub,
        correlation_id=acting.request.correlation_id,
    )
    async with state.db.sessionmaker() as db, db.begin():
        removed = await erase_preset(db, found, principal.sub)
        await store_applied(db, journal_seq)
        if removed:
            await state.audit.record(
                db,
                operation_event(
                    acting.principal, acting.request, object_ref={"type": "preset", "id": found}
                ),
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
