"""The signed-in person: who they are, their settings and an export of their data."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import ValidationError

from work_bff import dashboard, preferences
from work_bff.api.schemas import DashboardOut, MailInfo, McpInfo, Me, MePages, Profile
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.oidc import OIDCError, display_name, profile_claims
from work_bff.dashboard import Dashboard
from work_bff.engine.llm import LLMError
from work_bff.errors import Path, Source, WorkError
from work_bff.frame.routes import me_page
from work_bff.me.data import export_document
from work_bff.preferences import PersonalSettings, SettingsPatch
from work_bff.state import AppState, get_state

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/me", tags=["me"])
State = Annotated[AppState, Depends(get_state)]

# Roles every account of the identity provider has; they say nothing about the person.
_TECHNICAL_ROLES = frozenset({"offline_access", "uma_authorization"})


@router.get("", response_model=Me)
async def me(principal: CurrentPrincipal, state: State) -> Me:
    return Me(
        sub=principal.sub,
        name=principal.name,
        email=principal.email,
        roles=list(principal.roles),
        csrf_token=principal.csrf_token,
        partner_name=state.settings.partner_name,
        settings=await preferences.load(state.db.sessionmaker, principal.sub),
        me_url=state.settings.me_url or None,
        me_pages=_me_pages(state),
        mail=MailInfo(
            enabled=state.mail is not None,
            outlook=state.mail is not None and state.mail.microsoft is not None,
            plaintext=state.settings.mail_allow_plaintext,
        ),
        admin=state.settings.admin_role in principal.roles,
        mcp=McpInfo(
            credentials=state.mcp.credentials is not None,
            max_tools=state.settings.mcp_max_tools,
            warn_tools=state.settings.mcp_warn_tools,
        )
        if state.mcp is not None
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
async def get_settings(principal: CurrentPrincipal, state: State) -> PersonalSettings:
    return await preferences.load(state.db.sessionmaker, principal.sub)


@router.patch("/settings", response_model=PersonalSettings)
async def patch_settings(
    body: SettingsPatch, principal: CurrentPrincipal, state: State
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
    await preferences.save(state.db.sessionmaker, principal.sub, updated)
    return updated


async def _dashboard(state: AppState, sub: str) -> DashboardOut:
    own = await dashboard.load(state.db.sessionmaker, sub)
    if own is not None:
        return DashboardOut(widgets=own.widgets, customized=True)
    default = dashboard.default_dashboard(mail=state.mail is not None)
    return DashboardOut(widgets=default.widgets, customized=False)


@router.get("/dashboard", response_model=DashboardOut)
async def get_dashboard(principal: CurrentPrincipal, state: State) -> DashboardOut:
    """The start page: the person's own layout, or the default while they keep it."""
    return await _dashboard(state, principal.sub)


@router.put("/dashboard", response_model=DashboardOut)
async def put_dashboard(body: Dashboard, principal: CurrentPrincipal, state: State) -> DashboardOut:
    await dashboard.save(state.db.sessionmaker, principal.sub, body)
    return DashboardOut(widgets=body.widgets, customized=True)


@router.delete("/dashboard", response_model=DashboardOut)
async def reset_dashboard(principal: CurrentPrincipal, state: State) -> DashboardOut:
    """Back to the default start page."""
    await dashboard.delete(state.db.sessionmaker, principal.sub)
    return await _dashboard(state, principal.sub)


@router.get("/export")
async def export(principal: CurrentPrincipal, state: State) -> Response:
    """Everything the workplace stores about the person, as one JSON file
    (`papaia.work-export/1`, the same document papaia Me exports)."""
    person = {"sub": principal.sub, "name": principal.name, "email": principal.email}
    document = await export_document(state.db.sessionmaker, principal.sub, person=person)
    body = json.dumps(document, ensure_ascii=False, indent=2)
    filename = f"papaia-work-export-{datetime.now(UTC).date().isoformat()}.json"
    return Response(
        content=body,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
