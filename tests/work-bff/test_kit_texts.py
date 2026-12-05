"""The kit's fixed texts the front end carries in its own message files.

The front end renders the kit's patterns in React, so it keeps copies of their fixed texts in
`src/work-web/src/i18n/de.ts` and `en.ts`. `tests/fixtures/kit-texts.json` names the source of
each copy; this test compares it with the kit, `tests/work-web/frame/kitTexts.test.ts` with the
message files.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from papaia_kit.errors import consequence_text, load_catalog
from papaia_kit.ui.messages import load_texts

ROOT = Path(__file__).resolve().parents[2]
TEXTS: dict[str, dict[str, str]] = json.loads(
    (ROOT / "tests" / "fixtures" / "kit-texts.json").read_text(encoding="utf-8")
)["texts"]


def _kit(source: str, lang: str) -> str | None:
    name, _, key = source.partition(":")
    if name == "consequences":
        return consequence_text(lang, key, {})
    if name == "codes":
        assert key == "reference_label"
        return load_catalog().reference_label[lang]
    return load_texts(name, lang).get(key)


def test_the_fixture_names_texts_of_the_kit() -> None:
    assert len(TEXTS) > 30
    assert all(set(entry) == {"kit", "de", "en"} for entry in TEXTS.values())


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize("key", sorted(TEXTS))
def test_each_copy_is_the_kits_text(key: str, lang: str) -> None:
    entry = TEXTS[key]
    assert _kit(entry["kit"], lang) == entry[lang], key
