"""Credentials in the content of the traces of debug (`work_bff.trace_content`): passwords, tokens,
keys and cookies that a person typed, a model wrote or a tool returned. They are left out whatever
class the text has. What the model gets is not touched.

First the names of fields decide, in JSON also where it is packed into a text again; then patterns,
for text, XML, addresses, headers and keys. The value is replaced by `LEFT_OUT`. Where a credential
is suspected and cannot be told from the rest for certain, `Credentials.clean` returns None: the
whole text is then replaced.

What was found once is looked for word by word in every further text of the same answer, also where
the model repeats it without a name (`Credentials`).

**Limits:** a password in an ordinary sentence is found only where it looks like one, for example by
a digit in it; no pattern finds every one. A value that comes back changed, backwards or in pieces,
is not found again, and neither is one shorter than `SHORTEST`.

Every pattern goes over the text once: none starts again at each character of a long run.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import pairwise
from typing import Any
from urllib.parse import quote

LEFT_OUT = "(credential left out)"
# How often JSON may be packed into a text of JSON; beyond that nobody reads it.
_PACKED = 6
# A shorter value is not looked for elsewhere: it would be part of harmless words.
SHORTEST = 6
# So many values at most; with more nobody can say that none comes back.
MOST_VALUES = 200
# A long text is looked through in pieces of this length.
_PIECE = 65_536

# Parts of a name that say it wherever they stand in it, without separators.
_STRONG = re.compile(
    r"passwor[dt]|passwört|passwoert|kennwort|kennwört|kennwoert|passphrase|passwd|pwd"
    r"|credential|zugangsdaten|anmeldedaten|zugangsschlüssel|zugriffsschlüssel|apikey|apischlüssel"
    r"|secret(?!ar)|geheimnis|privatekey|accesskey|signingkey|encryptionkey|authorization"
    r"|sessionid|sessionkey|setcookie|securitytoken|passcode|zugangscode|accountkey|sharedkey"
)
# Whole words of a name.
_WORDS = frozenset(
    "pass pw psk pin auth csrf xsrf sig signature cookie cookies jwt otp sid bearer "
    "schlüssel".split()
)
_TOKENS = frozenset({"token", "tokens"})
# With one of these a token is counted or described, not given.
_ABOUT_TOKENS = frozenset("type count usage limit budget max min total used".split())
# What stands for a credential in a program or a form; as words they stand elsewhere too.
_PLACEHOLDERS = frozenset(
    "string number boolean object required optional password passwort hidden secret example "
    "return undefined bearer".split()
)
# Said of an address only: elsewhere they name other things.
_IN_ADDRESS = frozenset({"key", "code"})
_NAMES = frozenset("name key field header parameter param feld schlüssel".split())
_VALUES = frozenset("value content val wert inhalt".split())

# A part of every name above: a text without one is not searched for names.
_HINT = re.compile(
    "pass|kennw|pwd|pw|psk|credential|zugang|zugriff|anmelde|key|code|schlüssel|secret|geheimnis|auth"
    "|session|cookie|token|pin|csrf|xsrf|sig|jwt|otp|sid|bearer",
    re.IGNORECASE,
)
# No name and value fit into a shorter text.
_LEAST = 5

_WORD = re.compile(r"[A-ZÄÖÜ]+(?![a-zäöüß])|[A-ZÄÖÜ]?[a-zäöüß]+")
_NAME_MAX = 80


@lru_cache(maxsize=4096)
def _kind(name: str) -> str:
    """`secret` for the name of a credential, `token` for one that can also be a number of tokens,
    else empty."""
    if _STRONG.search("".join(c for c in name.casefold() if c.isalpha())):
        return "secret"
    words = {word.casefold() for word in _WORD.findall(name)}
    if words & _WORDS:
        return "secret"
    return "token" if words & _TOKENS and not words & _ABOUT_TOKENS else ""


def _is_name(text: str) -> bool:
    return len(text) <= _NAME_MAX and not any(c.isspace() for c in text) and bool(_kind(text))


def _looks_secret(word: str) -> bool:
    """A word nobody would write in a sentence: with a digit or a special character, and neither a
    date nor a short number."""
    word = word.strip("\"'.,;:!?()[]")
    if "://" in word:
        return False
    if re.fullmatch(r"[\d.:/,-]+", word):
        return len(word) >= 6 and word.isdigit()
    return len(word) >= 4 and any(c.isdigit() or c in "!$%#*^~=+@&" for c in word)


def _is_mixed(word: str) -> bool:
    """Letters with digits, as long as a credential: no name of a file, a norm or a date."""
    word = word.strip("\"'`.,;:!?()[]{}*|„“”")
    return (
        len(word) >= 8
        and "." not in word
        and any(c.isdigit() for c in word)
        and any(c.isalpha() for c in word)
    )


# --- JSON -------------------------------------------------------------------------------------


class _Pairs(list[tuple[str, Any]]):
    """An object of JSON with every pair, also of a name given twice."""


def _holds(name: str, value: Any) -> bool:
    """Whether `value` under `name` is a credential."""
    if value is None or isinstance(value, bool) or value in ("", [], {}):
        return False
    kind = _kind(name[-_NAME_MAX:])
    number = isinstance(value, int | float) or (isinstance(value, str) and value.isdigit())
    return kind == "secret" or (kind == "token" and not number)


def _object(pairs: _Pairs, packed: int, values: set[str]) -> dict[str, Any]:
    named = any(
        key.casefold() in _NAMES and isinstance(value, str) and _is_name(value)
        for key, value in pairs
    )
    found: dict[str, Any] = {}
    for key, value in pairs:
        if _holds(key, value) or (named and key.casefold() in _VALUES and value is not None):
            values.update(_leaves(value))
            value = LEFT_OUT
        kept = _text(key, packed, values)
        found[LEFT_OUT if kept is None else kept] = _value(value, packed, values)
    return found


def _leaves(value: Any) -> Iterator[str]:
    """The texts and numbers in a value of JSON."""
    if isinstance(value, _Pairs):
        for _, item in value:
            yield from _leaves(item)
    elif isinstance(value, list):
        for item in value:
            yield from _leaves(item)
    elif value is not None and not isinstance(value, bool):
        yield str(value)


def _value(value: Any, packed: int, values: set[str]) -> Any:
    if isinstance(value, _Pairs):
        return _object(value, packed, values)
    if isinstance(value, list):
        found = []
        before: Any = None
        for item in value:
            # Headers as a flat list: a name, then its value.
            after_name = isinstance(before, str) and _is_name(before) and isinstance(item, str)
            if after_name:
                values.add(item)
            found.append(LEFT_OUT if after_name else _value(item, packed, values))
            before = None if after_name else item
        return found
    if isinstance(value, str):
        kept = _text(value, packed, values)
        return LEFT_OUT if kept is None else kept
    return value


def _plain(value: Any) -> Any:
    """As `json.loads` gives it."""
    if isinstance(value, _Pairs):
        return {key: _plain(item) for key, item in value}
    return [_plain(item) for item in value] if isinstance(value, list) else value


def _twice(value: Any) -> bool:
    """Whether an object in it has a name twice."""
    if isinstance(value, _Pairs):
        return len({key for key, _ in value}) < len(value) or any(_twice(v) for _, v in value)
    return isinstance(value, list) and any(_twice(item) for item in value)


# --- text -------------------------------------------------------------------------------------

# Characters nobody sees, which can part a name.
_INVISIBLE = re.compile("[\u00ad\u200b\u2060\ufeff]")
_KEY_BEGINS = re.compile(r"-----BEGIN [A-Z0-9 ]{0,40}?PRIVATE KEY(?: BLOCK)?-----")
_KEY_ENDS = re.compile(r"-----END [A-Z0-9 ]{0,40}?PRIVATE KEY(?: BLOCK)?-----")
_AWS = re.compile(r"(?<![A-Za-z0-9])A[KS]IA[A-Z0-9]{12}")
_ALONE = re.compile(
    # A JSON Web Token.
    r"(?<![\w-])eyJ[\w-]{5,}+\.[\w-]{5,}+(?:\.[\w-]*+)?"
    # Keys with the prefix of their service.
    r"|(?<![\w-])(?:sk|rk|glpat|xox[abeprs])-(?=[\w-]{0,200}\d)[\w-]{8,}+"
    r"|(?<![\w-])(?:gh[oprsu]|github_pat|hf)_(?=\w{0,200}\d)\w{16,}+"
    r"|(?<![\w-])AIza[\w-]{30,}+"
)
_USER_IN_ADDRESS = re.compile(r"(?<=://)[^\s/?#@\"'<>]{1,400}+(?=@)")
_USER_OPTION = re.compile(r"(?<!\S)((?:-u|--user)[ =])[^\s:]{1,200}+:\S++")
_IN_SQL = re.compile(
    r"(\bidentified[ \t]{1,5}by[ \t]{1,5})(?:'[^'\n]*+'?|\"[^\"\n]*+\"?)", re.IGNORECASE
)
_SCHEME = re.compile(
    r"(?<![\w-])((?:bearer|basic|digest)[ \t]{1,20})(?=[^\s\"']{0,200}[\d=])[^\s\"',;<>]{8,}+",
    re.IGNORECASE,
)
_HEADER = re.compile(
    r"(?<![\w-])((?:proxy-)?authorization|(?:set-)?cookie)"
    r"([ \t]*[:=\uff1a][ \t]*)(?![\"'\\])[^\n]++",
    re.IGNORECASE,
)
_TAG = re.compile(r"<([\w.-]{1,80}+(?::[\w.-]{1,80}+)?)(?:\s[^<>]*+)?>")
_IDENTIFIER = re.compile(r"[\w.-]++")
# What may stand between a name and its value.
_ASSIGNED = re.compile(r"(\\*+[\"']?)[^\S\n]*+(?:=>|[:=\uff1a\uff1d])[^\S\n]*+")
_OTHERWISE_ASSIGNED = re.compile(r"(?:%|&gt;|&quot;|&#)", re.IGNORECASE)
_SAID = re.compile(r"[^\S\n]+(?:ist|lautet|lauten|sind|war|heißt|heisst|is|are|was)\b[ :]*")
_WITH_WORDS = re.compile(r"(?:[ \t][^\W\d_]{1,20}){1,5}[ \t]?[:=](?!//)")
_BLOCK = re.compile(r"(?:[|>][+-]?)?[^\S\n]*(?:\n|$)")
_QUOTED = {
    '"': re.compile(r'"(?:[^"\\]|\\.)*+"', re.DOTALL),
    "'": re.compile(r"'(?:[^'\\]|\\.)*+'", re.DOTALL),
}
_PARAMETER = re.compile(r"[^&\s#\"'<>]*+")
_PART = re.compile(r"[^;\n]*+")
_LINE = re.compile(r"[^\n]*+")
_FIRST = re.compile(r"\S*+")
_START = re.compile(r"\S{0,400}+")
_HARMLESS = re.compile(r"(?:true|false|null|none|nil|undefined|\[\]|\{\}|\"\"|'')(?![\w-])", re.I)
_VALUE_NEAR = re.compile(r"(?<![\w-])(?:value|content|val|wert|inhalt)(?![\w-])", re.IGNORECASE)
_BETWEEN = re.compile(r"[\s;,&<>\"'=\\]+")
_DIGIT = re.compile(r"\d")
_DELIMITERS = ";\t|,"
_BEFORE_VALUE = re.compile(r"[:=]\s{0,20}\\{0,40}[\"']$")


class _Doubt(Exception):
    """A credential is suspected, and nobody can say for certain where it ends."""


def _without_keys(text: str, values: set[str]) -> str:
    kept: list[str] = []
    at = 0
    while (begins := _KEY_BEGINS.search(text, at)) is not None:
        kept += [text[at : begins.start()], LEFT_OUT]
        ends = _KEY_ENDS.search(text, begins.end())
        values.update(text[begins.end() : len(text) if ends is None else ends.start()].split())
        if ends is None:
            return "".join(kept)
        at = ends.end()
    return "".join([*kept, text[at:]])


def _without_elements(text: str, values: set[str]) -> str:
    """XML: the content of an element with the name of a credential."""
    kept: list[str] = []
    at = 0
    for tag in _TAG.finditer(text):
        name = tag[1]
        if tag.start() < at or tag[0].endswith("/>") or not _kind(name.split(":")[-1]):
            continue
        if name.split(":")[-1].casefold() == "usernametoken":
            continue  # holds the name and the password as elements of their own
        ends = text.find(f"</{name}", tag.end())
        if ends < 0:
            raise _Doubt
        kept += [text[at : tag.end()], LEFT_OUT]
        values.add(text[tag.end() : ends])
        at = ends
    return "".join([*kept, text[at:]])


def _table(text: str) -> bool:
    """Rows with a column of credentials, as CSV has them."""
    lines = text.split("\n")
    for head, row in pairwise(lines):
        if len(head) > 2_000 or not _HINT.search(head):
            continue
        for delimiter in _DELIMITERS:
            if 0 < head.count(delimiter) == row.count(delimiter):
                cells = (cell.strip(" \t\"'*") for cell in head.split(delimiter))
                if any(_IDENTIFIER.fullmatch(cell) and _is_name(cell) for cell in cells):
                    return True
    return False


def _ends(text: str, at: int, name: re.Match[str], escapes: str, kind: str) -> int:
    """Where the value that begins at `at` ends; `at` itself where it is none."""
    if _HARMLESS.match(text, at):
        return at
    if (block := _BLOCK.match(text, at)) is not None:
        # Nothing on this line: a value in the next one is not to be told from other text.
        if text[block.end() : block.end() + 200].strip():
            raise _Doubt
        return at
    backslashes = len(escapes) - len(escapes.lstrip("\\"))
    quote = "\\" * backslashes + text[at + backslashes : at + backslashes + 1]
    if quote[-1:] in ("'", '"') and text.startswith(quote, at):
        if backslashes:
            closes = text.find(quote, at + len(quote))
            return len(text) if closes < 0 else closes + len(quote)
        whole = _QUOTED[quote].match(text, at)
        return len(text) if whole is None else whole.end()
    if text[at] in "[{\\%&":
        raise _Doubt
    before = text[name.start() - 1] if name.start() else ""
    if before in ("?", "&"):
        return _end_of(_PARAMETER, text, at)
    if kind == "token":
        word = text[at : _end_of(_START, text, at)]
        if len(word) == 400:
            return _end_of(_FIRST, text, at)
        return at + len(word) if _looks_secret(word) and not word.strip(".,;").isdigit() else at
    if text[at - 1] != " ":
        part = _end_of(_PART, text, at)
        if part == len(text) or text[part] == ";":
            return part
    return _end_of(_LINE, text, at)


def _end_of(pattern: re.Pattern[str], text: str, at: int) -> int:
    found = pattern.match(text, at)
    return at if found is None else found.end()


def _named(text: str, values: set[str]) -> str:
    """A name of a credential and its value, in whatever notation."""
    kept: list[str] = []
    at = 0
    for name in _IDENTIFIER.finditer(text):
        if name.start() < at or text.startswith(LEFT_OUT, name.start() - 1):
            continue
        said = name[0][-_NAME_MAX:]
        before = text[max(name.start() - 1, 0) : name.start()]
        address = before in ("?", "&") and said.casefold() in _IN_ADDRESS
        kind = "secret" if address else _kind(said)
        if not kind:
            continue
        end = name.end()
        assigned = _ASSIGNED.match(text, end)
        if assigned is not None:
            value = assigned.end()
            ends = _ends(text, value, name, assigned[1], kind) if value < len(text) else value
            if ends > value:
                quoted = text[value] in "\"'\\"
                kept += [text[at:value], f'"{LEFT_OUT}"' if quoted else LEFT_OUT]
                values.add(text[value:ends])
                at = ends
            continue
        if _OTHERWISE_ASSIGNED.match(text, end):
            raise _Doubt
        if before in ('"', "'"):
            # The name may itself be a value: of a pair of name and value.
            close = _BEFORE_VALUE.search(text[max(name.start() - 64, 0) : name.start()])
            if close and _VALUE_NEAR.search(text[max(name.start() - 120, 0) : end + 120]):
                raise _Doubt
        if said.startswith("-") and text[end : end + 1] == " ":
            ends = _end_of(_FIRST, text, end + 1)
            kept += [text[at : end + 1], LEFT_OUT]
            values.add(text[end + 1 : ends])
            at = ends
            continue
        if kind == "token":
            continue
        verb = _SAID.match(text, end)
        if verb is not None:
            words = text[verb.end() : verb.end() + 200].split("\n")[0].split()[:4]
            if any(_looks_secret(word) for word in words):
                raise _Doubt
            continue
        words_between = _WITH_WORDS.match(text, end)
        if words_between is not None:
            value = words_between.end()
            first_words = text[value : value + 200].split("\n")[0].split()[:4]
            if any(_looks_secret(word) for word in first_words):
                kept += [text[at:value], f" {LEFT_OUT}"]
                at = _end_of(_LINE, text, value)
                values.add(text[value:at])
                continue
        # Beside it, without anything that says so: in brackets, in the next cell or line.
        beside = text[end : end + 120]
        if _DIGIT.search(beside) and any(map(_is_mixed, _BETWEEN.split(beside)[:4])):
            raise _Doubt
    return "".join([*kept, text[at:]])


def _patterns(text: str, values: set[str]) -> str:
    def left_out(found: re.Match[str]) -> str:
        """The groups of a pattern are what stays, before the credential."""
        stays = "".join(group for group in found.groups() if group)
        values.add(found[0][len(stays) :])
        return f"{stays}{LEFT_OUT}"

    text = _INVISIBLE.sub("", text)
    if _AWS.search(text):
        raise _Doubt  # the secret part beside it has no form of its own
    text = _without_keys(text, values)
    for pattern in (_ALONE, _USER_IN_ADDRESS, _USER_OPTION, _IN_SQL, _HEADER, _SCHEME):
        text = pattern.sub(left_out, text)
    if not _HINT.search(text):
        return text
    if _table(text):
        raise _Doubt
    return _named(_without_elements(text, values), values)


def _text(text: str, packed: int, values: set[str]) -> str | None:
    if len(text) < _LEAST:
        return text
    start = text.lstrip()[:1]
    if start and start in '{["':
        try:
            value = json.loads(text, object_pairs_hook=_Pairs)
        except (ValueError, RecursionError):
            pass
        else:
            if packed >= _PACKED:
                return None
            try:
                found = _value(value, packed + 1, values)
                changed = found != _plain(value) or _twice(value)
            except RecursionError:
                return None
            if not changed:
                return text
            packed_again = json.dumps(found, ensure_ascii=False)
            return packed_again.encode("utf-8", "replace").decode("utf-8")
    try:
        return _patterns(text, values)
    except _Doubt:
        return None


def _forms(value: str) -> Iterator[str]:
    """How a value that was left out can stand elsewhere: whole, and where it had more than one word
    each word of it that looks like a credential; as it is, in JSON and in an address."""
    value = value.strip().strip("\\\"'")
    words = [word for word in _BETWEEN.split(value) if _looks_secret(word)]
    for form in {value, *words, *(w.split(":", 1)[-1] for w in [value] if ":" in w)}:
        if len(form) < SHORTEST or form in LEFT_OUT or form.casefold() in _PLACEHOLDERS:
            continue
        in_json = json.dumps(form, ensure_ascii=False)[1:-1]
        yield from {form, in_json, quote(form, safe="", errors="replace")}


@dataclass(slots=True)
class Credentials:
    """Those found in the texts of one answer. They are kept in memory as long as its trace is and
    nowhere else: in no log, no span and not in work-db."""

    _forms: set[str] = field(default_factory=set, repr=False)
    _too_many: bool = False
    # The forms, the longest first, and what became of a text, with the number of forms known then:
    # the history goes along with every call.
    _sorted: list[str] = field(default_factory=list, repr=False)
    _read: dict[str, str | None] = field(default_factory=dict, repr=False)
    _cleaned: dict[str, tuple[int, str]] = field(default_factory=dict, repr=False)

    def _keep(self, values: set[str]) -> None:
        for value in values:
            if len(self._forms) > 3 * MOST_VALUES:
                self._too_many = True
                break
            self._forms.update(_forms(value))
        if len(self._sorted) != len(self._forms):
            self._sorted = sorted(self._forms, key=len, reverse=True)

    def _find(self, text: str) -> str | None:
        if text not in self._read:
            values: set[str] = set()
            self._read[text] = _text(text, 0, values)
            self._keep(values)
        return self._read[text]

    def clean(self, text: str) -> str | None:
        """`text` with `LEFT_OUT` in place of each credential, also of those found before; None
        where one is suspected that cannot be told from the rest."""
        found = self._find(text)
        if found is None or self._too_many:
            return None
        known, cleaned = self._cleaned.get(text, (-1, ""))
        if known != len(self._sorted):
            cleaned = found
            for form in self._sorted:
                cleaned = cleaned.replace(form, LEFT_OUT)
            self._cleaned[text] = len(self._sorted), cleaned
        return cleaned

    def look(self, text: str) -> bool:
        """Finds the credentials of a text of any length. False where one is suspected that cannot
        be told from the rest: what saw this text may then repeat it unnoticed."""
        certain, at = True, 0
        while at < len(text):
            end = min(at + _PIECE, len(text))
            if end < len(text):
                # Between two words, if there are any.
                space = max(text.rfind(c, end - 1_000, end) for c in " \n")
                end = space + 1 if space >= 0 else end
            certain = self._find(text[at:end]) is not None and certain
            at = end
        return certain and not self._too_many
