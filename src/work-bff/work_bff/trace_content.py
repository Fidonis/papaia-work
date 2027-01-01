"""What the traces of debug show of an answer: what went into each model call and came out of it,
and the arguments and results of the tool calls (trace contract, version 1).

Content leaves the workplace here, so every text is judged before it is put into a span, and again
right before it is sent (`Content.redact`, `work_bff.tracing`). A text that may not be shown is
replaced by a notice that names its level:

- **Class.** Each text has the data class of where it came from (`Origin`). Above the class the
  release shows, or not known, it is replaced (`data_class`).
- **What the model wrote** has at least the highest class of everything it saw in that call, also of
  texts replaced here (`Transcript.seen`), and is unknown where one of them is, or where the memory
  of the platform went along: the gateway adds its entries and does not tell. Otherwise an answer
  could repeat a text that is hidden next to it. The class is kept with the answer
  (`messages.data_class`) and holds when it comes back as history. The same goes for the result of a
  tool, which may repeat its arguments.
- **Time.** A text from before the release is replaced (`no_release`): each message keeps the
  release it was written under (`messages.trace_debug_id`).

- **Credentials** are left out whatever the class (`work_bff.trace_credentials`), and one found in
  any text of an answer also where it comes back in another. That does not change the class of the
  text. Where one is suspected but cannot be told from the rest, the whole text is replaced as one
  of an unknown class, and what the model wrote after seeing it is unknown too.

Pictures, files and `data:` addresses are left out in any case; of a file only the text read from it
can show, with the class of files. What the model thought before its answer is not recorded. No text
is logged, and no error here reaches an answer.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple, Protocol

from work_bff.mcp.model import DATA_CLASSES, class_rank
from work_bff.trace_credentials import Credentials

logger = logging.getLogger(__name__)

INPUT, OUTPUT = "gen_ai.input.messages", "gen_ai.output.messages"
ARGUMENTS, RESULT = "gen_ai.tool.call.arguments", "gen_ai.tool.call.result"
DATA_CLASS, REASON = "papaia.data_class", "papaia.redaction.reason"
# Characters of one field: the contract removes a longer one.
LIMIT = 65_536
# What is looked at of the messages of one call, the newest first: a judgement holds up the one
# process of the workplace, and a field takes no more anyway.
MOST_CHARS = 2 * LIMIT
MOST_MESSAGES = 400

EXCLUDED, HALTED, NO_RELEASE, TOO_HIGH = "excluded", "halted", "no_release", "data_class"
NOTICE = (
    "Hier ist etwas passiert. Der Inhalt wird wegen der Vertraulichkeitsstufe „{level}“ nicht "
    "angezeigt."
)
UNKNOWN = "unknown"
LEVELS = {
    "public": "öffentlich",
    "internal": "intern",
    "partner_contact": "Geschäftskontakt",
    "personal": "persönlich",
    "employee": "Beschäftigtendaten",
    "confidential": "vertraulich",
    "special": "besondere Kategorie",
    "professional_secret": "Berufsgeheimnis",
    UNKNOWN: "unbekannt",
}
# The class of what the organisation wrote of the instructions of a step, which nobody names, and
# the least of what a person wrote about themselves or for their own work (`engine/prompts.py`).
INSTRUCTIONS = "internal"
PERSONAL = "personal"

DATA_LEFT_OUT = "(embedded data left out)"
SHORTENED = "… (shortened)"
PICTURE = "(picture left out)"
# Characters of one answer that are looked through for credentials; the class of what comes after
# them is not known.
MOST_LOOKED = 32 * LIMIT
# The key of a waiting step's first message that holds where its texts came from.
_HELD = "origins"


def notice(data_class: str | None) -> str:
    return NOTICE.format(level=LEVELS[data_class or UNKNOWN])


def combined(classes: Iterable[str | None]) -> str | None:
    """The highest of the classes; None (not known) where one is not known or off the scale."""
    found = list(classes)
    if not found or any(c not in DATA_CLASSES for c in found):
        return None
    return max((c for c in found if c is not None), key=class_rank)


# The classes of what stands in the instructions, by where it came from. The traces judge the texts
# by these, and the notice of debug says by the same what is readable (`readable`).


def own_words(text: str) -> str | None:
    """What a person wrote about themselves or for their own work; `text`: the class of typing."""
    return combined([PERSONAL, text])


def project_with_files(text: str, files: str) -> str | None:
    return combined([own_words(text), files])


def opened_beside(source: str) -> str | None:
    """The table of an analysis or an open mailbox; `source`: the class of files, or of mail."""
    return combined([PERSONAL, source])


@dataclass(frozen=True, slots=True)
class Readable:
    """Which texts a release shows under the classes the installation has set. The notice of debug
    is the only place where people are told, so it says this and nothing of its own."""

    # What people type.
    written: bool
    # What they say about themselves, templates of their own, projects without files.
    personal: bool
    files: bool
    projects_with_files: bool
    tables: bool
    mail: bool


def readable(limit: str, *, text: str, files: str, mail: str) -> Readable:
    """`limit` is the highest class of the release."""

    def shows(level: str | None) -> bool:
        return level in DATA_CLASSES and class_rank(level) <= class_rank(limit)

    return Readable(
        written=shows(text),
        personal=shows(own_words(text)),
        files=shows(files),
        projects_with_files=shows(project_with_files(text, files)),
        tables=shows(opened_beside(files)),
        mail=shows(opened_beside(mail)),
    )


class Origin(NamedTuple):
    """Where a text came from: its class, None where nobody knows it, and the debug release it was
    written under, empty for none."""

    data_class: str | None
    release: str = ""


class Part(NamedTuple):
    """The next `size` characters of a message, or with None all that is left of it."""

    size: int | None
    origin: Origin


# The parts of one message, in order. All texts of a message of the model have one origin.
Mark = tuple[Part, ...]


def whole(data_class: str | None, release: str = "") -> Mark:
    return (Part(None, Origin(data_class, release)),)


class Limits(Protocol):
    """A debug release, as far as content asks it (`tracing.Release`)."""

    @property
    def id(self) -> str: ...

    @property
    def max_class(self) -> str: ...


# --- texts ------------------------------------------------------------------------------------

_ADDRESS = re.compile(
    r"data:\s*(?:[a-z0-9.+*-]+\\?/[a-z0-9.+*-]+)?(?:;[^,;\s\"'<>()]*+)*+,", re.IGNORECASE
)
_ENCODED_LINES = re.compile(r"(?:\s+[A-Za-z0-9+/=_-]{40,}+)*+")
_END = re.compile(r"[\s\"'<>)]")
_SVG_END = re.compile(r"</svg>", re.IGNORECASE)
# Long runs of encoded bytes without an address, in one piece or in lines.
_ENCODED = re.compile(
    r"(?<![A-Za-z0-9+/_-])"
    r"(?:(?:[A-Za-z0-9+/_-]{60,}+(?:\s|\\[rn])++){3,}+[A-Za-z0-9+/_-]*+|[A-Za-z0-9+/_-]{240,}+)=*+"
)


def _address_end(text: str, start: int, end: int) -> int:
    """Where the data of the address at `start` ends, whose data begins at `end`."""
    if text[end : end + 5].lower() in ("<svg ", "<svg>", "<?xml"):
        svg = _SVG_END.search(text, end)
        return len(text) if svg is None else svg.end()
    opened = text[start - 1] if start else ""
    closing = {'"': '"', "'": "'", "(": ")"}.get(opened)
    if closing:
        close = text.find(closing, end)
        return len(text) if close < 0 else close
    found = _END.search(text, end)
    if found is None:
        return len(text)
    lines = _ENCODED_LINES.match(text, found.start())
    return lines.end() if lines is not None else found.start()


def _without_data(text: str) -> str:
    kept: list[str] = []
    done = 0
    for found in _ADDRESS.finditer(text):
        if found.start() < done:
            continue
        kept += [text[done : found.start()], DATA_LEFT_OUT]
        done = _address_end(text, found.start(), found.end())
    return _ENCODED.sub(DATA_LEFT_OUT, "".join([*kept, text[done:]]))


def _start_of(text: str) -> tuple[str, bool]:
    """As much of a text as a field can hold, without halves of characters, and whether there is
    more."""
    start = text[: _between(text, LIMIT)] if len(text) > LIMIT else text
    cut = len(start) < len(text)
    return start.replace("\x00", "").encode("utf-8", "replace").decode("utf-8"), cut


def _clean(text: str, credentials: Credentials) -> str | None:
    """`text` without credentials, embedded data and halves of characters; None where a credential
    is suspected that cannot be told from the rest. Of a very long one only the start is looked at,
    as much as a field takes at most, and the rest counts as cut."""
    start, cut = _start_of(text)
    found = credentials.clean(start)
    return None if found is None else _without_data(found) + (SHORTENED if cut else "")


def _joined(text: str, cut: int) -> bool:
    """Whether a cut before `cut` would part a character made of several code points."""
    after, before = text[cut], text[cut - 1]
    return (
        bool(unicodedata.combining(after))
        or after in "‍︎️"
        or "\U0001f3fb" <= after <= "\U0001f3ff"
        or before == "‍"
    )


def _between(text: str, cut: int) -> int:
    """`cut`, or a little before it where it would part a character."""
    for _ in range(16):
        if not (0 < cut < len(text) and _joined(text, cut)):
            break
        cut -= 1
    return cut


def _encoded(text: str) -> int:
    """The characters `text` takes inside JSON."""
    return len(json.dumps(text, ensure_ascii=False)) - 2


def _cut(text: str, room: int, size: Callable[[str], int]) -> str:
    """As much of the start of `text` as takes no more than `room`, and the word that it is cut."""
    if size(text) <= room:
        return text
    room -= len(SHORTENED)
    low, high = 0, min(len(text), max(room, 0))
    while low < high:
        middle = (low + high + 1) // 2
        if size(text[:middle]) <= room:
            low = middle
        else:
            high = middle - 1
    return text[: _between(text, low)] + SHORTENED if room >= 0 else ""


# --- one span ---------------------------------------------------------------------------------


@dataclass(slots=True)
class Content:
    """The content fields of a span, ready to be sent, and the class and reason that go with them.
    `level` is the highest class of all of it, also of what is replaced; None: not known."""

    fields: dict[str, str]
    data_class: str | None
    reason: str | None
    level: str | None
    size: int = 0

    def __post_init__(self) -> None:
        self._weigh()

    def _weigh(self) -> None:
        """The bytes it takes in a request."""
        self.size = sum(
            len(json.dumps(text, ensure_ascii=False).encode()) for text in self.fields.values()
        )

    def redact(self, reason: str) -> None:
        """Replaces every text; the texts are gone then."""
        self.fields = dict.fromkeys(self.fields, notice(self.level))
        self.data_class, self.reason = self.level, reason
        self._weigh()

    def attributes(self) -> dict[str, str]:
        rest = {DATA_CLASS: self.data_class, REASON: self.reason}
        return {**self.fields, **{key: value for key, value in rest.items() if value}}


@dataclass(slots=True)
class _Text:
    """A text inside a message: its place in `part`, and whether it is a notice."""

    part: dict[str, Any]
    key: str
    replaced: bool


@dataclass(slots=True)
class _Judge:
    """Judges the texts of one span."""

    release: Limits
    credentials: Credentials
    shown: list[str] = field(default_factory=list)
    hidden: list[str | None] = field(default_factory=list)
    reasons: set[str] = field(default_factory=set)
    # A field whose every text is replaced, with the classes of those.
    emptied: dict[str, list[str | None]] = field(default_factory=dict)
    fields: dict[str, str] = field(default_factory=dict)

    def text(self, text: str, origin: Origin) -> tuple[str, bool]:
        """The text or its notice, and whether it is the notice."""
        known = origin.data_class if origin.data_class in DATA_CLASSES else None
        if origin.release != self.release.id:
            self.reasons.add(NO_RELEASE)
        elif known is None or class_rank(known) > class_rank(self.release.max_class):
            self.reasons.add(TOO_HIGH)
        else:
            cleaned = _clean(text, self.credentials)
            if cleaned is not None:
                self.shown.append(known)
                return cleaned, False
            self.reasons.add(TOO_HIGH)
            known = None
        self.hidden.append(known)
        return notice(known), True

    def plain(self, key: str, text: str, origin: Origin) -> None:
        judged, replaced = self.text(text, origin)
        if replaced:
            self.emptied[key] = self.hidden[-1:]
        else:
            self.fields[key] = _cut(judged, LIMIT, len)

    def messages(
        self, key: str, said: list[tuple[dict[str, Any], list[_Text]]], skipped: int = 0
    ) -> None:
        """A field of messages; `said` holds each with its texts, `skipped` counts those after the
        first that were not looked at."""
        texts = [text for _, found in said for text in found]
        if not texts:
            return
        if all(text.replaced for text in texts):
            self.emptied[key] = self.hidden[-len(texts) :]
        else:
            self.fields[key] = _fitted(said, skipped)

    def content(self) -> Content | None:
        if not self.fields and not self.emptied:
            return None
        level = combined([*self.shown, *self.hidden])
        # With nothing left to show, every notice names the level of the span.
        data_class = combined(self.shown) if self.fields else level
        for key, classes in self.emptied.items():
            self.fields[key] = notice(combined(classes) if self.shown else level)
        reason = next((r for r in (NO_RELEASE, TOO_HIGH) if r in self.reasons), None)
        return Content(self.fields, data_class, reason, level)


def _remark(count: int) -> tuple[dict[str, Any], list[_Text]]:
    remark = f"({count} earlier messages left out)"
    return {"role": "system", "parts": [{"type": "text", "content": remark}]}, []


def _fitted(said: list[tuple[dict[str, Any], list[_Text]]], skipped: int) -> str:
    """The messages as JSON within `LIMIT`. Long texts are cut, the longest first; where there are
    too many messages for that, the oldest after the instructions are left out."""
    first = 1 if said[0][0]["role"] == "system" and len(said) > 1 else 0
    if skipped:
        said.insert(first, _remark(skipped))
        first += 1

    def encoded() -> str:
        return json.dumps([m for m, _ in said], ensure_ascii=False, separators=(",", ":"))

    found = encoded()
    if len(found) <= LIMIT:
        return found
    free = {id(t): str(t.part[t.key]) for _, texts in said for t in texts if not t.replaced}

    # So much of each text, if it has it, is worth a message.
    least = 200
    for _, found_texts in said:
        for t in found_texts:
            if id(t) in free:
                t.part[t.key] = ""
    needs = [
        len(json.dumps(message, ensure_ascii=False, separators=(",", ":")))
        + 1
        + sum(min(len(free[id(t)]), least) for t in texts if id(t) in free)
        for message, texts in said
    ]
    size = sum(needs)
    left_out = 0
    while len(said) - left_out > first + 1 and size > LIMIT - 200:
        size -= needs[first + left_out]
        left_out += 1
    if left_out:
        start = first - 1 if skipped else first
        said[start : first + left_out] = [_remark(skipped + left_out)]
    room = LIMIT - len(encoded())
    texts = sorted(
        ((_encoded(free[id(t)]), t) for _, ts in said for t in ts if id(t) in free),
        key=lambda found: found[0],
    )
    for index, (_, t) in enumerate(texts):
        part = _cut(free[id(t)], room // (len(texts) - index), _encoded)
        t.part[t.key] = part
        room -= _encoded(part)
    return encoded()


# --- what the engine hands over ---------------------------------------------------------------


class Source(Protocol):
    """Content of a call, judged when its span ends."""

    def content(self, release: Limits) -> Content | None: ...


@dataclass(slots=True)
class Transcript:
    """The messages of a step as the model gets them, and where their texts came from."""

    messages: list[dict[str, Any]]
    marks: list[Mark]
    # The release the step runs under, empty for none: what is added now was written under it.
    release: str = ""
    # Of the whole answer, also of its other calls.
    credentials: Credentials = field(default_factory=Credentials)
    _looked: int = 0
    _chars: int = 0

    async def look(self) -> None:
        """Finds the credentials in what was added since the last look, before the model sees it.
        A text with one that cannot be told from the rest gets no known class. Lets other work go on
        between two messages, and never fails."""
        while self._looked < min(len(self.messages), len(self.marks)):
            index = self._looked
            self._looked += 1
            self.marks[index] = self._judged(self.messages[index], self.marks[index])
            await asyncio.sleep(0)
        # Now all are known: what a span shows is made ready here, one message after the other.
        for index in range(max(0, len(self.messages) - MOST_MESSAGES), len(self.messages)):
            with contextlib.suppress(Exception):  # it is tried again for the span
                for text, _ in _pieces(_content(self.messages[index]), self.marks[index], ""):
                    self.credentials.clean(_start_of(text)[0])
            await asyncio.sleep(0)

    def _judged(self, message: dict[str, Any], mark: Mark) -> Mark:
        pieces = _pieces(_content(message), mark, self.release)
        if [origin for _, origin in pieces] != [part.origin for part in mark]:
            # A part without text, or a mark that does not fit: looked at as one text.
            pieces = [(_content(message), part.origin) for part in mark]
        known = [self._certain(text) for text, _ in pieces]
        calls = message.get("tool_calls") or []
        if not all([self._certain(str(c["function"]["arguments"] or "")) for c in calls]):
            known = [False] * len(mark)
        return tuple(
            part if certain else Part(part.size, Origin(None, part.origin.release))
            for part, certain in zip(mark, known, strict=True)
        )

    def _certain(self, text: str) -> bool:
        self._chars += len(text)
        return self._chars <= MOST_LOOKED and certain(text, self.credentials)

    def add(self, message: dict[str, Any], data_class: str | None) -> None:
        self.messages.append(message)
        self.marks.append(whole(data_class, self.release))

    def seen(self) -> str | None:
        """The class of everything in it, also of what a trace does not show."""
        if len(self.marks) != len(self.messages):
            return None
        return combined(part.origin.data_class for mark in self.marks for part in mark)

    def asked(self) -> str | None:
        """The class of the last message with tool calls: of their arguments."""
        pairs = list(zip(self.messages, self.marks, strict=False))
        for message, mark in reversed(pairs):
            if message.get("tool_calls"):
                return combined(part.origin.data_class for part in mark)
        return None

    def copy(self) -> Transcript:
        return Transcript(list(self.messages), list(self.marks), self.release, self.credentials)


@dataclass(slots=True)
class ModelCall:
    """A model call: what it got, and what it has written so far (`text` and `calls` grow with the
    stream). `named` gives the name of a tool as a trace may hold it."""

    got: Transcript
    data_class: str | None
    named: Callable[[str], str] = lambda _name: "other"
    text: list[str] = field(default_factory=list)
    calls: dict[int, dict[str, Any]] = field(default_factory=dict)

    def _written(self) -> list[str]:
        return ["".join(self.text), *(str(call["arguments"]) for call in self.calls.values())]

    async def look(self) -> None:
        """Looks for credentials in what the model wrote, before its span is made: other work goes
        on in between. Without it `content` does the same at once."""
        for text in self._written():
            certain(text, self.got.credentials)
            await asyncio.sleep(0)
            with contextlib.suppress(Exception):
                self.got.credentials.clean(_start_of(text)[0])
            await asyncio.sleep(0)

    def content(self, release: Limits) -> Content | None:
        # What the model wrote may name a credential that stands in the messages without a name.
        for text in self._written():
            certain(text, self.got.credentials)
        judge = _Judge(release, self.got.credentials)
        ids: dict[str, str] = {}
        said = []
        start = self._start()
        for index, message in enumerate(self.got.messages):
            if 0 < index < start:
                continue
            mark = self.got.marks[index] if index < len(self.got.marks) else ()
            said.append(self._message(judge, message, mark, ids))
        judge.messages(INPUT, [pair for pair in said if pair[0]["parts"]], max(start - 1, 0))
        calls = [
            {"id": call["id"], "function": {"name": call["name"], "arguments": call["arguments"]}}
            for _, call in sorted(self.calls.items())
        ]
        answer = {"role": "assistant", "content": "".join(self.text), "tool_calls": calls}
        judge.messages(
            OUTPUT, [self._message(judge, answer, whole(self.data_class, self.got.release), ids)]
        )
        return judge.content()

    def _start(self) -> int:
        """The first message after the instructions that is looked at; the last one always is."""
        messages = self.got.messages
        start, chars = len(messages), 0
        while start > 1 and len(messages) - start < MOST_MESSAGES:
            if start < len(messages) and chars >= MOST_CHARS:
                break
            start -= 1
            chars += _chars(messages[start])
        return start

    def _message(
        self, judge: _Judge, message: dict[str, Any], mark: Mark, ids: dict[str, str]
    ) -> tuple[dict[str, Any], list[_Text]]:
        parts: list[dict[str, Any]] = []
        texts: list[_Text] = []

        def add(part: dict[str, Any], key: str, text: str, origin: Origin) -> None:
            part[key], replaced = judge.text(text, origin)
            parts.append(part)
            texts.append(_Text(part, key, replaced))

        content = message.get("content")
        pictures = 0
        if isinstance(content, list):
            pictures = sum(1 for p in content if p.get("type") != "text")
        pieces = _pieces(_content(message), mark, judge.release.id)
        if message["role"] == "tool":
            given = str(message.get("tool_call_id") or "")
            number = ids.setdefault(given, f"call_{len(ids) + 1}")
            for text, origin in pieces:
                add({"type": "tool_call_response", "id": number}, "response", text, origin)
        else:
            for text, origin in pieces:
                add({"type": "text"}, "content", text, origin)
        parts += [{"type": "text", "content": PICTURE}] * pictures
        origin = Origin(combined(p.origin.data_class for p in mark), _release(mark))
        for call in message.get("tool_calls") or []:
            # The id is the model's own word: it gets a number in its place.
            number = ids[str(call["id"] or "")] = f"call_{len(ids) + 1}"
            function = call["function"]
            part = {"type": "tool_call", "id": number, "name": self.named(str(function["name"]))}
            add(part, "arguments", str(function["arguments"] or "{}"), origin)
        return {"role": message["role"], "parts": parts}, texts


def _content(message: dict[str, Any]) -> str:
    """The text of a message, without its pictures."""
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(str(p.get("text") or "") for p in content if p.get("type") == "text")
    return str(content or "")


def certain(text: str, credentials: Credentials) -> bool:
    """Whether every credential suspected in `text` was found. An error says nothing of the text."""
    try:
        start, cut = _start_of(text)
        found = credentials.look(start)
        return credentials.look(text[max(len(start) - 200, 0) :]) and found if cut else found
    except Exception as exc:
        logger.warning("credentials not looked for in a text of debug: %s", type(exc).__name__)
        return False


def _chars(message: dict[str, Any]) -> int:
    """About as many characters as the message takes to judge."""
    content = message.get("content") or ""
    if isinstance(content, list):
        content = "".join(str(p.get("text") or "") for p in content)
    return min(len(content), LIMIT) + sum(
        min(len(call["function"]["arguments"] or ""), LIMIT)
        for call in message.get("tool_calls") or []
    )


def _release(mark: Mark) -> str:
    found = {part.origin.release for part in mark}
    return found.pop() if len(found) == 1 else ""


def _pieces(text: str, mark: Mark, release: str) -> list[tuple[str, Origin]]:
    """The parts of a text with their origins. A mark that does not fit says nothing: then the class
    is not known."""
    pieces: list[tuple[str, Origin]] = []
    at = 0
    for size, origin in mark:
        end = len(text) if size is None else at + size
        pieces.append((text[at:end], origin))
        at = end
    if at != len(text):
        pieces = [(text, Origin(None, release))]
    return [(piece, origin) for piece, origin in pieces if piece]


@dataclass(slots=True)
class ToolCall:
    """A tool call: its arguments, which the model wrote, and the result, None without one."""

    arguments: dict[str, Any] | str
    release: str
    data_class: str | None
    result: str | None = None
    result_class: str | None = None
    credentials: Credentials = field(default_factory=Credentials)

    def _given(self) -> str:
        given = self.arguments
        return given if isinstance(given, str) else json.dumps(given, ensure_ascii=False)

    def judge_arguments(self) -> str | None:
        """Their class, after a look for credentials in them."""
        if not certain(self._given(), self.credentials):
            self.data_class = None
        return self.data_class

    def returned(self, text: str, data_class: str | None) -> str | None:
        """The result; returns its class, after a look for credentials in it."""
        self.result = text
        self.result_class = data_class if certain(text, self.credentials) else None
        return self.result_class

    def content(self, release: Limits) -> Content | None:
        judge = _Judge(release, self.credentials)
        text = self._given()
        judge.plain(ARGUMENTS, text or "{}", Origin(self.data_class, self.release))
        if self.result is not None:
            judge.plain(RESULT, self.result, Origin(self.result_class, self.release))
        return judge.content()


# --- a step that waits for a decision ---------------------------------------------------------


def hold(messages: list[dict[str, Any]], marks: Sequence[Mark]) -> list[dict[str, Any]]:
    """The messages of a paused step as they are kept, with the origins of their texts."""
    if not messages:
        return messages
    kept = [[[size, *origin] for size, origin in mark] for mark in marks]
    return [{**messages[0], _HELD: kept}, *messages[1:]]


def held(context: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[Mark] | None]:
    """Kept messages as a model request takes them, and the origins; None where none were kept."""
    if not context or _HELD not in context[0]:
        return context, None
    first = dict(context[0])
    kept = first.pop(_HELD)
    marks = [
        tuple(Part(size, Origin(data_class, release)) for size, data_class, release in mark)
        for mark in kept
    ]
    return [first, *context[1:]], marks
