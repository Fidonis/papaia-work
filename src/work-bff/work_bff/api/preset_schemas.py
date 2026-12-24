"""Request and response bodies of the presets (`api/presets.py`)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from work_bff.presets.model import PresetContent


class PresetSummary(BaseModel):
    id: str
    title: dict[str, str]
    description: dict[str, str]


class PresetList(BaseModel):
    items: list[PresetSummary]


class PresetDetail(PresetSummary):
    """What the person would get, before the conversation exists."""

    examples: dict[str, list[str]]
    # False: an administrator sees it to test it; the person's choice does not hold it.
    offered: bool
    # Titles of the tool servers the conversation starts with.
    tools: list[str]
    left_out: list[str]
    left_out_other: int
    model: str | None
    model_left_out: str | None


class ConversationPresetOut(BaseModel):
    """The preset a conversation was started with, as it was then."""

    id: str
    title: dict[str, str]
    version: str
    left_out: list[str]
    left_out_other: int
    model_left_out: str | None


class AdminPresetSummary(BaseModel):
    id: str
    title: dict[str, str]
    source_type: Literal["manual", "addon", "operator"]
    source_name: str
    state: Literal["new", "enabled", "disabled"]
    # Its source does not provide it at the moment; settings and changes are kept.
    removed: bool
    # Changed here, so a later version of the source does not replace it.
    changed: bool
    update_available: bool
    roles: list[str]


class AdminPresetList(BaseModel):
    items: list[AdminPresetSummary]


class AdminPreset(AdminPresetSummary):
    content: PresetContent
    version: str
    source_version: str | None
    base_version: str | None
    # The content of the new version of the source, to compare; None without one.
    offer: PresetContent | None


class PresetToolOption(BaseModel):
    ref: str
    title: str
    state: str


class PresetOptions(BaseModel):
    tools: list[PresetToolOption]
    models: list[str]


class PresetWrite(BaseModel):
    content: PresetContent
    roles: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(
        default_factory=list, max_length=50
    )


class PresetEnabled(BaseModel):
    enabled: bool


class PresetNewVersion(BaseModel):
    # True: take the source's version; False: keep the own one and drop the notice.
    take: bool
