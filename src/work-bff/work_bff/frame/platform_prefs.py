"""Language, appearance and time zone of the frame from the core service `prefs`.

With `WORK_PREFS_URL` set, `prefs` is the one source of these values for the workplace, as for
every module of the suite (papaia-kit `papaia_kit.ui.prefs`):

- **Sign-in.** The callback reads the person's values (`load_on_login`) into the session's
  entry; a failure there only means the first document reads them.
- **Every document.** `current_preferences` compares the etag of the cookie `pk_ui` with the
  session's values and reads `prefs` again when another module changed them. The common case
  costs no call and no token. A cookie another module sets for its own host only (a core
  before 1.14.0 sets no cookie domain, so `WORK_COOKIE_DOMAIN` stays empty there) never reaches
  the workplace: the values are therefore also read again at the first document after
  `REREAD_AFTER` seconds. A `pk_ui` that still names the etag the values were read for is no
  reason to read again, as the workplace's own cookie is older than a change made elsewhere.
  A failing `prefs` never breaks a page: the page renders with the values last read, else
  with the personal settings in work-db, and `prefs` is left alone for that session for
  `RETRY_AFTER` seconds.
- **The forms** `/_kit/appearance` and `/_kit/language` write through `write_preferences`
  (`PUT` with `If-Match`); the answer sets `pk_ui`, for `WORK_COOKIE_DOMAIN` when it is set,
  so the other modules follow at their next page. One `papaia.audit/1` row per attempt goes to
  the outbox of work-db, with the field name and never the value. A refusal is never stored
  in work-db instead: the workplace would then show a choice no other module knows.
- **The personal settings** `GET`/`PATCH /api/v1/me/settings` and `GET /api/v1/me` answer
  `locale` and `theme` from `current` and write them through `set_settings`, with the same
  token, `If-Match`, `pk_ui`, audit row and refusals as the forms (`api/me.py`).

Every call carries the person's own token, exchanged for the audience `papaia-prefs` with the
workplace's client (`auth/exchange.py`, the same cache as the MCP servers). Until the core
confirms the pairing `papaia-work -> papaia-prefs (rw)`, the identity provider refuses the
exchange or `prefs` refuses the write; the forms then answer `PK-PREFS-001` (the setting cannot
be saved here yet, the person asks the contact point), not a failure to try again later.

The values read are kept per session in memory (the kit's session entry `pk_prefs`): they are
a copy of `prefs`, read again after a restart, and dropped when the session ends.
"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass, field
from typing import Any, Final, cast
from zoneinfo import ZoneInfo

import anyio
from papaia_kit.correlation import accept_correlation_id
from papaia_kit.errors import ErrorClass
from papaia_kit.exchange import ExchangeClient, ExchangeError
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
    load_on_login,
    parse_preferences,
    parse_ui_cookie,
    rendering,
    write_preferences,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.audit import WRITER, WorkAudit
from work_bff.auth.exchange import TokenExchange
from work_bff.auth.keeper import NoAccessToken, SessionKeeper, session_access_token
from work_bff.auth.sessions import Principal, SessionStore
from work_bff.correlation import current_correlation_id
from work_bff.errors import Target, WorkError
from work_bff.frame.preferences import (
    Appearance,
    FramePreferences,
    LanguageSetting,
    LocalPreferences,
    Theme,
)
from work_bff.frame.texts import Lang

logger = logging.getLogger(__name__)

# How long `prefs` is left alone for one session after it could not be read.
RETRY_AFTER: Final = 30.0
# Seconds after which the values held for a session are read again at the next document, for a
# change made in another module whose `pk_ui` the workplace does not see.
REREAD_AFTER: Final = 60.0
# Seconds for one call to `prefs`.
TIMEOUT: Final = 5.0
# Sessions whose values are held; the oldest go first (they are read again when needed).
MAX_SESSIONS: Final = 10_000

# The write pairing with `prefs` is missing: the identity provider refuses the exchange, or
# `prefs` refuses the workplace's client. A setup gap the person cannot fix by trying again.
NOT_SET_UP: Final = Target("PK-PREFS-001", 403)
_TARGETS: Final = {
    ErrorClass.INVALID_INPUT: Target("PK-INPUT-001", 400),
    ErrorClass.CONFLICT: Target("PK-CONFLICT-001"),
    ErrorClass.RATE_LIMITED: Target("PK-RATE-001"),
    ErrorClass.IDENTITY_REVOKED: Target("PK-IDENTITY-001"),
    # The identity provider or `prefs` refused the exchanged token: never a 401, which the
    # front end reads as the end of the workplace's own session.
    ErrorClass.UNAUTHENTICATED: Target("WORK-AUTH-101", 502),
}
_UNAVAILABLE: Final = Target("PK-UPSTREAM-001", 503)


class _ReadNeeded(Exception):
    """The session's values are missing or stale: `prefs` has to be read."""


