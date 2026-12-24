"""The content of a preset and the file the core renders of the presets of add-ons and the
operator (`WORK_PRESETS_FILE`, `presets.json` beside the platform catalogue).

Unknown fields of the file are ignored, so that the core can add some without breaking a
workplace that does not know them yet.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field, ValidationError, field_validator

# A declared id; the dot keeps them apart from the ids of presets created in the workplace.
ID_PATTERN = r"^[a-z0-9][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+$"
ID_MAX = 120
FILE_MAX_BYTES = 1024 * 1024
FILE_MAX_PRESETS = 200
LANGUAGES = ("de", "en")
TOOLS_MAX = 20
TITLE_MAX = 120
DESCRIPTION_MAX = 500
INSTRUCTIONS_MAX = 20_000
EXAMPLES_MAX = 6
EXAMPLE_MAX = 200


def storable(text: str) -> str:
    """`text` without the characters work-db and the model request cannot take: the null
    character and lone surrogates."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def _texts(limit: int, *, required: bool = True) -> Callable[[dict[str, str]], dict[str, str]]:
    def check(value: dict[str, str]) -> dict[str, str]:
        kept: dict[str, str] = {}
        for language in LANGUAGES:
            text = storable(value.get(language) or "").strip()
            if len(text) > limit:
                raise ValueError(f"{language}: longer than {limit} characters")
            if text:
                kept[language] = text
        if required and not kept:
            raise ValueError("needs de or en")
        return kept

    return check


def localized(texts: dict[str, str], locale: str) -> str:
    """The text in the person's language, else in the other one."""
    wanted = "en" if locale.startswith("en") else "de"
    return texts.get(wanted) or next((texts[k] for k in LANGUAGES if k in texts), "")


class PresetContent(BaseModel):
    """What a version of a preset holds."""

    title: Annotated[dict[str, str], AfterValidator(_texts(TITLE_MAX))]
    description: Annotated[
        dict[str, str], AfterValidator(_texts(DESCRIPTION_MAX, required=False))
    ] = Field(default_factory=dict)
    instructions: Annotated[dict[str, str], AfterValidator(_texts(INSTRUCTIONS_MAX))]
    # Tool servers: the id of a catalogue entry, or `server:<id>` for one added by hand.
    tools: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=TOOLS_MAX
    )
    model: str | None = Field(default=None, max_length=200)
    examples: dict[str, list[str]] = Field(default_factory=dict)

    @field_validator("tools")
    @classmethod
    def _once(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(storable(v) for v in value))

    @field_validator("model")
    @classmethod
    def _no_empty_model(cls, value: str | None) -> str | None:
        return storable(value).strip() or None if value else None

    @field_validator("examples")
    @classmethod
    def _examples(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        kept: dict[str, list[str]] = {}
        for language in LANGUAGES:
            questions = [storable(q).strip() for q in value.get(language) or []]
            questions = [q for q in questions if q]
            if len(questions) > EXAMPLES_MAX or any(len(q) > EXAMPLE_MAX for q in questions):
                raise ValueError(f"{language}: too many or too long examples")
            if questions:
                kept[language] = questions
        return kept

    def stored(self) -> dict[str, Any]:
        """The form kept in work-db, the same for equal contents."""
        return self.model_dump(include=set(PresetContent.model_fields))


class Source(BaseModel):
    type: Literal["addon", "operator"]
    name: str = Field(default="", max_length=ID_MAX)


class FilePreset(PresetContent):
    id: str = Field(max_length=ID_MAX, pattern=ID_PATTERN)
    version: str = Field(min_length=1, max_length=40)
    source: Source
    # The roles the preset is meant for; the administrator decides who sees it.
    roles: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(
        default_factory=list, max_length=50
    )


class InvalidPresets(ValueError):
    """The presets file cannot be used; the last good state stays."""


class _File(BaseModel):
    schema_version: Literal[1]
    presets: list[FilePreset] = Field(max_length=FILE_MAX_PRESETS)


def parse_file(data: bytes) -> list[FilePreset]:
    """The presets of the file; none for an empty one. Raises `InvalidPresets`."""
    if len(data) > FILE_MAX_BYTES:
        raise InvalidPresets(f"larger than {FILE_MAX_BYTES} bytes")
    if not data.strip():
        return []
    try:
        document = _File.model_validate(json.loads(data))
    except ValidationError as exc:
        # Places and reasons only: the file holds instructions, which do not belong in a log.
        first = exc.errors(include_input=False, include_url=False)[0]
        place = ".".join(str(part) for part in first["loc"])
        raise InvalidPresets(f"{place}: {first['msg']}") from None
    except (ValueError, RecursionError) as exc:
        raise InvalidPresets(f"not JSON ({type(exc).__name__})") from None
    ids = [preset.id for preset in document.presets]
    if len(set(ids)) != len(ids):
        raise InvalidPresets("an id is used twice")
    return document.presets
