"""The catalogue entry `work` the core renders for the workplace (concept WORK-P29), its
targets and administration overview against `ui/pages.yaml`, the route table and the kit's
administration map, and the return parameter `from` (kit `contract/pages.md` §1 and §4)."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator
from papaia_kit.catalog import parse_services, resolve_from
from papaia_kit.ui.admin_map import unmapped_admin_pages
from papaia_kit.ui.pages import load_part, union

from conftest import MANAGER_UI, kit_catalogue, ui_service
from work_bff.frame import pages
from work_bff.frame.shell import audit_log_href, return_fields
from work_bff.me.declaration import INTEGRATIONS_PATH, SURFACE_ID, UI_ENTRY

ROOT = Path(__file__).resolve().parents[2]
KIT = files("papaia_kit") / "_data"
PUBLIC_URL = "https://work.example.org/"


def _schema(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((KIT / "schemas" / name).read_text(encoding="utf-8"))
    return loaded


def _item() -> dict[str, Any]:
    (item,) = UI_ENTRY["ui"]
    return dict(item)


def catalogue_item() -> dict[str, Any]:
    """The item as the core writes it into the catalogue: with the public address of its host."""
    return _item() | {"public_url": PUBLIC_URL}


def _catalogue(*extra: dict[str, Any], states: dict[str, str] | None = None) -> Any:
    work = ui_service("work", "papaia-work", [catalogue_item()])
    data = kit_catalogue(work, *extra, states=states)
    return parse_services(json.dumps(data).encode())


def _part() -> dict[str, Any]:
    return load_part((ROOT / "ui" / "pages.yaml").read_bytes())


def test_the_entry_is_a_valid_exposes_entry_of_kind_ui() -> None:
    errors = list(Draft202012Validator(_schema("exposes.v1.schema.json")).iter_errors([UI_ENTRY]))
    assert [error.message for error in errors] == []
    assert UI_ENTRY["kind"] == "ui"
    assert _item()["id"] == SURFACE_ID == "work"


def test_the_catalogue_item_follows_the_kits_schema_for_ui_entries() -> None:
    schema = _schema("platform-services.v1.schema.json")
    schema.pop("oneOf", None)
    schema["$ref"] = "#/$defs/Ui"
    for key in ("type", "required", "properties", "additionalProperties"):
        schema.pop(key, None)
    errors = list(Draft202012Validator(schema).iter_errors(catalogue_item()))
    assert [error.message for error in errors] == []
    # The kit's reader takes a catalogue with the entry.
    surface = _catalogue().surface(SURFACE_ID)
    assert surface is not None
    assert surface.title == {"de": "Arbeitsplatz", "en": "Workplace"}


def test_the_targets_are_the_pages_of_the_page_list() -> None:
    item = _item()
    listed = {row["target"]: row["path"] for row in _part()["pages"] if "target" in row}
    assert {name: target["pattern"] for name, target in item["targets"].items()} == listed
    assert set(listed) == {"conversation", "analysis", "preset", "mail", "admin"}
    # The administration overview is "Anbindungen freischalten", a page for administrators.
    assert item["admin_url"] == listed["admin"] == INTEGRATIONS_PATH == pages.INTEGRATIONS
    found = pages.match(INTEGRATIONS_PATH)
    assert found is not None and found.page.admin


@pytest.mark.parametrize(
    ("value", "url"),
    [
        ("work:conversation:k3w9", "https://work.example.org/c/k3w9"),
        (
            "work:analysis:01JCZ8V4N5Q2W3E4R5T6Y7U8I9",
            "https://work.example.org/analyses/01JCZ8V4N5Q2W3E4R5T6Y7U8I9",
        ),
        (
            "work:preset:paperless-invoice-check",
            "https://work.example.org/presets/paperless-invoice-check",
        ),
        # The kit takes no dot in a key.
        ("work:preset:paperless.invoice-check", None),
        ("work:mail:-", "https://work.example.org/mail"),
        ("work:admin:-", "https://work.example.org/admin/integrations"),
        ("work:mail:x", None),
        ("work:conversation:-", None),
        ("work:tasks:-", None),
    ],
)
def test_other_modules_link_the_targets(value: str, url: str | None) -> None:
    found = resolve_from(_catalogue(), value)
    assert (found.url if found else None) == url


def test_the_administration_pages_are_those_of_the_kits_map() -> None:
    assert unmapped_admin_pages(pages.admin_map(), union([_part()]), _catalogue()) == ()


def test_the_page_list_names_the_primary_actions_of_the_route_table() -> None:
    by_path = {page.path: page for page in pages.PAGES}
    for row in _part()["pages"]:
        if "path" not in row:
            continue
        primary = by_path[row["path"]].primary
        assert row.get("primary_action_key") == (primary.label_key if primary else None), row
    # Rows of the group "Verwaltung" are exactly the administration's own entries.
    admin_rows = [row["path"] for row in _part()["pages"] if row.get("nav_group") == "nav.admin"]
    assert admin_rows == [INTEGRATIONS_PATH]


def test_the_development_guide_carries_the_entry() -> None:
    guide = (ROOT / "docs" / "development.md").read_text(encoding="utf-8")
    block = guide.split("<!-- ui-entry -->", 2)[1]
    documented = yaml.safe_load(block.split("```yaml", 1)[1].split("```", 1)[0])
    assert documented == [UI_ENTRY]


# --- the return parameter `from` --------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            "flow:run:r-17",
            {"back": {"module": "flow", "href": "https://flow.example.org/runs/r-17"}},
        ),
        (
            "assistant:admin:-",
            {
                "back": {
                    "module": "assistant",
                    "href": "https://assistant.example.org/admin/emergency-stop",
                }
            },
        ),
        (None, {}),
        ("flow:run:-", {}),
        ("flow:nothing:x", {}),
        ("nobody:run:x", {}),
        ("flow:run:a/b", {}),
        ("flow:run:x:y", {}),
        ("https://evil.example/x", {}),
        ("flow:run:x\n", {}),
    ],
)
def test_from_puts_the_way_back_into_the_breadcrumb(
    value: str | None, expected: dict[str, Any]
) -> None:
    assert return_fields(_catalogue(), value, "de") == expected


def test_a_stopped_module_gets_the_crumb_without_a_link() -> None:
    catalog = _catalogue(states={"flow.console": "stopped"})
    assert return_fields(catalog, "flow:run:r-17", "de") == {
        "breadcrumb": [{"label": "Zurück zu Flow"}]
    }
    assert return_fields(catalog, "flow:run:r-17", "en") == {
        "breadcrumb": [{"label": "Back to Flow"}]
    }


def test_without_a_catalogue_from_is_ignored() -> None:
    assert return_fields(None, "flow:run:r-17", "de") == {}


def test_the_audit_log_is_the_managers_filtered_on_the_workplace() -> None:
    assert audit_log_href(None) is None
    assert audit_log_href(_catalogue()) is None  # no manager in the catalogue
    manager = ui_service("manager", "papaia-manager", [MANAGER_UI])
    assert audit_log_href(_catalogue(manager)) == "https://manager.example.org/audit?module=work"
