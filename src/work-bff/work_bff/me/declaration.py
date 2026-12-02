"""The declaration of the workplace's personal settings and the `exposes` entry of its module API.

`personal-settings.yaml` beside this file is the declaration of the personal-area contract,
version 2 (`personal_settings:`). The module API reads its groups and keys from there, so the
declaration and the answers cannot drift apart; the core keeps a copy in the profile's directory
(`docs/development.md`).
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

import yaml

DECLARATION_FILE = Path(__file__).with_name("personal-settings.yaml")
EXPORT_SCHEMA_FILE = Path(__file__).with_name("work-export-1.json")

MODULE = "papaia-work"
EXPOSES_ID = "work.me"
AUDIENCE = "papaia-work-me"
BASE_PATH = "/api/me/settings"
DATA_PATH = "/api/me/data"
EXPORT_FORMAT = "papaia.work-export/1"
# The exit export schema as the `exposes` entry names it: a path in this repository.
EXPORT_SCHEMA_PATH = "src/work-bff/work_bff/me/work-export-1.json"

# The entry of kind `me` in the core profile's exposes.yaml. Address, base path and audience of
# the module API come from here only (contract `exposes`); work-bff listens on port 8000.
EXPOSES_ENTRY: Mapping[str, Any] = {
    "id": EXPOSES_ID,
    "kind": "me",
    "title": {"de": "Arbeitsplatz", "en": "Workplace"},
    "address": {"service": "papaia-work-bff", "port": 8000, "scheme": "http", "path": BASE_PATH},
    "audience": AUDIENCE,
    "identity": ["person"],
    "export": {"exit": {"format": EXPORT_FORMAT, "schema": EXPORT_SCHEMA_PATH}},
}


@cache
def declaration() -> dict[str, Any]:
    """The value of `personal_settings:`."""
    document = yaml.safe_load(DECLARATION_FILE.read_text(encoding="utf-8"))
    value = document.get("personal_settings") if isinstance(document, dict) else None
    if not isinstance(value, dict):
        raise ValueError(f"{DECLARATION_FILE.name}: no personal_settings: mapping")
    return value


def groups() -> dict[str, dict[str, Any]]:
    """The declared groups by id, in the order of the declaration."""
    return {group["id"]: group for group in declaration()["groups"]}


def group(group_id: str) -> dict[str, Any] | None:
    return groups().get(group_id)


def categories() -> list[str]:
    """The ids of the declared data categories."""
    return [category["id"] for category in declaration()["data"]["categories"]]