def _no_token() -> str:
    raise _ReadNeeded


@dataclass(slots=True)
class _Entry:
    """What the workplace holds of one session: the kit's session mapping and the hold-back."""

    sub: str
    values: MutableMapping[str, Any] = field(default_factory=dict)
    retry_at: float = 0.0
    # When `prefs` last answered for this session (a read or a write); None: not yet.
    read_at: float | None = None
    # The etag of `pk_ui` the values were last read for.
    seen_etag: str | None = None

    def answered(self, now: float, prefs: Preferences, cookie_etag: str | None) -> None:
        """`prefs` answered with `prefs`, for a request whose `pk_ui` named `cookie_etag`."""
        self.values[SESSION_KEY] = prefs.to_session()
        self.read_at = now
        self.seen_etag = cookie_etag
        self.retry_at = 0.0


def _stored(values: MutableMapping[str, Any]) -> Preferences | None:
    try:
        return parse_preferences(values.get(SESSION_KEY))
    except PreferencesError:
        return None


def frame_values(prefs: Preferences, accept_language: str | None) -> FramePreferences:
    """The frame's values from those of `prefs` (`browser` resolved from `Accept-Language`)."""
    shown = rendering(prefs, accept_language=accept_language)
    return FramePreferences(
        lang=cast(Lang, shown.lang),
        language_setting=cast(LanguageSetting, shown.language_setting),
        theme=cast(Theme, shown.theme),
        time_zone=ZoneInfo(shown.time_zone),
    )


def write_error(exc: PreferencesError) -> WorkError:
    """The answer of a form whose change `prefs` did not take."""
    internal = f"prefs:{exc.error_class.value}:{exc.reason}"
    if exc.error_class is ErrorClass.FORBIDDEN_OR_NOT_FOUND or exc.reason == "no_token":
        logger.warning(
            "preferences not written: the workplace's client may not write to prefs (in the "
            "papaia stack: no confirmed pairing papaia-work -> papaia-prefs (rw)), reason %s, "
            "correlation id %s",
            exc.reason,
            exc.correlation_id,
        )
        return WorkError(NOT_SET_UP, internal=internal)
    if exc.reason == "session_ended":
        return WorkError(Target("PK-AUTH-001"), internal=internal)
    logger.warning(
        "preferences not written: %s (%s), correlation id %s",
        exc.error_class,
        exc.reason,
        exc.correlation_id,
    )
    return WorkError(_TARGETS.get(exc.error_class, _UNAVAILABLE), internal=internal)


