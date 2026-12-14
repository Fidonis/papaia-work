"""Language, appearance and time zone of the frame.

The frame asks one `PreferenceSource`. With `WORK_PREFS_URL` set it is `PlatformPreferences`
(`frame/platform_prefs.py`) on the core service `prefs`, the one source of these values across
the suite. Without it, `LocalPreferences` keeps language and appearance per person in work-db
(the personal settings, `preferences.locale` and `.theme`) and takes the time zone from
`WORK_TIME_ZONE`; `PlatformPreferences` also falls back to it while `prefs` was never reached.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Protocol, cast
from zoneinfo import ZoneInfo

from fastapi import Depends
from papaia_kit.ui.prefs import language_from_accept
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff import preferences
from work_bff.auth.sessions import Principal
from work_bff.frame.texts import Lang
from work_bff.state import AppState, get_state

LanguageSetting = Literal["browser", "de", "en"]
Appearance = Literal["light", "dark"]
Theme = Literal["light", "dark", "system"]

# The values the frame's forms send (shell input `language_setting`, footer appearance button).
LANGUAGE_SETTINGS: Final[tuple[LanguageSetting, ...]] = ("browser", "de", "en")
APPEARANCES: Final[tuple[Appearance, ...]] = ("light", "dark")


def page_language(accept_language: str | None) -> Lang:
    """`de` or `en` from `Accept-Language`; German when nothing fits."""
    return cast(Lang, language_from_accept(accept_language))


@dataclass(frozen=True, slots=True)
class FramePreferences:
    """What the first byte of a document needs: its language, the person's settings and zone."""

    lang: Lang
    language_setting: LanguageSetting
    theme: Theme
    time_zone: ZoneInfo

    def shell_fields(self) -> dict[str, str]:
        """`locale`, `language_setting` and `theme` of a `papaia.shell-input/1`."""
        return {"locale": self.lang, "language_setting": self.language_setting, "theme": self.theme}


class PreferenceSource(Protocol):
    async def current(
        self,
        principal: Principal,
        *,
        accept_language: str | None,
        cookie_header: str | None = None,
    ) -> FramePreferences:
        """The values of the page; `cookie_header` carries `pk_ui`, the sign of a change made
        in another module."""
        ...

    async def set_appearance(self, principal: Principal, value: Appearance) -> str | None:
        """Store the appearance; returns a `Set-Cookie` value the answer carries, or None."""
        ...

    async def set_language(self, principal: Principal, value: LanguageSetting) -> str | None:
        """Store the language setting; returns a `Set-Cookie` value, or None."""
        ...


class LocalPreferences:
    """Language and appearance from the personal settings in work-db.

    The settings say `auto` where the frame says `browser`; `system` is the same word in both.
    """

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], *, time_zone: str) -> None:
        self._sessionmaker = sessionmaker
        self._time_zone = ZoneInfo(time_zone)

    async def current(
        self,
        principal: Principal,
        *,
        accept_language: str | None,
        cookie_header: str | None = None,
    ) -> FramePreferences:
        stored = await preferences.load(self._sessionmaker, principal.sub)
        setting: LanguageSetting = "browser" if stored.locale == "auto" else stored.locale
        lang = page_language(accept_language) if setting == "browser" else setting
        return FramePreferences(lang, setting, stored.theme, self._time_zone)

    async def set_appearance(self, principal: Principal, value: Appearance) -> None:
        await self._change(principal, theme=value)

    async def set_language(self, principal: Principal, value: LanguageSetting) -> None:
        await self._change(principal, locale="auto" if value == "browser" else value)

    async def _change(self, principal: Principal, **values: str) -> None:
        stored = await preferences.load(self._sessionmaker, principal.sub)
        await preferences.save(self._sessionmaker, principal.sub, stored.model_copy(update=values))


def preference_source(state: Annotated[AppState, Depends(get_state)]) -> PreferenceSource:
    if state.prefs is not None:
        return state.prefs
    return LocalPreferences(state.db.sessionmaker, time_zone=state.settings.time_zone)


Preferences = Annotated[PreferenceSource, Depends(preference_source)]
