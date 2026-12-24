"""What of an answer is read aloud (engine/speech.py): text a person can follow by ear, in short
parts."""

from __future__ import annotations

import time

import pytest

from work_bff.engine import speech


def said(markdown: str) -> str:
    return " ".join(speech.parts(markdown))


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("Hallo, wie kann ich helfen?", "Hallo, wie kann ich helfen?"),
        ("## Ergebnis\n\n**Alles** ist *gut*", "Ergebnis. Alles ist gut."),
        ("- erstens\n- zweitens\n- [x] drittens", "erstens. zweitens. drittens."),
        ("1. Öffnen\n2. Speichern", "1. Öffnen. 2. Speichern."),
        ("> Ein Zitat\n> über zwei Zeilen.", "Ein Zitat über zwei Zeilen."),
        ("Run `papaia-ctl start` now.", "Run papaia-ctl start now."),
        ("The value of max_class_name stays.", "The value of max_class_name stays."),
        ("Before\n\n---\n\nAfter", "Before. After."),
    ],
)
def test_markdown_is_read_as_sentences(markdown: str, expected: str) -> None:
    assert said(markdown) == expected


@pytest.mark.parametrize(
    "markdown",
    [
        "Davor.\n\n```python\nprint('secret_code')\n```\n\nDanach.",
        "Davor.\n\n~~~~\nsecret_code\n~~~~\n\nDanach.",
        "Davor.\n\n- Punkt\n\n  ```\n  secret_code\n  ```\n\nDanach.",
        "Davor.\n\n| Name | Wert |\n|---|---|\n| secret_code | 1 |\n\nDanach.",
        "Davor.\n\nName | Wert\n---|---\nsecret_code | 1\n\nDanach.",
        "Davor.\n\n$$\nsecret_code = 1\n$$\n\nDanach.",
    ],
)
def test_code_tables_and_formulas_are_left_out(markdown: str) -> None:
    read = said(markdown)

    assert "secret_code" not in read
    assert "Wert" not in read
    assert read.startswith("Davor.") and read.endswith("Danach.")


def test_an_unfinished_code_block_is_left_out_to_the_end() -> None:
    assert said("Davor.\n\n```\nsecret_code") == "Davor."


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("Siehe https://example.org/a?b=1.", "Siehe."),
        ("Siehe (www.example.org) dort.", "Siehe dort."),
        ("Die [Anleitung](https://example.org/x_(y)) hilft.", "Die Anleitung hilft."),
        ("Das stimmt [1](https://example.org) [2](#source-ab).", "Das stimmt."),
        ("Schreib an erika@example.org bitte.", "Schreib an bitte."),
        ("Bild ![Logo](https://example.org/l.png) hier.", "Bild hier."),
        ("Mehr unter <https://example.org>.", "Mehr unter."),
    ],
)
def test_addresses_are_left_out_and_links_keep_their_words(markdown: str, expected: str) -> None:
    assert said(markdown) == expected


def test_an_answer_of_code_only_has_nothing_to_read() -> None:
    assert speech.parts("```\nx = 1\n```") == []
    assert speech.parts("") == []


def test_a_long_answer_is_cut_at_sentences_into_short_parts() -> None:
    text = " ".join(f"Das ist Satz Nummer {i}." for i in range(60))

    found = speech.parts(text, limit=120)

    assert len(found) > 1
    assert all(len(part) <= 120 and part.endswith(".") for part in found)
    assert " ".join(found) == text


def test_a_sentence_longer_than_a_part_is_cut_at_spaces() -> None:
    text = "Wort " * 100 + "Ende."

    found = speech.parts(text, limit=50)

    assert all(len(part) <= 50 for part in found)
    assert " ".join(found).split() == text.split()
    assert speech.parts("x" * 130, limit=50) == ["x" * 50, "x" * 50, "x" * 30 + "."]


@pytest.mark.parametrize(
    "piece",
    ["a", " ", "[", "![", "[x](", "\\[ ", "<!--", "<http://", "a@", "*a ", "`"],
)
def test_a_degenerate_answer_is_prepared_at_once(piece: str) -> None:
    # A model can write such runs, and the preparation holds the event loop. In quadratic
    # time each of them takes many seconds at this length.
    markdown = "x " + piece * (100_000 // len(piece)) + " y"
    started = time.perf_counter()

    speech.parts(markdown)

    assert time.perf_counter() - started < 2
