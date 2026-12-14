"""Language, appearance and time zone from the core service `prefs` (papaia-kit `ui.prefs`).

With `WORK_PREFS_URL` and the sign-in of the identity provider, `prefs` is the one source of the
frame's language, appearance and time zone, as for every module of the platform (interface spec
3.3): a change in the workplace shows in papaia Me and the manager, and a change there shows in
the workplace.

- **Reading.** The first page of a session reads `GET /api/v1/preferences/me` and keeps the
  values for that session in memory (the kit's `current_preferences` with nothing held yet, as
  at `load_on_login`). Before every later page the etag of the cookie `pk_ui` is compared with
  them, and `prefs` is read again when another module changed a value. A cookie of another
  module's host only (a platform without a cookie domain) never reaches the workplace, so the
  values are also read again at the first page after `REREAD_AFTER` seconds.
- **Writing.** The forms `/_kit/appearance` and `/_kit/language` send `PUT .../me` with
  `If-Match` (the kit's `write_preferences`) and set `pk_ui` for `WORK_PREFS_COOKIE_DOMAIN`, else
  for the workplace's host. Each attempt leaves one `papaia.audit/1` row in the outbox, with the
  field name and never the value. A refusal is an error answer and never a value only the
  workplace keeps: `prefs` or the identity provider refusing the workplace's client (no
  confirmed write pairing `papaia-work -> papaia-prefs`) answers "not set up" (`errors.TABLE`).
- **Token.** Every call carries the person's own token, exchanged for the audience
  `papaia-prefs` with the workplace's client (the kit's exchange client, which caches it per
  person); the workplace holds no right of its own in `prefs`.

`prefs` that cannot be read never stops a page: it renders with the values held for the session,
else with the personal settings in work-db, and `prefs` is left alone for that person for
`RETRY_AFTER` seconds. The values read or written are copied to the personal settings, so that
fallback shows the person's last values.
"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final, cast
from zoneinfo import ZoneInfo

import anyio
from papaia_kit.correlation import new_correlation_id
from papaia_kit.errors import ErrorClass
from papaia_kit.exchange import ExchangeError
from papaia_kit.ui.prefs import (
    AUDIENCE,
    SESSION_KEY,
    Preferences,
    PreferencesClient,
    PreferencesError,
    WriteResult,
    appearance_change,
    current_preferences,
    language_change,
    parse_preferences,
    parse_ui_cookie,
    rendering,
    write_preferences,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff import preferences
from work_bff.audit import WRITER, WorkAudit
from work_bff.auth.exchange import TokenExchange
from work_bff.auth.keeper import SessionKeeper
from work_bff.auth.sessions import Principal, SessionStore
from work_bff.correlation import current_correlation_id
from work_bff.db import utcnow
from work_bff.errors import Source, WorkError
from work_bff.frame.preferences import (
    Appearance,
    FramePreferences,
    LanguageSetting,
    LocalPreferences,
    Theme,
)
from work_bff.frame.texts import Lang

logger = logging.getLogger(__name__)

# Seconds `prefs` is left alone for a person after it could not be read.
RETRY_AFTER: Final = 30.0
# Seconds after which a page reads the values again, whatever `pk_ui` says.
REREAD_AFTER: Final = 60.0
# Seconds of one call to `prefs`.
TIMEOUT: Final = 5.0
# Sessions whose values are held; the least recently used goes first.
MAX_SESSIONS: Final = 4096
_MAX_RESTING = 1024
# The identity provider refused the exchange for the audience itself (kit reason).
_REFUSED_BY_PROVIDER = "exchange_refused"
# The reason of a refusal because the workplace's own session has no usable token.
_SESSION = "session"


@dataclass(slots=True)
class _Held:
    """What the workplace holds of one session: the kit's session entry and when it was read."""

    sub: str
    # The kit's session mapping; it holds the values under `SESSION_KEY`.
    session: dict[str, Any] = field(default_factory=dict)
    read_at: float = float("-inf")
    # The etag of the `pk_ui` cookie the values were last read for: the same cookie does not
    # cause another read (a cookie of the workplace's host can trail a change made elsewhere).
    seen_etag: str | None = None


class _ReadNeeded(Exception):
    """The values held are missing or stale: `prefs` has to be read."""


def _no_token() -> str:
    raise _ReadNeeded


def _held_values(held: _Held) -> Preferences | None:
    try:
        return parse_preferences(held.session.get(SESSION_KEY))
    except PreferencesError:
        return None


def _correlation_id() -> str:
    return current_correlation_id() or new_correlation_id()


