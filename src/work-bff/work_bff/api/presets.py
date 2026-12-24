"""Presets: the person's choice of them, the start of a conversation with one, and their
administration for administrators with WORK_ADMIN_ROLE (*Verwaltung > Vorlagen*).

A preset a person may not see answers like one that does not exist. Every change writes one
audit row in its transaction, naming the preset and never its content. A person's own presets
are written through `api/own_presets.py`; the administration counts them and reads none.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from papaia_kit.authz import Effect
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from work_bff.api.mcp_admin import Admin
from work_bff.api.preset_schemas import (
    AdminPreset,
    AdminPresetList,
    AdminPresetSummary,
    PresetChange,
    PresetDetail,
    PresetEnabled,
    PresetList,
    PresetNewVersion,
    PresetOptions,
    PresetSummary,
    PresetToolOption,
    PresetWrite,
)
from work_bff.audit import operation_event
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.sessions import Principal
from work_bff.db import McpServer, Preset, PresetVersion, new_id, utcnow
from work_bff.engine.classes import route_exceeded
from work_bff.engine.llm import LLMError
from work_bff.errors import Path, Source, WorkError
from work_bff.guard import Acting, require_effect
from work_bff.presets import offer
from work_bff.presets.model import PresetContent
from work_bff.state import AppState, get_state

router = APIRouter(tags=["presets"])
State = Annotated[AppState, Depends(get_state)]
_MANUAL = "manual"


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")


def require_own_presets(state: AppState) -> None:
    if not state.settings.own_presets:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="own_presets_off")


async def offered_models(state: AppState) -> list[str]:
    try:
        return await state.llm.models()
    except LLMError as exc:
        raise WorkError.of(Source.LLM, exc.code, Path.MODEL_LIST, detail=exc.detail) from exc


async def model_for(state: AppState, wanted: str | None) -> tuple[str | None, str | None]:
    """The preset's model if the person is offered it, else None and the one left out."""
    if not wanted:
        return None, None
    catalog = state.catalog.get() if state.catalog is not None else None
    if wanted in await offered_models(state) and (
        route_exceeded(catalog, wanted, state.settings.text_class) is None
    ):
        return wanted, None
    return None, wanted


async def _startable(
    state: AppState, principal: Principal, key: str
) -> tuple[Preset, str, PresetContent]:
    """The preset of the address as the person may start it: with its current version."""
    await state.presets.refresh()
    admin = state.settings.admin_role in principal.roles
    async with state.db.sessionmaker() as db:
        preset = await offer.find(db, key, principal.roles, sub=principal.sub, admin=admin)
        if preset is None:
            raise _not_found()
        # Only the owner gets this far with an own preset, so the answer tells nobody else
        # that it exists.
        if preset.owner is not None:
            require_own_presets(state)
        content = await offer.content_of(db, preset.current_version_id)
    return preset, preset.current_version_id, content


@dataclass(frozen=True, slots=True)
class Start:
    """What a new conversation gets of a preset."""

    preset_id: str
    version_id: str
    model: str | None
    model_left_out: str | None
    tools: offer.ToolPlan
    own: bool


async def start_from(
    state: AppState,
    principal: Principal,
    key: str,
    *,
    own_model: bool = False,
    own_tools: bool = False,
) -> Start:
    """`own_model`, `own_tools`: the person chose a model or the tool servers for the
    conversation; those of the preset are not used, and none of them counts as left out."""
    preset, version_id, content = await _startable(state, principal, key)
    model, left_out = (None, None) if own_model else await model_for(state, content.model)
    tools = offer.ToolPlan()
    if not own_tools:
        tools = await offer.plan_tools(
            state.mcp, principal, content.tools, limit=state.settings.mcp_max_tools
        )
    return Start(preset.id, version_id, model, left_out, tools, preset.owner is not None)


