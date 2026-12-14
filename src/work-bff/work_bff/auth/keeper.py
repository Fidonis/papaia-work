"""Keeps a session in step with the identity provider.

The access token is refreshed when it runs out. The refresh carries the person's current roles
and names into the session, and a session the identity provider has ended (signed out there,
expired, ended by an administrator, account disabled) ends here too.
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from work_bff.auth.oidc import Identity, OIDCClient, OIDCError, SessionEnded
from work_bff.auth.sessions import Principal, SessionStore
from work_bff.db import utcnow

logger = logging.getLogger(__name__)

# Refresh this long before the access token runs out, so a stored token is never stale.
REFRESH_LEEWAY = timedelta(seconds=30)
# The identity provider could not be reached: keep the session and ask again after this long.
RETRY_AFTER = timedelta(seconds=60)


def refresh_time(identity: Identity) -> datetime | None:
    """When a session with these tokens is checked again; None without a refresh token."""
    if not identity.refresh_token:
        return None
    return datetime.fromtimestamp(identity.access_expires_at, UTC) - REFRESH_LEEWAY


def stored_tokens(identity: Identity, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """The tokens to store. The time of the sign-in is only in the first id token, so it is
    carried over when a refreshed id token does not repeat it."""
    tokens = identity.tokens()
    old_profile = (previous or {}).get("profile")
    if isinstance(old_profile, dict) and "auth_time" in old_profile:
        tokens["profile"] = {"auth_time": old_profile["auth_time"], **identity.profile}
    return tokens


class SessionKeeper:
    def __init__(self, sessions: SessionStore, oidc: OIDCClient) -> None:
        self._sessions = sessions
        self._oidc = oidc
        # One lock per session, so parallel requests refresh once; a lock goes when unused.
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

    def _lock(self, session_id_hash: str) -> asyncio.Lock:
        lock = self._locks.get(session_id_hash)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[session_id_hash] = lock
        return lock

    async def keep_fresh(self, principal: Principal) -> Principal | None:
        """The principal after a refresh, or None when the session has ended."""
        async with self._lock(principal.session_id_hash):
            # Another request may have refreshed the session while this one waited.
            current = await self._sessions.load(principal.session_id_hash)
            if current is None or not current.refresh_due(utcnow()):
                return current
            tokens = await self._sessions.tokens(current.session_id_hash)
            refresh_token = tokens.get("refresh_token")
            if not refresh_token:
                return current
            try:
                identity = await self._oidc.refresh(
                    refresh_token=str(refresh_token),
                    sub=current.sub,
                    previous_id_token=str(tokens.get("id_token") or ""),
                )
            except SessionEnded:
                logger.info("session ended by the identity provider")
                await self._sessions.destroy(current.session_id_hash)
                return None
            except OIDCError as exc:
                logger.warning("session could not be refreshed, trying again later: %s", exc)
                until = utcnow() + RETRY_AFTER
                await self._sessions.postpone_refresh(current.session_id_hash, until)
                return replace(current, refresh_at=until)

            refresh_at = refresh_time(identity)
            await self._sessions.refreshed(
                current.session_id_hash,
                tokens=stored_tokens(identity, tokens),
                name=identity.name,
                email=identity.email,
                roles=identity.roles,
                refresh_at=refresh_at,
            )
            return replace(
                current,
                name=identity.name,
                email=identity.email,
                roles=tuple(identity.roles),
                refresh_at=refresh_at,
            )


class NoAccessToken(Exception):
    """The session holds no usable access token.

    `reason` is `session_ended` (the session is gone or the identity provider ended it) or
    `no_token` (a session without tokens, such as the development sign-in).
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


async def session_access_token(
    sessions: SessionStore, keeper: SessionKeeper | None, principal: Principal
) -> str:
    """The session's access token, refreshed first when it is due; the subject token of a
    token exchange and the token passed on in the mode `forward`."""
    current = await sessions.load(principal.session_id_hash)
    if current is None:
        raise NoAccessToken("session_ended")
    if keeper is not None and current.refresh_due(utcnow()):
        refreshed = await keeper.keep_fresh(current)
        if refreshed is None:
            raise NoAccessToken("session_ended")
    tokens = await sessions.tokens(principal.session_id_hash)
    token = tokens.get("access_token")
    if not token:
        raise NoAccessToken("no_token")
    return str(token)
