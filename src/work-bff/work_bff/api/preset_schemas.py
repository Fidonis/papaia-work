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
    # Differs from what the source provided when it was last decided: changed here, or the
    # source's newer content was declined.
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
    # What a decision refers to: the content shown, and that of the source's new version. A
    # decision on anything else answers 409, so that nobody releases text they have not seen.
    revision: str
    offer_revision: str | None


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


class PresetChange(PresetWrite):
    # `AdminPreset.revision` of the preset the change was made on.
    revision: str = Field(max_length=36)


class PresetEnabled(BaseModel):
    enabled: bool
    # `AdminPreset.revision`; enabling releases exactly that content.
    revision: str = Field(max_length=36)


class PresetNewVersion(BaseModel):
    # True: take the source's version; False: keep the own one and drop the notice.
    take: bool
    # `AdminPreset.offer_revision`, the new version that was compared.
    revision: str = Field(max_length=36)
