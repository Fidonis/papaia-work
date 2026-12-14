"""/auth/login, /auth/callback, /auth/logout and /auth/backchannel-logout."""

from __future__ import annotations

import html
import logging
import secrets
from typing import Annotated
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from work_bff.auth.deps import read_form_post
from work_bff.auth.keeper import refresh_time, stored_tokens
from work_bff.auth.oidc import OIDCError
from work_bff.auth.sessions import Principal
from work_bff.frame.routes import SIGNED_OUT_PATH
from work_bff.state import AppState, get_state

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

_LOGIN_TTL = 600
# A logout token is a few hundred bytes; anything far larger is not one.
_LOGOUT_BODY_MAX = 16 * 1024

State = Annotated[AppState, Depends(get_state)]


def safe_next(value: str | None) -> str:
    """Only paths of this site: no scheme, no host, no backslash tricks."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    return value


def _set_cookie(response: Response, state: AppState, name: str, value: str, max_age: int) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        path="/",
        secure=state.settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


@router.get("/login")
async def login(state: State, next: str | None = None) -> Response:
    target = safe_next(next)
    settings = state.settings

    if settings.auth_mode == "dev":
        cookie = await state.sessions.create(
            sub=settings.dev_user_sub,
            name=settings.dev_user_name,
            email=settings.dev_user_email,
            roles=[settings.user_role, *settings.dev_role_list],
            tokens=None,
        )
        response = RedirectResponse(target, status_code=303)
        _set_cookie(response, state, settings.session_cookie_name, cookie, settings.session_max_age)
        return response

    if state.oidc is None:
        raise RuntimeError("OIDC client missing although WORK_AUTH_MODE=oidc")
    try:
        request = await state.oidc.login_request()
    except OIDCError:
        logger.exception("sign-in could not start")
        return _page(503, "Anmeldung derzeit nicht möglich", "Sign-in is not available right now.")
    pending = state.crypto.encrypt_json(
        {
            "state": request.state,
            "nonce": request.nonce,
            "verifier": request.code_verifier,
            "next": target,
        }
    )
    response = RedirectResponse(request.url, status_code=303)
    _set_cookie(response, state, settings.login_cookie_name, pending, _LOGIN_TTL)
    return response


@router.get("/callback")
async def callback(
    request: Request,
    state: State,
    code: str | None = None,
    error: str | None = None,
) -> Response:
    settings = state.settings
    if state.oidc is None:
        return RedirectResponse("/", status_code=303)
    # Read directly: the parameter name "state" is taken by the app state dependency.
    returned_state = request.query_params.get("state")
    raw = request.cookies.get(settings.login_cookie_name)
    pending = state.crypto.decrypt_json(raw, ttl=_LOGIN_TTL) if raw else None

    def failed(status: int, de: str, en: str) -> Response:
        response = _page(status, de, en, retry=True)
        response.delete_cookie(settings.login_cookie_name, path="/")
        return response

    if error:
        logger.info("identity provider returned error=%s", error)
        return failed(400, "Die Anmeldung wurde abgebrochen.", "Sign-in was cancelled.")
    if not pending or not code or not returned_state:
        return failed(400, "Die Anmeldung ist abgelaufen.", "The sign-in has expired.")
    if not secrets.compare_digest(str(pending.get("state", "")), returned_state):
        return failed(400, "Die Anmeldung ist ungültig.", "The sign-in is not valid.")

    try:
        identity = await state.oidc.exchange_code(
            code=code,
            code_verifier=str(pending["verifier"]),
            nonce=str(pending["nonce"]),
        )
    except OIDCError:
        logger.exception("sign-in failed")
        return failed(502, "Die Anmeldung ist fehlgeschlagen.", "Sign-in failed.")

    if settings.user_role not in identity.roles:
        logger.info("sign-in refused: role %s missing", settings.user_role)
        logout = await state.oidc.logout_url(
            id_token=identity.id_token, post_logout_redirect_uri=settings.public_url + "/"
        )
        refused = _page(
            403,
            "Ihr Konto hat keinen Zugang zum Arbeitsplatz.",
            "Your account has no access to the workplace.",
            logout_url=logout,
        )
        refused.delete_cookie(settings.login_cookie_name, path="/")
        return refused

    cookie = await state.sessions.create(
        sub=identity.sub,
        name=identity.name,
        email=identity.email,
        roles=identity.roles,
        tokens=stored_tokens(identity),
        sid=identity.sid,
        refresh_at=refresh_time(identity),
    )
    await _load_preferences(state, cookie)
    response = RedirectResponse(safe_next(str(pending.get("next"))), status_code=303)
    response.delete_cookie(settings.login_cookie_name, path="/")
    _set_cookie(response, state, settings.session_cookie_name, cookie, settings.session_max_age)
    return response


async def _load_preferences(state: AppState, cookie: str) -> None:
    """Read the person's language, appearance and time zone from `prefs` into the new session;
    never in the way of the sign-in (the first document reads them otherwise)."""
    if state.prefs is None:
        return
    try:
        principal = await state.sessions.resolve(cookie)
        if principal is not None:
            await state.prefs.load(principal)
    except Exception:
        logger.exception("preferences not read at sign-in")


@router.post("/logout")
async def logout(request: Request, state: State) -> Response:
    """End the session here and at the identity provider.

    The account menu of the kit's frame (and the profile and settings pages) post a form with
    `pk_csrf` and get `303` to the identity provider's sign-out, which returns to
    `/_kit/signed-out` (the identity provider's client has to allow that address as
    post-logout redirect); without an identity provider `303` goes there directly.
    """
    post = await read_form_post(request, state, frozenset())
    target = await _end_session(state, post.principal)
    response = RedirectResponse(target, status_code=303)
    response.delete_cookie(state.settings.session_cookie_name, path="/")
    return response


async def _end_session(state: AppState, principal: Principal) -> str:
    """Delete the session; the identity provider's sign-out returning to the page after
    signing out, or that page itself without one."""
    tokens = await state.sessions.tokens(principal.session_id_hash)
    await state.sessions.destroy(principal.session_id_hash)
    if state.oidc is None:
        return SIGNED_OUT_PATH
    id_token = tokens.get("id_token")
    url = await state.oidc.logout_url(
        id_token=str(id_token) if id_token else None,
        post_logout_redirect_uri=state.settings.public_url + SIGNED_OUT_PATH,
    )
    return url or SIGNED_OUT_PATH


@router.post("/backchannel-logout", include_in_schema=False)
async def backchannel_logout(request: Request, state: State) -> Response:
    """The identity provider ends a session (OpenID Connect Back-Channel Logout 1.0): the person
    signed out there or in another application, or an administrator ended the session."""
    headers = {"Cache-Control": "no-store"}

    def refused(description: str) -> Response:
        return JSONResponse(
            {"error": "invalid_request", "error_description": description},
            status_code=400,
            headers=headers,
        )

    if state.oidc is None:
        return refused("back-channel logout needs WORK_AUTH_MODE=oidc")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > _LOGOUT_BODY_MAX:
            return refused("request too large")
    values = parse_qs(body.decode("utf-8", errors="replace")).get("logout_token", [])
    if len(values) != 1:
        return refused("logout_token missing")
    try:
        logout = await state.oidc.verify_logout_token(values[0])
    except OIDCError as exc:
        logger.info("back-channel logout refused: %s", exc)
        return refused("logout_token not valid")
    ended = await state.sessions.end_for_logout(sub=logout.sub, sid=logout.sid)
    logger.info("back-channel logout ended %d session(s)", ended)
    return Response(status_code=200, headers=headers)


def _page(
    status: int,
    de: str,
    en: str,
    *,
    retry: bool = False,
    logout_url: str | None = None,
) -> HTMLResponse:
    links = []
    if retry:
        links.append('<a href="/auth/login">Erneut anmelden · Sign in again</a>')
    if logout_url:
        links.append(f'<a href="{html.escape(logout_url)}">Abmelden · Sign out</a>')
    body = f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>papaia Arbeitsplatz</title>
<style>body{{font:15px/1.5 system-ui,sans-serif;max-width:36rem;margin:15vh auto;padding:0 1rem;
color:#07070a}}h1{{font-size:1.25rem}}p.en{{color:#5f5f6b}}a{{color:#1b5e8c;margin-right:1rem}}</style>
</head><body><h1>papaia Arbeitsplatz</h1><p>{html.escape(de)}</p>
<p class="en" lang="en">{html.escape(en)}</p><p>{" ".join(links)}</p></body></html>"""
    return HTMLResponse(body, status_code=status)