@router.get("/api/v1/presets", response_model=PresetList)
async def list_presets(principal: CurrentPrincipal, state: State) -> PresetList:
    """What the person may start with: the organisation's presets and, while they are not
    switched off, their own."""
    await state.presets.refresh()
    own_enabled = state.settings.own_presets
    # Never another person's: those are not even read.
    owners: list[ColumnElement[bool]] = [Preset.owner.is_(None)]
    if own_enabled:
        owners.append(Preset.owner == principal.sub)
    async with state.db.sessionmaker() as db:
        rows = await db.execute(
            select(Preset, PresetVersion.content)
            .join(PresetVersion, PresetVersion.id == Preset.current_version_id)
            .where(or_(*owners), Preset.state == "enabled", Preset.removed_at.is_(None))
        )
        items = [
            PresetSummary(
                id=preset.id,
                title=content.get("title") or {},
                description=content.get("description") or {},
                own=preset.owner is not None,
            )
            for preset, content in rows
            if preset.owner is not None or offer.offered_to(preset, principal.roles)
        ]
        own_count = await db.scalar(
            select(func.count()).select_from(Preset).where(Preset.owner == principal.sub)
        )
    items.sort(key=lambda p: (p.own, next(iter(p.title.values()), "").casefold(), p.id))
    return PresetList(items=items, own_enabled=own_enabled, own_count=int(own_count or 0))


@router.get("/api/v1/presets/{key}", response_model=PresetDetail)
async def get_preset(key: str, principal: CurrentPrincipal, state: State) -> PresetDetail:
    preset, _, content = await _startable(state, principal, key)
    model, left_out = await model_for(state, content.model)
    tools = await offer.plan_tools(
        state.mcp, principal, content.tools, limit=state.settings.mcp_max_tools
    )
    return PresetDetail(
        id=preset.id,
        title=content.title,
        description=content.description,
        examples=content.examples,
        offered=preset.owner is not None or offer.offered_to(preset, principal.roles),
        own=preset.owner is not None,
        tools=tools.available,
        left_out=tools.left_out,
        left_out_other=tools.left_out_other,
        model=model,
        model_left_out=left_out,
    )


# --- administration --------------------------------------------------------------------------


def _summary(preset: Preset, content: PresetContent) -> AdminPresetSummary:
    imported = preset.source_type != _MANUAL
    return AdminPresetSummary(
        id=preset.id,
        title=content.title,
        source_type=preset.source_type,  # type: ignore[arg-type]  # stored values
        source_name=preset.source_name,
        state=preset.state,  # type: ignore[arg-type]  # stored values
        removed=preset.removed_at is not None,
        changed=imported and preset.current_version_id != preset.base_version_id,
        update_available=imported and preset.source_version_id != preset.base_version_id,
        roles=list(preset.roles or []),
    )


async def _detail(db: AsyncSession, preset: Preset) -> AdminPreset:
    versions = {
        v.id: v
        for v in await db.scalars(
            select(PresetVersion).where(
                PresetVersion.id.in_(
                    [preset.current_version_id, preset.source_version_id, preset.base_version_id]
                )
            )
        )
    }
    current = versions[preset.current_version_id]
    source = versions.get(preset.source_version_id or "")
    base = versions.get(preset.base_version_id or "")
    content = PresetContent.model_validate(current.content)
    summary = _summary(preset, content)
    offered = None
    if summary.update_available and source is not None:
        offered = PresetContent.model_validate(source.content)
    return AdminPreset(
        **summary.model_dump(),
        content=content,
        version=current.label,
        source_version=source.label if source else None,
        base_version=base.label if base else None,
        offer=offered,
        revision=preset.current_version_id,
        offer_revision=preset.source_version_id if offered else None,
    )


def same_revision(shown: str, held: str | None) -> None:
    """Refuses a decision on a content that is not the one the preset holds now."""
    if shown != held:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="preset_changed")


