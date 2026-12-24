"""The text of an answer as it is read aloud, in parts the speech route takes one at a time.

An answer is Markdown. Code blocks, tables, block formulas and web or mail addresses are left
out: nobody can follow them by ear. A link keeps its words, a citation number goes. The parts are
short, so the first one plays soon and a person who stops costs nothing further.
"""

from __future__ import annotations

import re

# Characters of one speech request.
PART_CHARS = 600

# Every pattern here runs on the event loop over text a model wrote, so none may take more than
# linear time: what a repetition has gone through without a match, a later start does not go
# through again (tests/work-bff/test_speech.py).

_QUOTE = re.compile(r"^[ \t]*(?:>[ \t]?)+", re.MULTILINE)
# A fenced block, also an unfinished one (a stopped answer).
_FENCE = re.compile(
    r"^[ \t]*(?P<fence>`{3,}|~{3,}).*?(?:^[ \t]*(?P=fence)[`~]*[ \t]*$|\Z)",
    re.MULTILINE | re.DOTALL,
)
_FORMULA = re.compile(r"\$\$.*?\$\$|\\\[(?:(?!\\\[).)*?\\\]", re.DOTALL)
_COMMENT = re.compile(r"<!--(?:(?!<!--).)*?-->", re.DOTALL)
_TARGET = r"\((?:[^()\n]|\([^()\n]*\))*\)"
_IMAGE = re.compile(r"!\[[^\[\]\n]*\]" + _TARGET)
_CITATION = re.compile(r"\[\^?\d+\](?:" + _TARGET + r")?")
_LINK = re.compile(r"\[([^\[\]\n]*)\]" + _TARGET)
_DEFINITION = re.compile(r"^[ \t]*\[[^\]\n]+\]:[ \t]*\S.*$", re.MULTILINE)
_AUTOLINK = re.compile(r"<(?:https?://|mailto:)[^<>\s]*>")
_TAG = re.compile(r"</?[A-Za-z][^<>\n]*>")
# An address ends before the punctuation of the sentence around it.
_ADDRESS = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]]*[^\s<>()\[\].,;:!?'\"]")
_MAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_CODE = re.compile(r"`+([^`\n]*)`+")
_STRONG = re.compile(r"\*\*|__|~~")
_STARRED = re.compile(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])")
_UNDERLINED = re.compile(r"(?<!\w)_(?=\S)([^_\n]+?)(?<=\S)_(?!\w)")
_RULE = re.compile(r"^[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+")
_BULLET = re.compile(r"^[ \t]*(?:[-*+][ \t]+(?:\[[ xX]\][ \t]+)?)")
_NUMBERED = re.compile(r"^[ \t]*\d{1,3}[.)][ \t]+")
_SENTENCES = re.compile(r"(?<=[.!?])\s+")
_BEFORE_PUNCTUATION = re.compile(r" ([,.;:!?])")


def _table_rule(line: str) -> bool:
    text = line.strip()
    return "|" in text and "-" in text and set(text) <= set("|-: \t")


def _without_tables(lines: list[str]) -> list[str]:
    kept: list[str] = []
    inside = False
    for line in lines:
        if _table_rule(line):
            # The line above is the table's head.
            if kept and "|" in kept[-1]:
                kept.pop()
            inside = True
            continue
        if inside and "|" in line:
            continue
        inside = False
        if line.lstrip().startswith("|"):
            continue
        kept.append(line)
    return kept


def _inline(line: str) -> str:
    line = _IMAGE.sub("", line)
    line = _CITATION.sub("", line)
    line = _LINK.sub(r"\1", line)
    line = _AUTOLINK.sub("", line)
    line = _TAG.sub("", line)
    line = _MAIL.sub("", _ADDRESS.sub("", line))
    line = _CODE.sub(r"\1", line)
    line = _STRONG.sub("", line)
    line = _UNDERLINED.sub(r"\1", _STARRED.sub(r"\1", line))
    # What an address leaves behind. Runs of blanks are one blank first, so that nothing looks
    # through a long run again from each of its characters.
    line = " ".join(line.split()).replace("( )", "()").replace("()", "")
    return _BEFORE_PUNCTUATION.sub(r"\1", " ".join(line.split()))


def _blocks(markdown: str) -> list[str]:
    """The paragraphs, headings and list items of the answer as plain sentences."""
    text = _QUOTE.sub("", markdown.replace("\r\n", "\n"))
    for pattern in (_FENCE, _FORMULA, _COMMENT, _DEFINITION):
        text = pattern.sub("\n", text)
    blocks: list[str] = []
    current: list[str] = []

    def close() -> None:
        said = " ".join(current)
        current.clear()
        if any(c.isalnum() for c in said):
            blocks.append(said if said[-1] in ".!?:;," else f"{said}.")

    for line in _without_tables(text.split("\n")):
        if not line.strip() or _RULE.match(line):
            close()
            continue
        heading = _HEADING.match(line)
        bullet = _BULLET.match(line)
        if heading or bullet or _NUMBERED.match(line):
            close()
        if heading:
            line = line[heading.end() :]
        elif bullet:
            line = line[bullet.end() :]
        said = _inline(line)
        if said:
            current.append(said)
        if heading:
            close()
    close()
    return blocks


def _pieces(sentence: str, limit: int) -> list[str]:
    """A sentence longer than a part, cut at spaces."""
    pieces: list[str] = []
    while len(sentence) > limit:
        cut = sentence.rfind(" ", 0, limit + 1)
        cut = cut if cut > 0 else limit
        pieces.append(sentence[:cut].rstrip())
        sentence = sentence[cut:].lstrip()
    return [*pieces, sentence] if sentence else pieces


def parts(markdown: str, limit: int = PART_CHARS) -> list[str]:
    """What is read of the answer, in parts of at most `limit` characters; empty when nothing
    of it can be read aloud."""
    found: list[str] = []
    for block in _blocks(markdown):
        for sentence in _SENTENCES.split(block):
            for piece in _pieces(sentence, limit):
                if found and len(found[-1]) + 1 + len(piece) <= limit:
                    found[-1] = f"{found[-1]} {piece}"
                else:
                    found.append(piece)
    return found
