"""The signed-in person: who they are, their settings and an export of their data.

Language and appearance of the settings (`locale`, `theme`) live in the core service `prefs`
when `WORK_PREFS_URL` is set, the same values the frame shows (`frame/platform_prefs.py`): the
answers take them from there (with the frame's fallback while `prefs` cannot be reached), and a
change of them is written there first, with `pk_ui` on the answer. A change `prefs` refuses is
an error and nothing of the request is stored. work-db keeps all other settings, and `locale`
and `theme` only without `WORK_PREFS_URL`.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from work_bff import dashboard, preferences, trace_central, trace_debug
from work_bff.api.schemas import (
    DashboardOut,
    FilesInfo,
    MailInfo,
    McpInfo,
    Me,
    MemoryInfo,
    MePages,
    Profile,
    VoiceInfo,
)
from work_bff.api.voice import MAX_SECONDS
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.oidc import OIDCError, display_name, profile_claims
from work_bff.auth.sessions import Principal
from work_bff.dashboard import Dashboard
from work_bff.engine.llm import LLMError
from work_bff.errors import Path, Source, WorkError
from work_bff.files import keep
from work_bff.frame.preferences import LanguageSetting, Theme
from work_bff.frame.routes import add_ui_cookie, me_page
from work_bff.me.data import export_stream
from work_bff.preferences import PersonalSettings, SettingsPatch
from work_bff.state import AppState, get_state

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/me", tags=["me"])
State = Annotated[AppState, Depends(get_state)]

# Roles every account of the identity provider has; they say nothing about the person.
_TECHNICAL_ROLES = frozenset({"offline_access", "uma_authorization"})


async def _settings(
    request: Request, state: AppState, principal: Principal, *, written: bool = False
) -> PersonalSettings:
    """The person's settings, with language and appearance from `prefs` when it is in use.

    `written`: this request just wrote to `prefs`, whose answer the session holds; the request's
    `pk_ui` still names the etag before, which is no reason to read `prefs` again."""
    stored = await preferences.load(state.db.sessionmaker, principal.sub)
    if state.prefs is None:
        return stored
    current = await state.prefs.current(
        principal,
        accept_language=request.headers.get("accept-language"),
        cookie_header=None if written else request.headers.get("cookie"),
    )
    return _with_prefs(stored, current.language_setting, current.theme)


def _with_prefs(
    stored: PersonalSettings, language: LanguageSetting, theme: Theme
) -> PersonalSettings:
    # The settings say `auto` where `prefs` says `browser`.
    locale = "auto" if language == "browser" else language
    return stored.model_copy(update={"locale": locale, "theme": theme})


@router.get("", response_model=Me)
async def me(request: Request, principal: CurrentPrincipal, state: State) -> Me:
    admin = state.settings.admin_role in principal.roles
    return Me(
        sub=principal.sub,
        name=principal.name,
        email=principal.email,
        roles=list(principal.roles),
        csrf_token=principal.csrf_token,
        partner_name=state.settings.partner_name,
        settings=await _settings(request, state, principal),
        me_url=state.settings.me_url or None,
        me_pages=_me_pages(state),
        mail=MailInfo(
            enabled=state.mail is not None,
            outlook=state.mail is not None and state.mail.microsoft is not None,
            plaintext=state.settings.mail_allow_plaintext,
        ),
        admin=admin,
        telemetry=(admin and bool(state.settings.traces_url))
        or trace_central.rights(state, principal).any,
        debug=trace_debug.there(state.settings),
        mcp=McpInfo(
            credentials=state.mcp.credentials is not None,
            max_tools=state.settings.mcp_max_tools,
            warn_tools=state.settings.mcp_warn_tools,
        )
        if state.mcp is not None
        else None,
        files=FilesInfo(
            max_bytes=await state.extractor.max_bytes(state.settings.file_max_bytes),
            per_message=state.settings.files_per_message,
            extraction=state.extractor.configured,
            keep=await keep.server_of(state.mcp, principal) is not None,
        ),
        voice=VoiceInfo(
            dictation=bool(state.settings.voice_stt_model),
            read_aloud=bool(state.settings.voice_tts_model),
            max_seconds=MAX_SECONDS,
        ),
        retention_days=state.settings.retention_days,
        memory=MemoryInfo(url=me_page(state, "memory"))
        if state.memory is not None and state.memory.on
        else None,
    )


def _me_pages(state: AppState) -> MePages | None:
    """papaia Me's pages for the workplace's settings and the profile, when the catalogue has
    papaia Me; the front end then leaves `/settings` and `/profile` for them."""
    settings_page = me_page(state, "settings")
    profile_page = me_page(state, "profile")
    if settings_page is None or profile_page is None:
        return None
    return MePages(settings=settings_page, profile=profile_page)


def _visible_roles(roles: tuple[str, ...]) -> list[str]:
    return sorted(
        r for r in roles if r not in _TECHNICAL_ROLES and not r.startswith("default-roles-")
    )


def _epoch(value: Any) -> datetime | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return datetime.fromtimestamp(value, UTC)
    return None


@router.get("/profile", response_model=Profile)
async def profile(principal: CurrentPrincipal, state: State) -> Profile:
    """The person's profile at the identity provider, read from its userinfo endpoint."""
    settings = state.settings
    # What the session itself knows; the dev sign-in has nothing more.
    base = Profile(
        source="dev",
        fresh=True,
        sub=principal.sub,
        name=principal.name,
        email=principal.email or None,
        roles=_visible_roles(principal.roles),
        work_role=settings.user_role,
        session_started_at=principal.created_at,
        session_expires_at=principal.expires_at,
    )
    if state.oidc is None:
        return base

    tokens = await state.sessions.tokens(principal.session_id_hash)
    stored = tokens.get("profile")
    claims: dict[str, Any] = stored if isinstance(stored, dict) else {}
    fresh = False
    access_token = tokens.get("access_token")
    if access_token:
        try:
            info = await state.oidc.userinfo(access_token=str(access_token), sub=principal.sub)
        except OIDCError as exc:
            logger.warning("userinfo not available, showing the stored profile: %s", exc)
        else:
            fresh = True
            current = profile_claims(info)
            # The time of the sign-in is only in the id token.
            if "auth_time" in claims:
                current.setdefault("auth_time", claims["auth_time"])
            name = display_name({**current, "sub": principal.sub})
            email = str(current.get("email") or "")
            if current != claims or name != principal.name or email != principal.email:
                await state.sessions.update_profile(
                    principal.session_id_hash, profile=current, name=name, email=email
                )
            claims = current

    return base.model_copy(
        update={
            "source": "oidc",
            "fresh": fresh,
            "name": display_name({**claims, "sub": principal.sub}) if claims else principal.name,
            "username": claims.get("preferred_username"),
            "given_name": claims.get("given_name"),
            "family_name": claims.get("family_name"),
            "email": claims.get("email") or principal.email or None,
            "email_verified": claims.get("email_verified"),
            "locale": claims.get("locale"),
            "zoneinfo": claims.get("zoneinfo"),
            "phone_number": claims.get("phone_number"),
            "phone_number_verified": claims.get("phone_number_verified"),
            "groups": list(claims.get("groups") or []),
            "issuer": state.oidc.issuer,
            "account_url": settings.account_url,
            "signed_in_at": _epoch(claims.get("auth_time")),
            "updated_at": _epoch(claims.get("updated_at")),
        }
    )