async def _locked(db: AsyncSession, preset_id: str) -> Preset:
    """The preset of the organisation, held for the change."""
    preset = await db.scalar(
        select(Preset).where(Preset.id == preset_id, Preset.owner.is_(None)).with_for_update()
    )
    if preset is None:
        raise _not_found()
    return preset


async def record_preset(state: AppState, db: AsyncSession, acting: Acting, preset_id: str) -> None:
    await state.audit.record(
        db,
        operation_event(
            acting.principal, acting.request, object_ref={"type": "preset", "id": preset_id}
        ),
    )


async def _tool_options(state: AppState) -> list[PresetToolOption]:
    async with state.db.sessionmaker() as db:
        servers = list(await db.scalars(select(McpServer)))
    found = offer.servers_by_ref([s for s in servers if s.state != "removed"])
    options = [
        PresetToolOption(ref=ref, title=server.title, state=server.state)
        for ref, server in found.items()
        if server.origin != "builtin"
    ]
    return sorted(options, key=lambda o: (o.title.casefold(), o.ref))


async def _check_choices(
    state: AppState, content: PresetContent, known: list[dict[str, Any]]
) -> None:
    """Refuse a tool server or model the workplace does not have, unless the preset already
    names it (in `known`, its current content and that of its source)."""
    refs = {ref for c in known for ref in c.get("tools") or []}
    refs |= {option.ref for option in await _tool_options(state)}
    if not set(content.tools) <= refs:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="unknown_tool")
    held = {c.get("model") for c in known}
    if (
        content.model
        and content.model not in held
        and content.model not in await offered_models(state)
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="model_not_allowed")


def _roles(body: PresetWrite) -> list[str]:
    return sorted({role.strip() for role in body.roles if role.strip()})


@router.get("/api/v1/admin/presets", response_model=AdminPresetList)
async def list_all(_: Admin, state: State) -> AdminPresetList:
    await state.presets.refresh()
    async with state.db.sessionmaker() as db:
        rows = await db.execute(
            select(Preset, PresetVersion.content)
            .join(PresetVersion, PresetVersion.id == Preset.current_version_id)
            .where(Preset.owner.is_(None))
        )
        items = [_summary(p, PresetContent.model_validate(c)) for p, c in rows]
        own_count = await db.scalar(
            select(func.count()).select_from(Preset).where(Preset.owner.is_not(None))
        )
    # What waits for a decision first.
    items.sort(
        key=lambda p: (
            not (p.state == "new" or p.update_available) or p.removed,
            next(iter(p.title.values()), "").casefold(),
            p.id,
        )
    )
    return AdminPresetList(
        items=items, own_count=int(own_count or 0), own_enabled=state.settings.own_presets
    )


@router.get("/api/v1/admin/presets/options", response_model=PresetOptions)
async def options(_: Admin, state: State) -> PresetOptions:
    try:
        models = await offered_models(state)
    except WorkError:
        # Without the model gateway a preset can still be changed, enabled and disabled.
        models = []
    return PresetOptions(tools=await _tool_options(state), models=models)


@router.post(
    "/api/v1/admin/presets", response_model=AdminPreset, status_code=status.HTTP_201_CREATED
)
async def create(body: PresetWrite, admin: Admin, state: State) -> AdminPreset:
    """A preset written here: not offered until it is enabled, so that it can be tried first."""
    acting = await require_effect(state, admin, "create_preset", Effect.WRITE)
    await _check_choices(state, body.content, [])
    preset = Preset(
        id=str(uuid.uuid4()),
        source_type=_MANUAL,
        state="disabled",
        roles=_roles(body),
        current_version_id=new_id(),
    )
    async with state.db.sessionmaker() as db, db.begin():
        db.add(preset)
        await db.flush()
        db.add(
            PresetVersion(
                id=preset.current_version_id,
                preset_id=preset.id,
                number=1,
                label="1",
                content=body.content.stored(),
            )
        )
        await db.flush()
        await record_preset(state, db, acting, preset.id)
        return await _detail(db, preset)