class PlatformPreferences:
    """The frame's `PreferenceSource` on the core service `prefs`."""

    def __init__(
        self,
        *,
        client: PreferencesClient,
        exchange: TokenExchange,
        sessions: SessionStore,
        keeper: SessionKeeper | None,
        audit: WorkAudit,
        sessionmaker: async_sessionmaker[AsyncSession],
        fallback: LocalPreferences,
        azp: str,
        cookie_domain: str | None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._exchange = exchange
        self._sessions = sessions
        self._keeper = keeper
        self._audit = audit
        self._sessionmaker = sessionmaker
        self._fallback = fallback
        self._azp = azp
        self._domain = cookie_domain
        self._clock = clock
        self._entries: OrderedDict[str, _Entry] = OrderedDict()

    # --- the values held per session --------------------------------------------------------

    def _entry(self, principal: Principal) -> _Entry:
        key = principal.session_id_hash
        entry = self._entries.get(key)
        if entry is None or entry.sub != principal.sub:
            entry = _Entry(principal.sub)
            self._entries[key] = entry
            while len(self._entries) > MAX_SESSIONS:
                self._entries.popitem(last=False)
        else:
            self._entries.move_to_end(key)
        return entry

    def forget(self, sub: str) -> None:
        """A session of the person ended: drop the values held for their sessions."""
        for key in [k for k, entry in self._entries.items() if entry.sub == sub]:
            del self._entries[key]

    # --- the person's token for `prefs` -----------------------------------------------------

    async def _token_source(self, principal: Principal, cid: str) -> Callable[[], str]:
        """A token source for the kit, called in its worker thread. Every failure is a
        `PreferencesError`, so the kit records it like a refusal of `prefs` itself."""
        failure: PreferencesError | None = None
        subject = ""
        client: ExchangeClient | None = None
        try:
            subject = await session_access_token(self._sessions, self._keeper, principal)
            client = await self._exchange.client(cid)
        except NoAccessToken as exc:
            failure = PreferencesError(ErrorClass.UNAUTHENTICATED, exc.reason, correlation_id=cid)
        except ExchangeError as exc:
            failure = PreferencesError(exc.error_class, exc.reason, correlation_id=cid)

        def token() -> str:
            if failure is not None or client is None:
                raise failure or PreferencesError(
                    ErrorClass.INTERNAL_ERROR, "exchange", correlation_id=cid
                )
            try:
                return client.exchange(subject, AUDIENCE, correlation_id=cid).access_token
            except ExchangeError as exc:
                raise PreferencesError(exc.error_class, exc.reason, correlation_id=cid) from None

        return token

    # --- reading ----------------------------------------------------------------------------

    async def load(self, principal: Principal) -> None:
        """Read the person's values at sign-in; a failure leaves it to the first document."""
        entry = self._entry(principal)
        cid = accept_correlation_id(current_correlation_id())
        token = await self._token_source(principal, cid)

        def read() -> Preferences:
            return load_on_login(entry.values, self._client, token, correlation_id=cid)

        try:
            found = await anyio.to_thread.run_sync(read)
        except PreferencesError as exc:
            logger.warning(
                "preferences not read at sign-in: %s (%s), correlation id %s",
                exc.error_class,
                exc.reason,
                cid,
            )
            entry.retry_at = self._clock() + RETRY_AFTER
            return
        entry.answered(self._clock(), found, None)

    async def _read(
        self, principal: Principal, entry: _Entry, cookie_header: str | None
    ) -> Preferences | None:
        cookie = parse_ui_cookie(cookie_header)
        cookie_etag = cookie.etag if cookie is not None else None
        if cookie_etag is not None and cookie_etag == entry.seen_etag:
            # Read for this cookie already: what it names is no reason to read again.
            cookie_header = None
        if entry.read_at is not None and self._clock() - entry.read_at < REREAD_AFTER:
            try:
                # Without a reason to read, the kit answers from the session and asks for no
                # token.
                return current_preferences(
                    entry.values,
                    cookie_header,
                    client=self._client,
                    token=_no_token,
                    correlation_id=accept_correlation_id(current_correlation_id()),
                )
            except _ReadNeeded:
                pass
        if self._clock() < entry.retry_at:
            return _stored(entry.values)
        cid = accept_correlation_id(current_correlation_id())
        token = await self._token_source(principal, cid)

        def read() -> Preferences:
            return self._client.get(token(), correlation_id=cid)

        try:
            found = await anyio.to_thread.run_sync(read)
        except PreferencesError as exc:
            logger.warning(
                "preferences not read: %s (%s), correlation id %s",
                exc.error_class,
                exc.reason,
                cid,
            )
            entry.retry_at = self._clock() + RETRY_AFTER
            return _stored(entry.values)
        entry.answered(self._clock(), found, cookie_etag)
        return found

    async def current(
        self,
        principal: Principal,
        *,
        accept_language: str | None,
        cookie_header: str | None = None,
    ) -> FramePreferences:
        found = await self._read(principal, self._entry(principal), cookie_header)
        if found is None:
            # Never read from `prefs` yet and `prefs` not reachable: the personal settings.
            return await self._fallback.current(principal, accept_language=accept_language)
        return frame_values(found, accept_language)

    # --- writing ----------------------------------------------------------------------------

    async def set_appearance(self, principal: Principal, value: Appearance) -> str:
        return await self._write(principal, appearance_change(value))

    async def set_language(self, principal: Principal, value: LanguageSetting) -> str:
        return await self._write(principal, language_change(value))

    async def set_settings(
        self,
        principal: Principal,
        *,
        language: LanguageSetting | None = None,
        theme: Theme | None = None,
    ) -> str:
        """Language and appearance from the settings page (`PATCH /api/v1/me/settings`) in one
        write: one `PUT`, one audit row. Unlike the footer form, `system` is a value here."""
        change: dict[str, str] = {}
        if language is not None:
            change["locale"] = language
        if theme is not None:
            change["appearance"] = theme
        return await self._write(principal, change)

    async def _write(self, principal: Principal, change: dict[str, str]) -> str:
        entry = self._entry(principal)
        cid = accept_correlation_id(current_correlation_id())
        token = await self._token_source(principal, cid)
        rows: list[dict[str, object]] = []

        def run() -> WriteResult:
            return write_preferences(
                entry.values,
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
            raise write_error(exc) from None
        await self._record(rows)
        # The answer's `pk_ui` names the new etag: the values are those of `prefs` now.
        entry.answered(self._clock(), result.preferences, result.preferences.etag)
        return result.set_cookie

    async def _record(self, rows: list[dict[str, object]]) -> None:
        for row in rows:
            await self._audit.record_alone(row, self._sessionmaker)
