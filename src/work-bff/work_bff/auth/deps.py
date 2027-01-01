"""Request guards: the signed-in person, the CSRF check of the API and the forms of the frame.

- `session_principal`: a valid session, kept in step with the identity provider; no role, no
  CSRF check. The frame's own forms use it, which a person without the workplace's role also
  sees.
- `current_principal`: the API. The workplace's role, and `X-CSRF-Token` on changing requests.
- `form_principal`: the frame's forms (`application/x-www-form-urlencoded`). The session, the
  field `pk_csrf` with the session's CSRF token, and no field the form does not have.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import parse_qsl

from fastapi import Depends, HTTPException, Request, status

from work_bff.auth.sessions import Principal
from work_bff.db import utcnow
from work_bff.errors import Target, WorkError
from work_bff.security import tokens_equal
from work_bff.state import AppState, get_state

CSRF_HEADER = "X-CSRF-Token"
CSRF_FIELD = "pk_csrf"
FORM_TYPE = "application/x-www-form-urlencoded"
# A form the person cannot correct by other input: they only press the frame's buttons.
FORM_REFUSED = Target("PK-INPUT-001", 400)
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# A form of the frame carries the token and one short value; anything far larger is not one.
_FORM_MAX_BYTES = 4096
_FORM_MAX_FIELDS = 8


async def session_principal(
    request: Request, state: Annotated[AppState, Depends(get_state)]
) -> Principal:
    cookie = request.cookies.get(state.settings.session_cookie_name)
    principal = await state.sessions.resolve(cookie)
    if principal is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="not_signed_in")
    # The access token ran out: ask the identity provider whether the session still stands.
    if state.keeper is not None and principal.refresh_due(utcnow()):
        principal = await state.keeper.keep_fresh(principal)
        if principal is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="session_ended")
    return principal


async def current_principal(
    request: Request, state: Annotated[AppState, Depends(get_state)]
) -> Principal:
    principal = await session_principal(request, state)
    if state.settings.user_role not in principal.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="missing_role")
    if request.method not in _SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not sent or not tokens_equal(sent, principal.csrf_token):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="csrf_failed")
    return principal


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


async def watching_principal(
    request: Request, state: Annotated[AppState, Depends(get_state)]
) -> Principal:
    """For what an open page reads again and again by itself. That is no activity of the person: it
    neither prolongs the session here nor the one at the identity provider."""
    cookie = request.cookies.get(state.settings.session_cookie_name)
    principal = await state.sessions.resolve(cookie, touch=False)
    if principal is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="not_signed_in")
    if state.settings.user_role not in principal.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="missing_role")
    return principal


WatchingPrincipal = Annotated[Principal, Depends(watching_principal)]


@dataclass(frozen=True, slots=True)
class FormPost:
    """A form of the frame: who sent it and its fields without `pk_csrf`, each at most once."""

    principal: Principal
    values: Mapping[str, str]


def is_form_post(request: Request) -> bool:
    media_type = request.headers.get("content-type", "").split(";", 1)[0]
    return media_type.strip().lower() == FORM_TYPE


async def _form_fields(request: Request) -> list[tuple[str, str]]:
    if not is_form_post(request):
        raise WorkError(FORM_REFUSED, internal="form:content_type")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > _FORM_MAX_BYTES:
            raise WorkError(FORM_REFUSED, internal="form:too_large")
    try:
        return parse_qsl(
            body.decode("utf-8"),
            keep_blank_values=True,
            strict_parsing=True,
            errors="strict",
            max_num_fields=_FORM_MAX_FIELDS,
        )
    except ValueError:  # also UnicodeDecodeError
        raise WorkError(FORM_REFUSED, internal="form:malformed") from None


async def read_form_post(request: Request, state: AppState, fields: frozenset[str]) -> FormPost:
    """The session, then the token, then the fields: `fields` names the ones the form has."""
    principal = await session_principal(request, state)
    pairs = await _form_fields(request)
    tokens = [value for name, value in pairs if name == CSRF_FIELD]
    if len(tokens) != 1 or not tokens[0] or not tokens_equal(tokens[0], principal.csrf_token):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="csrf_failed")
    values: dict[str, str] = {}
    for name, value in pairs:
        if name == CSRF_FIELD:
            continue
        if name not in fields or name in values:
            raise WorkError(FORM_REFUSED, internal="form:field", detail="unknown or repeated")
        values[name] = value
    return FormPost(principal, values)


def form_principal(*fields: str) -> Callable[..., Awaitable[FormPost]]:
    """A dependency for a form of the frame with the fields `fields` besides `pk_csrf`."""
    known = frozenset(fields)
    if CSRF_FIELD in known:
        raise ValueError(f"{CSRF_FIELD} is always checked; do not list it")

    async def principal_with_form(
        request: Request, state: Annotated[AppState, Depends(get_state)]
    ) -> FormPost:
        return await read_form_post(request, state, known)

    return principal_with_form
