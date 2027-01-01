"""Server-side sessions in work-db. The browser only holds an opaque cookie."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import WebSession, as_utc, utcnow
from work_bff.security import Crypto, hash_token, new_token

logger = logging.getLogger(__name__)

# last_seen_at is written at most this often, so reads do not turn into writes.
_TOUCH_INTERVAL = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class Principal:
    """The signed-in person as the API sees it."""

    session_id_hash: str
    sub: str
    name: str
    email: str
    roles: tuple[str, ...]
    csrf_token: str
    created_at: datetime
    expires_at: datetime
    # When the session is checked with the identity provider again; None: never (dev sign-in).
    refresh_at: datetime | None = None

    def refresh_due(self, now: datetime) -> bool:
        return self.refresh_at is not None and as_utc(self.refresh_at) <= now


class SessionStore:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        crypto: Crypto,
        *,
        max_age: int,
        idle_timeout: int,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._crypto = crypto
        self._max_age = timedelta(seconds=max_age)
        self._idle = timedelta(seconds=idle_timeout)
        self._on_end: list[Callable[[str], None]] = []

    def on_end(self, listener: Callable[[str], None]) -> None:
        """Call `listener` with the subject whenever one of a person's sessions ends here:
        signed out, ended by back-channel logout or by the identity provider, or expired."""
        self._on_end.append(listener)

    def _ended(self, subs: Iterable[str]) -> None:
        for sub in sorted(set(subs)):
            for listener in self._on_end:
                try:
                    listener(sub)
                except Exception:
                    logger.exception("a listener for ended sessions failed")

    async def create(
        self,
        *,
        sub: str,
        name: str,
        email: str,
        roles: list[str],
        tokens: dict[str, Any] | None,
        sid: str | None = None,
        refresh_at: datetime | None = None,
    ) -> str:
        """Store a new session and return the cookie value."""
        cookie = new_token()
        now = utcnow()
        row = WebSession(
            id_hash=hash_token(cookie),
            sub=sub,
            name=name,
            email=email,
            roles=roles,
            csrf_token=new_token(),
            tokens=self._crypto.encrypt_json(tokens) if tokens else None,
            sid=sid,
            refresh_at=refresh_at,
            created_at=now,
            last_seen_at=now,
            expires_at=now + self._max_age,
        )
        async with self._sessionmaker() as db, db.begin():
            await db.execute(delete(WebSession).where(WebSession.expires_at < now))
            db.add(row)
        return cookie

    async def resolve(self, cookie: str | None, *, touch: bool = True) -> Principal | None:
        if not cookie:
            return None
        return await self.load(hash_token(cookie), touch=touch)

    async def load(self, id_hash: str, *, touch: bool = False) -> Principal | None:
        """The session with this hash while it is valid; an expired one is deleted."""
        now = utcnow()
        expired: str | None = None
        principal: Principal | None = None
        async with self._sessionmaker() as db, db.begin():
            row = await db.get(WebSession, id_hash)
            if row is None:
                return None
            if as_utc(row.expires_at) <= now or as_utc(row.last_seen_at) + self._idle <= now:
                expired = row.sub
                await db.delete(row)
            else:
                if touch and now - as_utc(row.last_seen_at) > _TOUCH_INTERVAL:
                    row.last_seen_at = now
                principal = Principal(
                    session_id_hash=row.id_hash,
                    sub=row.sub,
                    name=row.name,
                    email=row.email,
                    roles=tuple(row.roles or ()),
                    csrf_token=row.csrf_token,
                    created_at=as_utc(row.created_at),
                    expires_at=as_utc(row.expires_at),
                    refresh_at=as_utc(row.refresh_at) if row.refresh_at else None,
                )
        if expired is not None:
            self._ended([expired])
        return principal

    async def tokens(self, session_id_hash: str) -> dict[str, Any]:
        async with self._sessionmaker() as db:
            value = await db.scalar(
                select(WebSession.tokens).where(WebSession.id_hash == session_id_hash)
            )
        if not value:
            return {}
        return self._crypto.decrypt_json(value) or {}

    async def refreshed(
        self,
        session_id_hash: str,
        *,
        tokens: dict[str, Any],
        name: str,
        email: str,
        roles: list[str],
        refresh_at: datetime | None,
    ) -> None:
        """New tokens from the identity provider, with the roles and names they carry."""
        await self._change(
            session_id_hash,
            tokens=self._crypto.encrypt_json(tokens),
            name=name,
            email=email,
            roles=roles,
            refresh_at=refresh_at,
        )

    async def update_profile(
        self, session_id_hash: str, *, profile: dict[str, Any], name: str, email: str
    ) -> None:
        """The profile read from the userinfo endpoint, kept for the menu and as a fallback.

        Only the profile inside the stored tokens is replaced, under a row lock, so a refresh
        running at the same time does not lose its new tokens.
        """
        async with self._sessionmaker() as db, db.begin():
            row = await db.scalar(
                select(WebSession).where(WebSession.id_hash == session_id_hash).with_for_update()
            )
            if row is None:
                return
            tokens = (self._crypto.decrypt_json(row.tokens) if row.tokens else None) or {}
            row.tokens = self._crypto.encrypt_json({**tokens, "profile": profile})
            row.name = name
            row.email = email

    async def postpone_refresh(self, session_id_hash: str, until: datetime) -> None:
        """The identity provider could not be asked: keep the session and try again later."""
        await self._change(session_id_hash, refresh_at=until)

    async def _change(self, session_id_hash: str, **values: Any) -> None:
        async with self._sessionmaker() as db, db.begin():
            row = await db.get(WebSession, session_id_hash)
            if row is None:
                return
            for key, value in values.items():
                setattr(row, key, value)

    async def destroy(self, session_id_hash: str) -> None:
        match = WebSession.id_hash == session_id_hash
        async with self._sessionmaker() as db, db.begin():
            subs = list(await db.scalars(select(WebSession.sub).where(match)))
            await db.execute(delete(WebSession).where(match))
        self._ended(subs)

    async def end_for_logout(self, *, sub: str | None, sid: str | None) -> int:
        """Back-channel logout: end the sessions of the identity provider's session `sid`, or
        every session of `sub` when the logout token names no session. Returns how many."""
        if sid:
            conditions = [WebSession.sid == sid]
            if sub:
                conditions.append(WebSession.sub == sub)
        elif sub:
            conditions = [WebSession.sub == sub]
        else:
            return 0
        async with self._sessionmaker() as db, db.begin():
            subs = list(await db.scalars(select(WebSession.sub).where(*conditions)))
            result = await db.execute(delete(WebSession).where(*conditions))
        self._ended(subs)
        return int(getattr(result, "rowcount", 0) or 0)
