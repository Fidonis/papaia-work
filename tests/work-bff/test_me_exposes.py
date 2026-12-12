"""The `exposes` entries of the core profile `work` as papaia-work declares them
(`work_bff/me/exposes.yaml`): the kit's manifest conformance, the entries the code serves and the
storage declaration against the erasure of a person."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from papaia_kit.conformance.manifest import check_manifest_files

from work_bff.erasure import person
from work_bff.me.declaration import EXPOSES_ENTRY, EXPOSES_ID, UI_ENTRY, UI_ID

EXPOSES_FILE = Path(__file__).resolve().parents[2] / "src/work-bff/work_bff/me/exposes.yaml"


def _entries() -> dict[str, dict[str, Any]]:
    document = yaml.safe_load(EXPOSES_FILE.read_text(encoding="utf-8"))
    return {entry["id"]: entry for entry in document["exposes"]}


def test_the_declaration_passes_the_kits_manifest_conformance() -> None:
    result = check_manifest_files([EXPOSES_FILE], core_profile=True)
    assert [(case.name, case.failures) for case in result.failed] == []
    assert len(result.cases) == 10


def test_the_entries_are_those_the_code_serves() -> None:
    entries = _entries()
    assert set(entries) == {UI_ID, EXPOSES_ID}
    me = entries[EXPOSES_ID]
    assert {key: me[key] for key in EXPOSES_ENTRY} == dict(EXPOSES_ENTRY)
    ui = entries[UI_ID]
    assert {key: ui[key] for key in UI_ENTRY} == dict(UI_ENTRY)


def test_the_storage_declaration_is_what_the_erasure_of_a_person_deletes() -> None:
    entries = _entries()
    categories = [
        category for entry in entries.values() for category in entry["storage"]["categories"]
    ]
    # The receipt of `person-erase` names exactly these, in this order.
    assert [c["id"] for c in categories] == list(person.CATEGORIES)
    by_id = {c["id"]: c for c in categories}
    for category, reason in person.KEPT_CATEGORIES.items():
        assert by_id[category]["erasure"] == "retention"
        assert reason == "legal_obligation"
    # Without a path in papaia Me the erasure of a person deletes them.
    for category in ("tool_sign_ins", "tool_choices", "tool_access", "settings"):
        assert by_id[category]["erasure"] == "person_erase", category
    for category in person.ERASABLE_CATEGORIES:
        assert by_id[category]["erasure"] == "me_api", category
    # The receipts follow the journal's retention; nothing is left on request.
    assert by_id["deletion_receipts"]["erasure"] == "retention"
    assert all(c["erasure"] != "on_request" for c in categories)


def test_the_local_copy_of_the_journal_is_never_backed_up() -> None:
    volumes = {v["name"]: v for v in _entries()[UI_ID]["volumes"]}
    assert volumes["work-pgdata"]["backup"] == "include"
    assert volumes["work-erasure"]["backup"] == "exclude"
    assert volumes["work-erasure"]["reason"]["en"]
