"""Passages of the text of a file, and how well each matches the words of a question.

A passage is a piece of about `PASSAGE_CHARS` characters (embedding models take a few hundred
tokens at a time) that ends at a paragraph, a line, a
sentence or a space where it can, and never crosses a page. Cutting is deterministic: the same
text and pages give the same passages, so the vector stored for passage n stays the vector of
passage n. `SPLITTER` changes when the cutting does, which makes the vectors anew.

Nothing is stored for the search by words: the passages of the files of one conversation are read
and counted for each question. A word is found as a part of a longer one, so compounds and most
endings match; numbers and short words only as whole words.
"""

from __future__ import annotations

import itertools
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

PASSAGE_CHARS = 1_000
OVERLAP = 150
SPLITTER = 1
# Of a question; more says little and costs time.
MAX_TERMS = 32
_BREAKS = ("\n\n", "\n", ". ", " ")
# Numbers as they are written (dates, amounts, file references), else words.
_WORD = re.compile(r"\d+(?:[.,:/-]\d+)*|\w+")
_ENDINGS = ("ungen", "ung", "ing", "en", "er", "es", "em", "ed", "e", "n", "s")
_STOPWORDS = frozenset(
    """
    aber alle als am an auch auf aus bei bin bis bitte da damit dann das dass dein dem den der
    des die dies diese diesem diesen dieser dieses doch dort du durch ein eine einem einen einer
    eines er es etwas euer fuer für gegen gibt hab habe haben hat hatte hier ich ihr ihre im in
    ist ja kann kein keine können man mein mich mir mit muss nach nicht noch nun nur ob oder ohne
    sehr sein seine sich sie sind so soll um und uns unter vom von vor wann war warum was weil
    welche welchem welchen welcher welches wem wen wenn wer werden wie wieso wird wo wurde zu
    zum zur über datei dateien dokument dokumente seite steht stehen sagt laut
    a about an and any are as at be been but by can could did do does file files for from had has
    have how i if in into is it its me my no not of on or our page please say says should that
    the their them then there these this those to us was we were what when where which who whom
    why will with would you your document documents
    """.split()
)
# BM25.
_K1 = 1.5
_B = 0.75
# How much the words that tell one file apart from the others count for its passages.
_FILE_WEIGHT = 0.5


@dataclass(frozen=True, slots=True)
class Passage:
    start: int
    end: int
    # From 1; None where the pages of the file are not known.
    page: int | None = None


def split(text: str, page_offsets: Sequence[int] | None) -> list[Passage]:
    """The passages of `text`, in their order. `page_offsets`: where each page begins and, last,
    where the last one ends; what lies outside them is on no page."""
    blocks: list[tuple[int, int, int | None]] = [(0, len(text), None)]
    if page_offsets:
        pages = enumerate(itertools.pairwise(page_offsets), 1)
        blocks = [
            (0, page_offsets[0], None),
            *((a, b, n) for n, (a, b) in pages),
            (page_offsets[-1], len(text), None),
        ]
    found: list[Passage] = []
    for low, high, page in blocks:
        start = low
        while start < high:
            end = min(start + PASSAGE_CHARS, high)
            if end < high:
                end = _cut(text, start + PASSAGE_CHARS // 2, end)
            if not text[start:end].isspace():
                found.append(Passage(start, end, page))
            if end >= high:
                break
            back = text.find(" ", end - OVERLAP, end)
            start = back + 1 if back > start else end
    return found


def _cut(text: str, low: int, high: int) -> int:
    for mark in _BREAKS:
        at = text.rfind(mark, low, high)
        if at >= 0:
            return at + len(mark)
    return high


@dataclass(frozen=True, slots=True)
class Term:
    text: str
    # None: found anywhere, also inside a longer word.
    whole: re.Pattern[str] | None = None

    def count(self, folded: str) -> int:
        if self.whole is None:
            return folded.count(self.text)
        return len(self.whole.findall(folded)) if self.text in folded else 0


def terms(query: str) -> list[Term]:
    """What is looked for: the words and numbers of the question, each once."""
    found: dict[str, Term] = {}
    for word in _WORD.findall(query.casefold()):
        if word in _STOPWORDS or (len(word) < 2 and not word.isdigit()):
            continue
        word = _stem(word)
        if any(c.isdigit() for c in word) or len(word) <= 3:
            term = Term(word, re.compile(rf"(?<!\w){re.escape(word)}(?!\w)"))
        else:
            term = Term(word)
        found.setdefault(word, term)
        if len(found) == MAX_TERMS:
            break
    return list(found.values())


def _stem(word: str) -> str:
    if len(word) >= 5 and word.isalpha():
        for ending in _ENDINGS:
            if word.endswith(ending) and len(word) - len(ending) >= 4:
                return word[: -len(ending)]
    return word


@dataclass(frozen=True, slots=True)
class Counted:
    """The words of the question in one file."""

    passages: int
    # Characters of all its passages.
    length: int
    # Passage number -> (its length, how often each term is in it), where one is.
    hits: dict[int, tuple[int, tuple[int, ...]]]
    # The terms the file holds, in its text or name.
    held: frozenset[int]


def count(name: str, text: str, passages: Sequence[Passage], wanted: Sequence[Term]) -> Counted:
    length = 0
    hits: dict[int, tuple[int, tuple[int, ...]]] = {}
    folded_name = name.casefold()
    held = {i for i, term in enumerate(wanted) if term.count(folded_name)}
    for number, passage in enumerate(passages):
        size = passage.end - passage.start
        length += size
        folded = text[passage.start : passage.end].casefold()
        found = tuple(term.count(folded) for term in wanted)
        if any(found):
            hits[number] = (size, found)
            held.update(i for i, n in enumerate(found) if n)
    return Counted(len(passages), length, hits, frozenset(held))


def rank(files: Sequence[Counted], number_of_terms: int) -> list[tuple[int, int]]:
    """(file, passage) of every passage that holds a term, the best match first: BM25 over the
    passages of all files, and more for a file that holds words the others do not (the contract
    with the named company among twenty)."""
    total = sum(f.passages for f in files)
    if not total:
        return []
    average = sum(f.length for f in files) / total
    in_passages = [0] * number_of_terms
    in_files = [0] * number_of_terms
    for counted in files:
        for _, found in counted.hits.values():
            for i, n in enumerate(found):
                in_passages[i] += bool(n)
        for i in counted.held:
            in_files[i] += 1
    idf = [_idf(total, n) for n in in_passages]
    file_idf = [_idf(len(files), n) for n in in_files]
    scored: list[tuple[float, int, int]] = []
    for index, counted in enumerate(files):
        bonus = _FILE_WEIGHT * sum(file_idf[i] for i in counted.held)
        for number, (size, found) in counted.hits.items():
            norm = _K1 * (1 - _B + _B * size / average)
            score = sum(idf[i] * n * (_K1 + 1) / (n + norm) for i, n in enumerate(found) if n)
            scored.append((score + bonus, index, number))
    scored.sort(key=lambda s: (-s[0], s[1], s[2]))
    return [(index, number) for _, index, number in scored]


def _idf(all_of_them: int, with_term: int) -> float:
    return math.log(1 + (all_of_them - with_term + 0.5) / (with_term + 0.5))