class PlatformPreferences:
    """`prefs` as the frame's source, shared by every request; `bind` gives a request's source."""

    def __init__(
        self,
        *,
        client: PreferencesClient,
        exchange: TokenExchange,
        sessions: SessionStore,
        keeper: SessionKeeper | None,
        sessionmaker: async_sessionmaker[AsyncSession],
        audit: WorkAudit,
        azp: str,
        cookie_domain: str | None,
        time_zone: str,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._exchange = exchange
        self._sessions = sessions
        self._keeper = keeper
        self._sessionmaker = sessionmaker
        self._audit = audit
        self._azp = azp
        self._domain = cookie_domain or None
        self._local = LocalPreferences(sessionmaker, time_zone=time_zone)
        self._clock = clock
        self._held: OrderedDict[str, _Held] = OrderedDict()
        # person (`sub`) -> clock time before which `prefs` is not asked again
        self._resting: dict[str, float] = {}

    def bind(self, cookie_header: str | None) -> BoundPreferences:
        """The source for one request, with its `Cookie` header (for `pk_ui`)."""
        return BoundPreferences(self, cookie_header)

    def signed_out(self, sub: str) -> None:
        """One of the person's sessions ended: drop every value held for them."""
        for key in [key for key, held in self._held.items() if held.sub == sub]:
            del self._held[key]
        self._resting.pop(sub, None)

    # --- reading ------------------------------------------------------------------------------

    async def current(
        self, principal: Principal, *, cookie_header: str | None, accept_language: str | None
    ) -> FramePreferences:
        found = await self._read(principal, cookie_header)
        if found is None:
            return await self._local.current(principal, accept_language=accept_language)
        shown = rendering(found, accept_language=accept_language)
        return FramePreferences(
            cast(Lang, shown.lang),
            cast(LanguageSetting, shown.language_setting),
            cast(Theme, shown.theme),
            ZoneInfo(shown.time_zone),
        )

    async def _read(self, principal: Principal, cookie_header: str | None) -> Preferences | None:
        held = self._entry(principal)
        cookie = parse_ui_cookie(cookie_header)
        if cookie is not None and cookie.etag == held.seen_etag:
            # Read for this cookie already: what it names is no reason to read again.
            cookie_header = None
        last = _held_values(held)
        cid = _correlation_id()
        if last is not None and self._clock() - held.read_at < REREAD_AFTER:
            try:
                # Without a reason to read, the kit answers from the values held and asks for no
                # token.
                return current_preferences(
                    held.session,
                    cookie_header,
                    client=self._client,
                    token=_no_token,
                    correlation_id=cid,
                )
            except _ReadNeeded:
                pass
        if self._is_resting(principal.sub):
            return last
        token = await self._token(principal, cid)
        try:
            found = await anyio.to_thread.run_sync(
                lambda: self._client.get(token(), correlation_id=cid)
            )
        except PreferencesError as exc:
            logger.warning(
                "preferences not read: %s (%s) correlation_id=%s", exc.error_class, exc.reason, cid
            )
            self._rest(principal.sub)
            return last
        held.session[SESSION_KEY] = found.to_session()
        held.read_at = self._clock()
        held.seen_etag = cookie.etag if cookie is not None else None
        await self._remember(principal.sub, found)
        return found

    # --- writing ------------------------------------------------------------------------------

    async def set_appearance(self, principal: Principal, value: Appearance) -> str:
        return await self._write(principal, appearance_change(value))

    async def set_language(self, principal: Principal, value: LanguageSetting) -> str:
        return await self._write(principal, language_change(value))

    async def _write(self, principal: Principal, change: dict[str, str]) -> str:
        """Store `change` in `prefs`; returns the `Set-Cookie` value of `pk_ui`."""
        held = self._entry(principal)
        cid = _correlation_id()
        token = await self._token(principal, cid)
        rows: list[dict[str, object]] = []

        def run() -> WriteResult:
            return write_preferences(
                held.session,
                self._client,
                token,
                change,
                sub=principal.sub,
                azp=self._azp,
                writer=WRITER,
                audit=rows.append,
                correlation_id=cid,
                domain=self._domain,
            )

        try:
            result = await anyio.to_thread.run_sync(run)
        except PreferencesError as exc:
            await self._record(rows)
            logger.warning(
                "preferences not written: %s (%s) correlation_id=%s",
                exc.error_class,
                exc.reason,
                cid,
            )
            # The workplace's own session ended answers as such; every other refusal by its
            # class (`errors.TABLE`, never a 401 for a refusal of prefs itself).
            internal = "session_ended" if exc.reason == _SESSION else exc.error_class.value
            raise WorkError.of(
                Source.PREFS, internal, detail=exc.reason, status=exc.status
            ) from None
        await self._record(rows)
        held.read_at = self._clock()
        held.seen_etag = result.preferences.etag
        self._resting.pop(principal.sub, None)
        await self._remember(principal.sub, result.preferences)
        return result.set_cookie

    async def _record(self, rows: list[dict[str, object]]) -> None:
        for row in rows:
            await self._audit.record_alone(row, self._sessionmaker)

    # --- token --------------------------------------------------------------------------------

    async def _token(self, principal: Principal, cid: str) -> Callable[[], str]:
        """The person's token for `prefs`; when there is none, a source that raises why, so the
        kit records a write's row before it refuses."""
        error: PreferencesError
        subject = await self._session_token(principal)
        if subject is None:
            error = PreferencesError(ErrorClass.UNAUTHENTICATED, _SESSION, correlation_id=cid)
        else:
            try:
                exchanged = await self._exchange.token(subject, AUDIENCE, correlation_id=cid)
            except ExchangeError as exc:
                if (
                    exc.error_class is ErrorClass.FORBIDDEN_OR_NOT_FOUND
                    and exc.reason == _REFUSED_BY_PROVIDER
                ):
                    logger.warning(
                        "token exchange for audience %s refused: the identity provider grants "
                        "the client %s no exchange for it (in the papaia stack: no confirmed "
                        "pairing)",
                        AUDIENCE,
                        self._azp,
                    )
                # The identity provider does not take the session's token: the session ended.
                reason = _SESSION if exc.error_class is ErrorClass.UNAUTHENTICATED else exc.reason
                error = PreferencesError(exc.error_class, reason, correlation_id=cid)
            else:
                value = exchanged.access_token
                return lambda: value

        def refused() -> str:
            raise error

        return refused

    async def _session_token(self, principal: Principal) -> str | None:
        """The session's access token, refreshed first when it is due; None once it ended."""
        current = await self._sessions.load(principal.session_id_hash)
        if current is None:
            return None
        if self._keeper is not None and current.refresh_due(utcnow()):
            if await self._keeper.keep_fresh(current) is None:
                return None
        token = (await self._sessions.tokens(principal.session_id_hash)).get("access_token")
        return str(token) if token else None

    # --- what is held -------------------------------------------------------------------------

    def _entry(self, principal: Principal) -> _Held:
        held = self._held.get(principal.session_id_hash)
        if held is None or held.sub != principal.sub:
            held = _Held(principal.sub)
            self._held[principal.session_id_hash] = held
            while len(self._held) > MAX_SESSIONS:
                self._held.popitem(last=False)
        else:
            self._held.move_to_end(principal.session_id_hash)
        return held

    def _is_resting(self, sub: str) -> bool:
        until = self._resting.get(sub)
        if until is None:
            return False
        if until > self._clock():
            return True
        del self._resting[sub]
        return False

    def _rest(self, sub: str) -> None:
        now = self._clock()
        if len(self._resting) >= _MAX_RESTING:
            ended = [key for key, until in self._resting.items() if until <= now]
            for key in ended or list(self._resting)[:1]:
                del self._resting[key]
        self._resting[sub] = now + RETRY_AFTER

    async def _remember(self, sub: str, found: Preferences) -> None:
        """Copy language and appearance to the personal settings, for when `prefs` is away."""
        locale = "auto" if found.locale == "browser" else found.locale
        stored = await preferences.load(self._sessionmaker, sub)
        if stored.locale == locale and stored.theme == found.appearance:
            return
        changed = stored.model_copy(update={"locale": locale, "theme": found.appearance})
        await preferences.save(self._sessionmaker, sub, changed)


@dataclass(frozen=True, slots=True)
class BoundPreferences:
    """`PlatformPreferences` for one request: a `PreferenceSource` of the frame."""

    service: PlatformPreferences
    cookie_header: str | None

    async def current(
        self, principal: Principal, *, accept_language: str | None
    ) -> FramePreferences:
        return await self.service.current(
            principal, cookie_header=self.cookie_header, accept_language=accept_language
        )

    async def set_appearance(self, principal: Principal, value: Appearance) -> str:
        return await self.service.set_appearance(principal, value)

    async def set_language(self, principal: Principal, value: LanguageSetting) -> str:
        return await self.service.set_language(principal, value)
