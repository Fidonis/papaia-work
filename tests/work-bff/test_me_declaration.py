"""The declaration for papaia Me: the kit's schema and the contract's checks beyond the schema
(`contract/me-contract.md`, "Checks beyond the schema"), and the `exposes` entry the core
profile publishes."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from importlib.resources import files
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from papaia_kit.conformance.me_v2 import load_me_declaration

from work_bff.me import data, declaration
from work_bff.me.declaration import (
    DECLARATION_FILE,
    EXPORT_SCHEMA_FILE,
    EXPORT_SCHEMA_PATH,
    EXPOSES_ENTRY,
)

KIT = files("papaia_kit") / "_data"
TEXT_KEYS = {"title", "hint", "description", "empty_hint"}


def _schema(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((KIT / "schemas" / name).read_text(encoding="utf-8"))
    return loaded


def _instruction_patterns() -> list[re.Pattern[str]]:
    document = yaml.safe_load((KIT / "contract/instruction-patterns.yaml").read_text("utf-8"))
    assert document["version"] == 1
    return [re.compile(item["regex"], re.IGNORECASE) for item in document["patterns"]]


def _texts(node: object, where: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(node, list):
        for index, item in enumerate(node):
            yield from _texts(item, f"{where}/{index}")
    elif isinstance(node, dict):
        for key, value in node.items():
            if key in TEXT_KEYS and isinstance(value, dict):
                for lang, text in value.items():
                    yield f"{where}/{key}/{lang}", text
            else:
                yield from _texts(value, f"{where}/{key}")


def test_the_declaration_passes_the_kits_schema() -> None:
    value = declaration.declaration()
    errors = [
        f"{'/'.join(str(p) for p in e.absolute_path)}: {e.message}"
        for e in Draft202012Validator(_schema("me-contract.v2.schema.json")).iter_errors(value)
    ]
    assert errors == []
    # The kit's suite reads the same file the same way.
    assert load_me_declaration(DECLARATION_FILE) == value


def test_plain_text_without_instructions_to_a_model() -> None:
    patterns = _instruction_patterns()
    texts = list(_texts(declaration.declaration()))
    assert len(texts) > 20
    for where, text in texts:
        assert not any(p.search(text) for p in patterns), where


def test_defaults_fit_and_names_are_unique() -> None:
    groups = declaration.declaration()["groups"]
    ids = [g["id"] for g in groups]
    assert len(ids) == len(set(ids))
    for group in groups:
        fields = group.get("settings") or group["item"]["fields"]
        keys = [f["key"] for f in fields]
        assert len(keys) == len(set(keys)), group["id"]
        for spec in fields:
            options = spec.get("options")
            if isinstance(options, list):
                values = [o["value"] for o in options]
                assert len(values) == len(set(values))
                if "default" in spec:
                    assert spec["default"] in values
            if "default" in spec and spec["type"] in ("text", "multiline_text"):
                assert len(spec["default"]) <= spec["max_length"]
            if "default" in spec and spec["type"] == "boolean":
                assert isinstance(spec["default"], bool)
    categories = declaration.categories()
    assert len(categories) == len(set(categories))


def test_categories_are_those_of_the_summary_and_no_role_belongs_to_the_core() -> None:
    assert declaration.categories() == list(data.SUMMARY_TEXTS)
    roles = [g.get("role") for g in declaration.declaration()["groups"]]
    # Reachability and language are groups of the core's own services, never of a module.
    assert not {"reachability", "language"} & set(roles)


def test_the_exposes_entry_of_the_core_profile() -> None:
    value = declaration.declaration()
    assert value["exposes"] == EXPOSES_ENTRY["id"]
    assert EXPOSES_ENTRY["kind"] == "me"
    assert EXPOSES_ENTRY["identity"] == ["person"]
    schema = _schema("exposes.v1.schema.json")
    errors = list(Draft202012Validator(schema).iter_errors([dict(EXPOSES_ENTRY)]))
    assert errors == []
    # The data paths lie below the module's service, next to the base path.
    for path in (value["data"]["summary"], value["data"]["export"]):
        assert path.startswith("/api/me/data/")


def test_the_exit_export_schema_is_a_schema_of_this_repository() -> None:
    schema = json.loads(EXPORT_SCHEMA_FILE.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    assert schema["properties"]["format"] == {"const": "papaia.work-export/1"}
    assert str(EXPORT_SCHEMA_FILE).replace("\\", "/").endswith(EXPORT_SCHEMA_PATH)