@router.get("/api/v1/admin/presets/{preset_id}", response_model=AdminPreset)
async def get_one(preset_id: str, _: Admin, state: State) -> AdminPreset:
    await state.presets.refresh()
    async with state.db.sessionmaker() as db:
        preset = await db.scalar(
            select(Preset).where(Preset.id == preset_id, Preset.owner.is_(None))
        )
        if preset is None:
            raise _not_found()
        return await _detail(db, preset)


@router.put("/api/v1/admin/presets/{preset_id}", response_model=AdminPreset)
async def change(preset_id: str, body: PresetChange, admin: Admin, state: State) -> AdminPreset:
    acting = await require_effect(state, admin, "change_preset", Effect.WRITE)
    async with state.db.sessionmaker() as db:
        found = await _locked(db, preset_id)
        known = list(
            await db.scalars(
                select(PresetVersion.content).where(
                    PresetVersion.id.in_([found.current_version_id, found.source_version_id])
                )
            )
        )
    await _check_choices(state, body.content, known)
    content = body.content.stored()
    async with state.db.sessionmaker() as db, db.begin():
        preset = await _locked(db, preset_id)
        same_revision(body.revision, preset.current_version_id)
        current = await db.get_one(PresetVersion, preset.current_version_id)
        preset.roles = _roles(body)
        preset.updated_at = utcnow()
        if content != current.content:
            source = await db.get(PresetVersion, preset.source_version_id or "")
            if source is not None and content == source.content:
                # Back to what the source says: a later version applies again.
                preset.current_version_id = preset.base_version_id = source.id
            else:
                number = 1 + int(
                    await db.scalar(
                        select(func.max(PresetVersion.number)).where(
                            PresetVersion.preset_id == preset.id
                        )
                    )
                    or 0
                )
                version = PresetVersion(
                    id=new_id(),
                    preset_id=preset.id,
                    number=number,
                    label=str(number) if preset.source_type == _MANUAL else f"local-{number}",
                    content=content,
                )
                db.add(version)
                preset.current_version_id = version.id
        await db.flush()
        await record_preset(state, db, acting, preset.id)
        return await _detail(db, preset)


@router.put("/api/v1/admin/presets/{preset_id}/enabled", response_model=AdminPreset)
async def set_enabled(
    preset_id: str, body: PresetEnabled, admin: Admin, state: State
) -> AdminPreset:
    operation = "enable_preset" if body.enabled else "disable_preset"
    acting = await require_effect(state, admin, operation, Effect.WRITE)
    await state.presets.refresh()
    async with state.db.sessionmaker() as db, db.begin():
        preset = await _locked(db, preset_id)
        if body.enabled and preset.removed_at is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="preset_removed")
        if body.enabled:
            same_revision(body.revision, preset.current_version_id)
        preset.state = "enabled" if body.enabled else "disabled"
        preset.updated_at = utcnow()
        await db.flush()
        await record_preset(state, db, acting, preset.id)
        return await _detail(db, preset)


@router.post("/api/v1/admin/presets/{preset_id}/new-version", response_model=AdminPreset)
async def decide_new_version(
    preset_id: str, body: PresetNewVersion, admin: Admin, state: State
) -> AdminPreset:
    operation = "take_preset_version" if body.take else "keep_preset_version"
    acting = await require_effect(state, admin, operation, Effect.WRITE)
    async with state.db.sessionmaker() as db, db.begin():
        preset = await _locked(db, preset_id)
        if preset.source_version_id is None or (preset.source_version_id == preset.base_version_id):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="no_new_version")
        same_revision(body.revision, preset.source_version_id)
        preset.base_version_id = preset.source_version_id
        if body.take:
            preset.current_version_id = preset.source_version_id
        preset.updated_at = utcnow()
        await db.flush()
        await record_preset(state, db, acting, preset.id)
        return await _detail(db, preset)
