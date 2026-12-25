"""Personal settings of the workplace, stored per person in work-db.

Closed field types only. Settings across the suite (notifications, deputies, own data) stay
in papaia Me; the workplace links there (concept §6.2). papaia Me also shows and changes the
workplace's own settings through the module API (`work_bff.me`), with the same rows.
"""

from __future__ import annotations

import logging
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import Preference, utcnow
from work_bff.engine.prompts import PersonalNotes

logger = logging.getLogger(__name__)

NOTE_MAX = 2000


class PersonalSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # auto follows the browser.
    locale: Literal["auto", "de", "en"] = "auto"
    theme: Literal["system", "light", "dark"] = "system"
    # None: the organisation's default model.
    default_model: str | None = Field(default=None, max_length=200)
    # False: Ctrl+Enter sends, Enter adds a line.
    send_on_enter: bool = True
    show_reasoning: bool = False
    # New conversations choose tool servers for each question (`mcp/choice.py`).
    auto_tools: bool = True
    notes_enabled: bool = True
    about_me: str = Field(default="", max_length=NOTE_MAX)
    answer_style: str = Field(default="", max_length=NOTE_MAX)

    def notes(self) -> PersonalNotes | None:
        if not self.notes_enabled:
            return None
        notes = PersonalNotes(about_me=self.about_me, answer_style=self.answer_style)
        return notes or None


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locale: Literal["auto", "de", "en"] | None = None
    theme: Literal["system", "light", "dark"] | None = None
    default_model: str | None = Field(default=None, max_length=200)
    send_on_enter: bool | None = None
    show_reasoning: bool | None = None
    auto_tools: bool | None = None
    notes_enabled: bool | None = None
    about_me: str | None = Field(default=None, max_length=NOTE_MAX)
    answer_style: str | None = Field(default=None, max_length=NOTE_MAX)


async def stored(db: AsyncSession, sub: str) -> PersonalSettings:
    """The person's settings, read in the session `db`."""
    row = await db.get(Preference, sub)
    if row is None:
        return PersonalSettings()
    try:
        return PersonalSettings.model_validate(row.data)
    except ValidationError:
        logger.warning("stored settings of a person no longer validate; using defaults")
        return PersonalSettings()


async def store(db: AsyncSession, sub: str, settings: PersonalSettings) -> None:
    """Keep the person's settings in the open transaction of `db`."""
    row = await db.get(Preference, sub)
    if row is None:
        db.add(Preference(sub=sub, data=settings.model_dump(), updated_at=utcnow()))
    else:
        row.data = settings.model_dump()
        row.updated_at = utcnow()


async def load(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> PersonalSettings:
    async with sessionmaker() as db:
        return await stored(db, sub)


async def save(
    sessionmaker: async_sessionmaker[AsyncSession], sub: str, settings: PersonalSettings
) -> None:
    async with sessionmaker() as db, db.begin():
        await store(db, sub, settings)


async def delete(sessionmaker: async_sessionmaker[AsyncSession], sub: str) -> None:
    async with sessionmaker() as db, db.begin():
        row = await db.get(Preference, sub)
        if row is not None:
            await db.delete(row)
