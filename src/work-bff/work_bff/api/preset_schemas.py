"""Request and response bodies of the presets (`api/presets.py`)."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, model_validator

from work_bff.presets.model import (
    DESCRIPTION_MAX,
    EXAMPLE_MAX,
    EXAMPLES_MAX,
    INSTRUCTIONS_MAX,
    TITLE_MAX,
    TOOLS_MAX,
    PresetContent,
)


class PresetSummary(BaseModel):
    id: str
    title: dict[str, str]
    description: dict[str, str]
    # The person's own, not one of the organisation.
    own: bool = False


class PresetList(BaseModel):
    items: list[PresetSummary]
    # False: the installation has presets of persons switched off (WORK_OWN_PRESETS).
    own_enabled: bool
    # How many the person holds, also while they are switched off and not among `items`.
    own_count: int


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
    # A preset of the person's own.
    own: bool
    # Own presets are switched off: the conversation goes on without its instructions.
    off: bool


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
    # Presets persons keep for themselves: their number and nothing else.
    own_count: int
    own_enabled: bool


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


# --- a person's own presets (`api/own_presets.py`) --------------------------------------------

Language = Literal["de", "en"]


class OwnPresetText(BaseModel):
    """A preset as its person writes it: one text per field, in the language they work in."""

    language: Language = "de"
    title: str = Field(default="", max_length=TITLE_MAX)
    description: str = Field(default="", max_length=DESCRIPTION_MAX)
    instructions: str = Field(default="", max_length=INSTRUCTIONS_MAX)
    # References of tool servers, as `OwnPresetOptions.tools` names them.
    tools: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=TOOLS_MAX
    )
    model: str | None = Field(default=None, max_length=200)
    examples: list[Annotated[str, Field(max_length=EXAMPLE_MAX)]] = Field(
        default_factory=list, max_length=EXAMPLES_MAX
    )


class OwnPresetWrite(OwnPresetText):
    def content(self) -> PresetContent:
        """As kept in work-db, the form all presets have."""
        language = self.language
        return PresetContent(
            title={language: self.title},
            description={language: self.description},
            instructions={language: self.instructions},
            tools=self.tools,
            model=self.model,
            examples={language: self.examples},
        )

    @model_validator(mode="after")
    def _complete(self) -> Self:
        self.content()  # raises without a title or instructions
        return self


class OwnPresetChange(OwnPresetWrite):
    # `OwnPreset.revision` of the preset the change was made on.
    revision: str = Field(max_length=36)


class OwnToolRef(BaseModel):
    ref: str
    # None: not among the servers the person may use now; left out when the preset is used.
    title: str | None


class OwnPreset(BaseModel):
    id: str
    language: Language
    title: str
    description: str
    instructions: str
    tools: list[OwnToolRef]
    model: str | None
    # False: the preset's model is not offered to the person now.
    model_available: bool
    examples: list[str]
    revision: str


class OwnPresetSummary(BaseModel):
    id: str
    title: str
    description: str


class OwnPresetList(BaseModel):
    enabled: bool
    # The most presets one person can keep.
    limit: int
    items: list[OwnPresetSummary]


class OwnToolChoice(BaseModel):
    ref: str
    title: str


class OwnPresetOptions(BaseModel):
    """What the person may put into a preset."""

    tools: list[OwnToolChoice]
    models: list[str]


class OwnPresetDraft(BaseModel):
    """What a new preset starts from; nothing is stored until it is saved."""

    content: OwnPresetText
    # What the source names and the draft leaves out, as the person may not use it.
    left_out: list[str]
    left_out_other: int
    model_left_out: str | None
    # The conversation holds single tools of a server; a preset takes whole servers.
    whole_servers: bool