@router.get("/settings", response_model=PersonalSettings)
async def get_settings(
    request: Request, principal: CurrentPrincipal, state: State
) -> PersonalSettings:
    return await _settings(request, state, principal)


@router.patch("/settings", response_model=PersonalSettings)
async def patch_settings(
    body: SettingsPatch,
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    state: State,
) -> PersonalSettings:
    changes = body.model_dump(exclude_unset=True)
    if changes.get("default_model"):
        try:
            offered = await state.llm.models()
        except LLMError as exc:
            raise WorkError.of(Source.LLM, exc.code, Path.MODEL_LIST, detail=exc.detail) from exc
        if changes["default_model"] not in offered:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="model_not_allowed")
    current = await preferences.load(state.db.sessionmaker, principal.sub)
    try:
        updated = PersonalSettings.model_validate(current.model_dump() | changes)
    except ValidationError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_settings"
        ) from exc
    if state.prefs is None:
        await preferences.save(state.db.sessionmaker, principal.sub, updated)
        return updated
    # Language and appearance go to `prefs` first; a refusal leaves everything as it was.
    shared = {key: changes.pop(key) for key in ("locale", "theme") if key in changes}
    if shared:
        language: LanguageSetting | None = None
        if "locale" in shared:
            language = "browser" if updated.locale == "auto" else updated.locale
        set_cookie = await state.prefs.set_settings(
            principal, language=language, theme=updated.theme if "theme" in shared else None
        )
        add_ui_cookie(response, state.settings, set_cookie)
    # work-db keeps its own `locale` and `theme`: they are no longer the person's choice.
    local = current.model_copy(update={k: getattr(updated, k) for k in changes})
    if changes:
        await preferences.save(state.db.sessionmaker, principal.sub, local)
    return await _settings(request, state, principal, written=bool(shared))


async def _dashboard(state: AppState, principal: Principal) -> DashboardOut:
    own = await dashboard.load(state.db.sessionmaker, principal.sub)
    if own is not None:
        return DashboardOut(widgets=own.widgets, customized=True)
    offered = await state.widgets.offered(principal) if state.widgets is not None else []
    default = dashboard.default_dashboard(
        mail=state.mail is not None,
        catalog=[(o.widget.entry_id, o.widget.widget_id) for o in offered],
    )
    return DashboardOut(widgets=default.widgets, customized=False)


@router.get("/dashboard", response_model=DashboardOut)
async def get_dashboard(principal: CurrentPrincipal, state: State) -> DashboardOut:
    """The start page: the person's own layout, or the default while they keep it."""
    return await _dashboard(state, principal)


@router.put("/dashboard", response_model=DashboardOut)
async def put_dashboard(body: Dashboard, principal: CurrentPrincipal, state: State) -> DashboardOut:
    await dashboard.save(state.db.sessionmaker, principal.sub, body)
    return DashboardOut(widgets=body.widgets, customized=True)


@router.delete("/dashboard", response_model=DashboardOut)
async def reset_dashboard(principal: CurrentPrincipal, state: State) -> DashboardOut:
    """Back to the default start page."""
    await dashboard.delete(state.db.sessionmaker, principal.sub)
    return await _dashboard(state, principal)


@router.get("/export")
async def export(principal: CurrentPrincipal, state: State) -> StreamingResponse:
    """Everything the workplace stores about the person, as one JSON file
    (`papaia.work-export/1`, the document papaia Me exports, here with every file)."""
    person = {"sub": principal.sub, "name": principal.name, "email": principal.email}
    body = await export_stream(state.db.sessionmaker, principal.sub, person=person)
    filename = f"papaia-work-export-{datetime.now(UTC).date().isoformat()}.json"
    return StreamingResponse(
        body,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
