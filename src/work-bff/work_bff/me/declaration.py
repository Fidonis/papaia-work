"""The declaration of the workplace's personal settings and the `exposes` entries of the core
profile: the module API for papaia Me and the user interface.

`personal-settings.yaml` beside this file is the declaration of the personal-area contract,
version 2 (`personal_settings:`). The module API reads its groups and keys from there, so the
declaration and the answers cannot drift apart; the core keeps a copy in the profile's directory
(`docs/development.md`). The core renders both entries into the platform catalogue.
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

UI_ID = "work"
SURFACE_ID = "work"
INTEGRATIONS_PATH = "/admin/integrations"
# The entry of kind `ui` in the core profile's exposes.yaml: the workplace in the module switcher
# with its named targets (kit `contract/pages.md` §1) and its administration overview, the page
# "Anbindungen freischalten" of the kit's administration map. The core adds `public_url` (the
# public address of the host key `work`) and the run state in the platform catalogue. Every
# target is a page of `ui/pages.yaml` with the same `target`.
UI_ENTRY: Mapping[str, Any] = {
    "id": UI_ID,
    "kind": "ui",
    "title": {"de": "Arbeitsplatz", "en": "Workplace"},
    "identity": ["person"],
    "ui": [
        {
            "id": SURFACE_ID,
            "title": {"de": "Arbeitsplatz", "en": "Workplace"},
            "summary": {
                "de": "Gespräche, Analysen und Post an einem Ort",
                "en": "Conversations, analyses and mail in one place",
            },
            "icon": "work",
            "order": 15,
            "host_key": "work",
            "path": "/",
            "visible_for_roles": ["work-user", "work-admin"],
            "targets": {
                "conversation": {"pattern": "/c/{id}"},
                "preset": {"pattern": "/presets/{id}"},
                "analysis": {"pattern": "/analyses/{id}"},
                "mail": {"pattern": "/mail"},
                "admin": {"pattern": INTEGRATIONS_PATH},
            },
            "admin_url": INTEGRATIONS_PATH,
            "opens_in": "same_tab",
        }
    ],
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
