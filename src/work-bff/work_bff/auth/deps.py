"""Request guards: the signed-in person and the CSRF check for changing requests."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from work_bff.auth.sessions import Principal
from work_bff.db import utcnow
from work_bff.security import tokens_equal
from work_bff.state import AppState, get_state

CSRF_HEADER = "X-CSRF-Token"
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


async def current_principal(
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
    if state.settings.user_role not in principal.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="missing_role")
    if request.method not in _SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not sent or not tokens_equal(sent, principal.csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="csrf_failed")
    return principal


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]
