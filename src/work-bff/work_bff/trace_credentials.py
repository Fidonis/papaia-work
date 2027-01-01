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
import logging
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from urllib.parse import quote, unquote

logger = logging.getLogger(__name__)

LEFT_OUT = "(credential left out)"
# How often JSON may be packed into a text of JSON; beyond that nobody reads it.
_PACKED = 6
# A shorter value is not looked for elsewhere: it would be part of harmless words.
SHORTEST = 6
# So many values at most; with more nobody can say that none comes back.
MOST_VALUES = 200
# A long text is looked through in pieces of this length, each of which begins so many characters
# within the one before.
_PIECE = 32_768
_OVERLAP = 400
# Bytes the texts of all answers under way may take here, and those of one: a long answer does not
# take debug from the others. One process serves everybody.
MOST_BYTES = 64 * 1024 * 1024
MOST_BYTES_OF_ONE = MOST_BYTES // 4

# Parts of a name that say it wherever they stand in it, without separators.
_STRONG = re.compile(
    r"passwor[dt]|passwört|passwoert|kennwort|kennwört|kennwoert|passphrase|passwd|pwd"
    r"|credential|zugangsdaten|anmeldedaten|zugangsschlüssel|zugriffsschlüssel|apikey|apischlüssel"
    r"|secret(?!ar)|geheimnis|privatekey|accesskey|signingkey|encryptionkey|authorization"
    r"|sessionid|sessionkey|setcookie|securitytoken|passcode|zugangscode|accountkey|sharedkey"
    r"|wiederherstellungs|recovery(?:key|code)|backupcode"
)
# Whole words of a name.
_WORDS = frozenset(
    "pass pw psk pin puk tan auth csrf xsrf sig signature cookie cookies jwt otp sid bearer "
    "schlüssel".split()
)
# Names people say with the value right behind them, and those of short codes of digits.
_SPOKEN = re.compile(
    r"(?:passwor[dt]|kennwort|passphrase|passwd|pwd|pw|psk|passcode|geheimnis|code)$"
)
_CODES = frozenset("pin puk tan otp".split())
# "fa" is what is left of "2fa" without its digit.
_CODE_NAMES = re.compile(
    r"(?:einmal|bestätigungs|sicherheits|verifizierungs|anmelde|login|zugangs|zugriffs|verification"
    r"|security|onetime|confirmation|auth|access|backup|recovery|wiederherstellungs"
    r"|pass|mfa|(?<![a-z])fa)codes?$"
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
# What the names of the columns of a table stand under.
_HEADS = frozenset("columns column_names columnnames cols headers header fields spalten".split())
_LISTS_OF_NAMES = (_HEADS - {"headers", "header"}) | frozenset(
    "required optional keys names properties attributes felder attribute".split()
)
_VALUES = frozenset("value content val wert inhalt".split())
# What holds the value beside such a name; one with a default is the name of a column all the same.
_GIVEN = _VALUES | {"default"}

# A part of every name above: a text without one is not searched for names.
_HINT = re.compile(
    "otp|pass|paß|kennw|pwd|pw|psk|puk|tan|wiederherst|recover|backup|credential|zugang"
    "|zugriff|anmelde|key|code|schlüssel|secret|geheimnis|auth|session|cookie|token|pin|csrf"
    "|xsrf|sig|jwt|otp|sid|bearer",
    re.IGNORECASE,
)
# No name and value fit into a shorter text.
_LEAST = 5

_WORD = re.compile(r"[A-ZÄÖÜ]+(?![a-zäöüß])|[A-ZÄÖÜ]?[a-zäöüß]+")
_NAME_MAX = 80


def _letters(name: str) -> str:
    return "".join(c for c in name.casefold() if c.isalpha())


@lru_cache(maxsize=4096)
def _kind(name: str) -> str:
    """`secret` for the name of a credential, `token` for one that can also be a number of tokens,
    else empty."""
    letters = _letters(name)
    if _STRONG.search(letters) or _CODE_NAMES.search(letters) or letters.endswith("pw"):
        return "secret"
    words = {word.casefold() for word in _WORD.findall(name)}
    if words & _WORDS:
        return "secret"
    return "token" if words & _TOKENS and not words & _ABOUT_TOKENS else ""


def _is_name(text: str) -> bool:
    return len(text) <= _NAME_MAX and not any(c.isspace() for c in text) and bool(_kind(text))


_NUMBERS = re.compile(r"[\d.:/,()%+-]+")
# An address of a mailbox, the name of a file, a version.
_NO_SECRET = re.compile(r"[^@]+@[\w-]+(?:\.[\w-]+)+|[\w-]+(?:\.[a-z]{2,4})+|v\d+(?:\.\d+)*")


def _looks_secret(word: str) -> bool:
    """A word nobody would write in a sentence: with a digit or a special character, and neither a
    date nor a short number."""
    word = word.strip("\"'`.,;:!?()[]{}*|„“”")
    if "://" in word or _NO_SECRET.fullmatch(word):
        return False
    if _NUMBERS.fullmatch(word):
        return len(word) >= 6 and word.isdigit()
    return len(word) >= 4 and any(c.isdigit() or c in "!$%#*^~=+@&" for c in word)


# --- JSON -------------------------------------------------------------------------------------


class _Found(set[str]):
    """The values found in a text, and whether one in it could not be told from the rest."""

    doubt = False

    def named(self, value: str, name: str = "") -> None:
        """A value behind its name. Where a sentence goes on behind it, nobody knows where it ends:
        its first word that is none of `_FOLLOWS` counts by itself as well, whatever it looks
        like. In a header with several values (`_MANY`) each one counts."""
        many = _MANY.search(_letters(name[-_NAME_MAX:]))
        if many is None:
            self.add(value)
        else:
            value = self._each(value, many[0])
        for word in _BLANKS.split(value, _MOST_WORDS):
            bare = word.strip(_AROUND)
            if len(bare) > 1 and bare.casefold() not in _FOLLOWS | _SCHEMES:
                self.update((bare, bare.rstrip("="), _WORD_ENDS.split(bare, 1)[0]))
                return

    def _each(self, value: str, name: str) -> str:
        """Takes the values of a header that have names of their own. What is left has none."""
        left = []
        for part in (_IN_COOKIE if name.startswith("cookie") else _IN_SIGN_IN).split(value):
            pair = _ONE_OF_MANY.match(part)
            if pair is not None and pair[1].casefold() in _ATTRIBUTES:
                continue
            self.update(word for word in _BETWEEN.split(part) if _looks_secret(word))
            if pair is None:
                left.append(part)
            else:
                self.update((pair[2], pair[2].rstrip("="), unquote(pair[2])))
        return " ".join(left)


class _Pairs(list[tuple[str, Any]]):
    """An object of JSON with every pair, also of a name given twice."""


def _holds(name: str, value: Any) -> bool:
    """Whether `value` under `name` is a credential."""
    if value is None or isinstance(value, bool) or value in ("", [], {}):
        return False
    kind = _kind(name[-_NAME_MAX:])
    number = isinstance(value, int | float) or (
        # A number of tokens, not one of digits.
        isinstance(value, str)
        and value.isdigit()
        and len(value) < SHORTEST
        and _letters(name).endswith("tokens")
    )
    return kind == "secret" or (kind == "token" and not number)


def _listed(value: Any) -> list[str] | None:
    """The names in a list of texts or of objects with a name; None for anything else."""
    if not isinstance(value, list) or not value:
        return None
    names = []
    for item in value:
        if isinstance(item, _Pairs):
            if any(key.casefold() in _VALUES for key, _ in item):
                return None  # a list of names with their values
            item = next((v for k, v in item if k.casefold() in _NAMES), None)
        if not isinstance(item, str):
            return None
        names.append(item)
    return names


def _columns(value: Any) -> list[str] | None:
    """The same where one of them is that of a credential: the columns of a table."""
    names = _listed(value)
    return names if names is not None and any(map(_is_name, names)) else None


def _columns_of(pairs: _Pairs, above: list[str] | None) -> list[str] | None:
    """The columns of the rows in an object. Its own count first, also where they are harmless;
    then those an object in it names, then those of the object around it."""
    own = [value for _, value in pairs]
    if (names := next(filter(None, map(_columns, own)), None)) is not None:
        return names
    for key, value in pairs:
        if key.casefold() in _HEADS and (names := _listed(value)) is not None:
            return names
    inner = [value for item in own if isinstance(item, _Pairs) for _, value in item]
    return next(filter(None, map(_columns, inner)), above)


def _rows(names: list[str], rows: list[Any], packed: int, values: _Found) -> list[Any]:
    """The rows of a table without its columns of credentials."""
    found: list[Any] = []
    for row in rows:
        if not isinstance(row, list):
            found.append(_value(row, packed, values))
            continue
        cells: list[Any] = []
        for index, cell in enumerate(row):
            if index < len(names) and _is_name(names[index]) and _holds(names[index], cell):
                for leaf in _leaves(cell):
                    values.named(leaf, names[index])
                cells.append(LEFT_OUT)
            else:
                cells.append(_value(cell, packed, values))
        found.append(cells)
    return found


def _is_rows(value: Any) -> bool:
    return isinstance(value, list) and any(isinstance(row, list) for row in value)


def _object(
    pairs: _Pairs, packed: int, values: _Found, above: list[str] | None = None
) -> dict[str, Any]:
    """`above`: the columns an object around this one names."""
    title = next(
        (v for k, v in pairs if k.casefold() in _NAMES and isinstance(v, str) and _is_name(v)), ""
    )
    named = bool(title)
    columns = _columns_of(pairs, above)
    rows = any(_is_rows(value) for _, value in pairs)
    found: dict[str, Any] = {}
    for key, value in pairs:
        if columns and (_columns(value) or _is_rows(value)):
            if not _columns(value):
                found[key] = _rows(columns, value, packed, values)
                continue
            # The names of columns stay, but a list with a name in it can also hold its value.
            only_names = rows or key.casefold() in _LISTS_OF_NAMES
            found[key] = _in_turn(value, packed, values, only_names)
            continue
        if _holds(key, value) or (named and key.casefold() in _GIVEN and value is not None):
            for leaf in _leaves(value):
                values.named(leaf, title if named and key.casefold() in _GIVEN else key)
            value = LEFT_OUT
        kept = _text(key, packed, values)
        values.doubt = values.doubt or kept is None
        name = LEFT_OUT if kept is None else kept
        if isinstance(value, _Pairs):
            found[name] = _object(value, packed, values, columns)
        else:
            found[name] = _value(value, packed, values)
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


def _in_turn(items: list[Any], packed: int, values: _Found, only_names: bool) -> list[Any]:
    """A list in which a value can follow its name, as in headers and the arguments of a program.
    `only_names`: it names columns or fields, so that only what is clearly a value counts."""
    found = []
    before: Any = None
    for item in items:
        after_name = isinstance(before, str) and _is_name(before) and isinstance(item, str)
        if after_name and only_names:
            words = _BETWEEN.split(item)
            header = _MANY.search(_letters(before)) is not None and " " in item.strip()
            after_name = before[0] == "-" or "=" in item or header or any(map(_looks_secret, words))
        if after_name:
            values.named(item, before)
        found.append(LEFT_OUT if after_name else _value(item, packed, values))
        before = None if after_name else item
    return found


def _value(value: Any, packed: int, values: _Found) -> Any:
    if isinstance(value, _Pairs):
        return _object(value, packed, values)
    if isinstance(value, list):
        if _is_rows(value) and isinstance(value[0], list) and (names := _columns(value[0])):
            # Two in each row can also be a name and its value.
            head = _in_turn(value[0], packed, values, only_names=len(value[0]) != 2)
            return [head, *_rows(names, value[1:], packed, values)]
        return _in_turn(value, packed, values, only_names=False)
    if isinstance(value, str):
        kept = _text(value, packed, values)
        values.doubt = values.doubt or kept is None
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
# Programs whose option -p takes a password, and addresses that are one themselves.
_OPTION_P = re.compile(
    r"(\b(?:sshpass|login\b[^\n]{0,200}?)[ \t]{1,5}-p[ \t=]{0,5})\S++"
    r"|(\b(?:mysql|mariadb)[\w-]{0,20}\b[^\n]{0,200}?[ \t]-p)\S++"
    r"|((?<!\S)-p)(?=\S{0,100}\d)(?=\S{0,100}[A-Za-z])[^\s:]{4,}+(?![:\w])"
)
_WEBHOOK = re.compile(
    r"((?:hooks\.slack\.com/(?:services|workflows)/|discord(?:app)?\.com/api/webhooks/"
    r"|office\.com/webhook(?:b2)?/|api\.telegram\.org/(?:file/)?bot))[^\s\"'<>]++"
)
# A code of digits that is named in two words.
_CODE_IN_TEXT = re.compile(
    r"(\b(?:verification|security|confirmation|one-time|login|access|authentication|backup|recovery"
    r"|[2m]fa|sms)[ -]codes?\b[^\d\n]{0,30})\d[\d -]{2,9}\d(?!\d)",
    re.IGNORECASE,
)
_IN_SQL = re.compile(
    r"(\bidentified[ \t]{1,5}by[ \t]{1,5})(?:'[^'\n]*+'?|\"[^\"\n]*+\"?)", re.IGNORECASE
)
_SCHEME = re.compile(
    r"(?<![\w-])(basic[ \t]{1,20})(?=[^\s\"']{0,200}[\d=])[^\s\"',;<>]{8,}+",
    re.IGNORECASE,
)
_BEARER = re.compile(r"(?<![\w-])(bearer[ \t]{1,20})([^\s\"',;<>]{4,}+)", re.IGNORECASE)
_DIGEST = re.compile(r"(?<![\w-])(digest[ \t]{1,20})(?=[\w-]{1,20}=)[^\n]++", re.IGNORECASE)
# A pair of name and value in YAML.
_PAIR = re.compile(
    r"(\b(?:name|key|header)[ \t]*:[ \t]*[\"']?([\w.-]{1,80}+)[\"']?[ \t]*\n"
    r"[ \t-]*(?:value|content|wert)[ \t]*:[ \t]*)([^\n]++)"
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
# Words that follow a name in a sentence where no value does.
_FOLLOWS = frozenset(
    "a ab abgelaufen ablaufen aendern again alle als am an and anfordern anlegen anzeigen are as "
    "at auf aufgerufen aus authentication be beantragen before bei beim bitte box but by can "
    "cannot change changed check correct darf das deaktivieren dem den der des die dient does "
    "durch ein eine einer eines eingeben eingegeben einrichten entry erforderlich ergänzen "
    "erhalten erneuern erneut erstellen erzeugen es expired expires falsch false fehlt festlegen "
    "field file for form from funktioniert für gab ganz geheim gehört gelten gesetzt gespeichert "
    "gesperrt geändert gibt gilt habe haben has hash hashing hat hatte have hint hinterlegen "
    "hinterlegt ich if ihr im immer in incorrect input ins into invalid is ist it ja kann kein "
    "keine kommt konnte korrekt laut lautet leer leider length liegt login lässt manager may mehr "
    "mein missing mit mitteilen muss must nach needs nein neu nicht nie no noch none not notieren "
    "notwendig null nur nötig ob oder of ohne on only optional or pflicht pflichtfeld policies "
    "policy prompt protected protection prüfen recovery required requirements reset resets "
    "richtig rules schicken security sein seit selbst senden setting settings setzen should sich "
    "sicher sie siehe sind so soll sollte speichern steht stimmt str strength string teilen "
    "testen that the then this to too true um unbekannt und ungültig unter until using vergeben "
    "vergessen verloren verwenden via vom von vor war was wechseln weitergeben wenn werden when "
    "where which wichtig wie wieder will wird with without wo works wrong wurde yes you your zu "
    "zum zur zurückgesetzt zurücksetzen ändern über".split()
)
_BESIDE_BEARER = frozenset(
    "token tokens bond bonds auth authentication authorization scheme type share shares".split()
)
_OPENS = {"(": ")", "[": "]", "`": "`", '"': '"', "'": "'", "„": "“", "“": "”", "*": "*", "|": "|"}
_VERB = re.compile(r"\b(?:ist|lautet|lauten|sind|war|heißt|heisst|is|are|was)\b")
_SAID = re.compile(
    r"(?:[ \t]{1,3}[^\W\d_]{1,20}){0,5}[^\S\n]{1,20}"
    r"(?:ist|lautet|lauten|sind|war|heißt|heisst|is|are|was)\b[ :]*"
)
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
_BLANKS = re.compile(r"\s+")
_WORD_ENDS = re.compile(r"[;,<>&\"']")
# So many words are looked at for the first one that can be a value.
_MOST_WORDS = 12
_AROUND = "\\\"'`.,;:!?()[]{}*|„“”"
_SCHEMES = frozenset("basic bearer digest negotiate token apikey api-key".split())
# Headers that can hold several values, each with a name of its own, and what parts them.
_MANY = re.compile(r"(?:authorization|cookies?)$")
_IN_COOKIE = re.compile(r";")
_IN_SIGN_IN = re.compile(r"[\s,]+")
# A pair in one; the "=" at the end of a value in base64 makes none.
_ONE_OF_MANY = re.compile(r"[\s\"'\\]*([\w.-]{1,80}+)=[\"'\\]*([^\s\"'\\;,=][^\s\"'\\;,]*+)")
# Those that are no credential.
_ATTRIBUTES = frozenset(
    "path domain expires max-age samesite priority version lang language locale theme username"
    " realm uri algorithm qop nc signedheaders".split()
)
_BETWEEN = re.compile(r"[\s;,&<>\"'=\\]+")
_SPACE = re.compile(r"[ \t]*+")
_IN_LIST = re.compile(r"\\*[\"']\s{0,20}[,\]]")
_IN_TAG = re.compile(r"</?[\w.-]*:?$")
_SIGN = re.compile(r"[ \t*`]{0,10}[:=]")
_RULE = re.compile(r":?-+:?")
_ODD = re.compile(r"[\d!$%#*^~=+@&]")
_DELIMITERS = ";\t|,"
_BEFORE_VALUE = re.compile(r"[:=]\s{0,20}\\{0,40}[\"']$")


_ONE_BY_ONE = (
    *(_ALONE, _USER_IN_ADDRESS, _WEBHOOK, _USER_OPTION, _OPTION_P),
    *(_IN_SQL, _HEADER, _DIGEST, _SCHEME, _CODE_IN_TEXT),
)


class _Doubt(Exception):
    """A credential is suspected, and nobody can say for certain where it ends."""


def _without_keys(text: str, values: _Found) -> str:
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


def _without_elements(text: str, values: _Found) -> str:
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
        values.named(text[tag.end() : ends], name)
        at = ends
    return "".join([*kept, text[at:]])


def _without_columns(text: str, values: _Found) -> str:
    """Rows with a column of credentials, as CSV and Markdown have them: the whole column goes."""
    lines = text.split("\n")
    at = 0
    while at < len(lines) - 1:
        head = lines[at]
        at += 1
        if len(head) > 2_000 or not _HINT.search(head):
            continue
        delimiter = next((d for d in _DELIMITERS if 0 < head.count(d) == lines[at].count(d)), "")
        cells = [cell.strip(" \t\"'*`") for cell in head.split(delimiter or "\n")]
        hidden = {n for n, c in enumerate(cells) if _IDENTIFIER.fullmatch(c) and _is_name(c)}
        if not delimiter or not hidden:
            continue
        if all(not cell or _is_name(cell) for cell in cells):
            continue  # one field and its value, not the names of columns
        while at < len(lines) and delimiter in lines[at]:
            row = lines[at].split(delimiter)
            if len(row) != len(cells):
                raise _Doubt  # a delimiter within a cell: nobody knows which cell is which
            for index in hidden:
                if (cell := row[index].strip()) and not _RULE.fullmatch(cell):
                    values.named(cell, cells[index])
                    row[index] = row[index].replace(cell, LEFT_OUT)
            lines[at] = delimiter.join(row)
            at += 1
    return "\n".join(lines)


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
    if before in ("?", "&", "#"):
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


def _spoken(
    text: str, name: re.Match[str], said: str, signs: bool, verbs: bool
) -> tuple[int, int] | None:
    """Where the value stands that follows a name without a sign between them, as people write it:
    beside it, behind a verb or a few words, or alone in the next line. A word that is none of
    `_FOLLOWS` counts as one: better a word too many than a password. `signs`, `verbs`: whether the
    text has any at all."""
    words = {word.casefold() for word in _WORD.findall(said)}
    code = bool(words & _CODES) or _CODE_NAMES.search(_letters(said)) is not None
    if not code and not _SPOKEN.search(_letters(said)):
        return None
    if name[0].endswith("."):
        return None  # the end of a sentence
    if _IN_TAG.search(text[max(name.start() - 60, 0) : name.start()]):
        return None
    end = name.end()
    between = _WITH_WORDS.match(text, end) if signs else None
    if between is not None and not code:
        at = _end_of(_SPACE, text, between.end())
        return (at, _end_of(_LINE, text, at)) if text[at : at + 1] not in ("", "\n") else None
    verb = _SAID.match(text, end) if verbs else None
    at = verb.end() if verb is not None else _end_of(_SPACE, text, end)
    if verb is None and text[at : at + 1] == "\n":
        line = text[max(name.start() - 40, 0) : name.start()].rsplit("\n", 1)[-1]
        if line.strip(" \t-*#>|"):
            return None  # the end of a sentence
        at = _end_of(_SPACE, text, at + 1)
    elif at == end and text[at : at + 1] not in _OPENS:
        return None  # a comma, a full stop, the end
    while text[at : at + 1] in ("/", "-", "–", " ") and text[at : at + 1]:  # noqa: RUF001
        at += 1
    opened = text[at : at + 1]
    line_ends = _end_of(_LINE, text, at)
    if opened in _OPENS:
        at = _end_of(_SPACE, text, at + len(opened))
        while text[at : at + 1] == opened:
            at += 1
        closes = text.find(_OPENS[opened], at, line_ends)
        # With a sign behind it, it was a remark on the value that follows.
        if closes >= 0 and not _SIGN.match(text, closes + 1):
            line_ends = closes
    first = text[at : min(at + 200, line_ends)].split(" ", 1)[0]
    bare = first.strip("\"'`.,;:!?()[]{}*|„“”")
    if code:
        digits = bare.replace("-", "")
        return (at, at + len(first)) if digits.isdigit() and 4 <= len(digits) <= 10 else None
    if len(bare) < 2 or bare.casefold() in _FOLLOWS:
        return None
    return at, line_ends


def _named(text: str, values: _Found) -> str:
    """A name of a credential and its value, in whatever notation."""
    signs, verbs = ":" in text or "=" in text, _VERB.search(text) is not None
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
                values.named(text[value:ends], said)
                at = ends
            continue
        if _OTHERWISE_ASSIGNED.match(text, end):
            raise _Doubt
        if before in ('"', "'") and _IN_LIST.match(text, end):
            around = text[max(name.start() - 64, 0) : name.start() - 1].rstrip()
            if around[-1:] in ("[", ",") and "[" in text[end:]:
                raise _Doubt  # the names of columns in JSON that is cut off: the rows follow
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
        where = _spoken(text, name, said, signs, verbs) if before not in ('"', "'") else None
        if where is not None:
            kept += [text[at : where[0]], LEFT_OUT]
            values.named(text[where[0] : where[1]])
            at = where[1]
            continue
        # Beside it, without anything that says so: in brackets, in the next cell or line.
        beside = text[end : end + 120]
        if _ODD.search(beside) and any(map(_looks_secret, _BETWEEN.split(beside)[:4])):
            raise _Doubt
    return "".join([*kept, text[at:]])


def _patterns(text: str, values: _Found) -> str:
    def left_out(found: re.Match[str]) -> str:
        """The groups of a pattern are what stays, before the credential."""
        stays = "".join(group for group in found.groups() if group)
        if found.re is _HEADER:
            values.named(found[0][len(stays) :], found[1])
        else:
            values.add(found[0][len(stays) :])
        return f"{stays}{LEFT_OUT}"

    def of_bearer(found: re.Match[str]) -> str:
        said = found[2].strip("\"'`.,;:!?()[]{}*").casefold()
        return found[0] if said in _FOLLOWS or said in _BESIDE_BEARER else left_out_after(found, 1)

    def of_pair(found: re.Match[str]) -> str:
        if not _is_name(found[2]):
            return found[0]
        values.named(found[3], found[2])
        return left_out_after(found, 1)

    def left_out_after(found: re.Match[str], group: int) -> str:
        values.add(found[0][len(found[group]) :])
        return f"{found[group]}{LEFT_OUT}"

    text = _INVISIBLE.sub("", text)
    if _AWS.search(text):
        raise _Doubt  # the secret part beside it has no form of its own
    text = _without_keys(text, values)
    for pattern in _ONE_BY_ONE:
        text = pattern.sub(left_out, text)
    text = _BEARER.sub(of_bearer, text)
    if not _HINT.search(text):
        return text
    text = _PAIR.sub(of_pair, text)
    return _named(_without_elements(_without_columns(text, values), values), values)


def _text(text: str, packed: int, values: _Found) -> str | None:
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
        return _around_json(text, packed, values)
    except (_Doubt, RecursionError):
        return None


_JSON_BEGINS = re.compile(r"[\[{](?=\s{0,40}[\[{\"])")
# What one more attempt to read JSON counts for, in characters.
_ATTEMPT = 500
_PLACE = re.compile("\\{\x01(\\d+)\\}")


def _around_json(text: str, packed: int, values: _Found) -> str:
    """A text with JSON in it, such as the result of a tool between its marks: the JSON is read as
    such, the rest by patterns."""
    text = text.replace("\x01", "")
    kept: list[str] = []
    found: list[str] = []
    at, budget = 0, max(4 * len(text), 200 * _ATTEMPT)
    decoder = json.JSONDecoder(object_pairs_hook=_Pairs)
    for begins in _JSON_BEGINS.finditer(text):
        start = begins.start()
        if start < at:
            continue
        if budget <= 0:
            raise _Doubt  # so many beginnings of JSON that are none: what follows is not read
        try:
            value, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError as exc:
            budget -= exc.pos - start + _ATTEMPT
            continue
        except (ValueError, RecursionError):
            budget = 0
            continue
        if packed >= _PACKED or (_columns(value) and "[" in text[end:]):
            raise _Doubt  # the second: names of columns whose table is cut off; the rows follow
        cleaned = _value(value, packed + 1, values)
        changed = cleaned != _plain(value) or _twice(value)
        again = json.dumps(cleaned, ensure_ascii=False) if changed else text[start:end]
        kept += [text[at:start], f"{{\x01{len(found)}}}"]
        found.append(again.encode("utf-8", "replace").decode("utf-8"))
        at = end
    rest = _patterns("".join([*kept, text[at:]]), values)
    return _PLACE.sub(lambda place: found[int(place[1])], rest)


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
class Room:
    """What all answers under way hold together (`MOST_BYTES`)."""

    held: int = 0


@dataclass(slots=True)
class Credentials:
    """Those found in the texts of one answer. They are kept in memory until it ends or waits and
    nowhere else: in no log, no span and not in work-db.

    The texts are held as well, as they were and as they became. Where they take more than an
    answer may, or all together, nothing is held any more and every text of this answer is in
    doubt: its trace shows the notice in their place."""

    room: Room = field(default_factory=Room, repr=False)
    _bytes: int = 0
    _over: bool = False

    _forms: set[str] = field(default_factory=set, repr=False)
    _too_many: bool = False
    # The forms, the longest first, and what became of a text, with the number of forms known then:
    # the history goes along with every call.
    _sorted: list[str] = field(default_factory=list, repr=False)
    _read: dict[str, tuple[str | None, bool]] = field(default_factory=dict, repr=False)
    _cleaned: dict[str, tuple[int, str]] = field(default_factory=dict, repr=False)

    def _keep(self, values: _Found) -> None:
        for value in values:
            if len(self._forms) > 3 * MOST_VALUES:
                self._too_many = True
                break
            self._forms.update(_forms(value))
        if len(self._sorted) != len(self._forms):
            self._sorted = sorted(self._forms, key=len, reverse=True)

    def _take(self, text: str) -> bool:
        """Whether there is room for one more text."""
        size = sys.getsizeof(text)
        alone = self._bytes + size > MOST_BYTES_OF_ONE
        if alone or self.room.held + size > MOST_BYTES:
            self.close()
            self._over = True
            why = "it is too long" if alone else "too many run at once"
            logger.warning("debug: an answer is recorded without its texts: %s", why)
            return False
        self._bytes += size
        self.room.held += size
        return True

    def fail(self, exc: Exception) -> None:
        """Looking through a text failed: nobody can say any more what was found. As without room,
        every text of this answer is in doubt then. Logs the kind of the error alone, and once."""
        if not self._over:
            self._over = True
            logger.warning("debug: an answer is recorded without its texts: %s", type(exc).__name__)

    @property
    def lost(self) -> bool:
        """Whether credentials may have been found that are not known here any more."""
        return self._over or self._too_many

    def close(self) -> None:
        """The answer has ended or waits: nothing of it is held any more."""
        self.room.held -= self._bytes
        self._bytes = 0
        for held in (self._forms, self._sorted, self._read, self._cleaned):
            held.clear()

    def __del__(self) -> None:
        # Also for a request that was given up before its answer began.
        self.close()

    def _find(self, text: str) -> tuple[str | None, bool]:
        """What is left of a text, and whether all of it is certain."""
        if self._over:
            return None, False
        if text not in self._read:
            if not self._take(text):
                return None, False
            values = _Found()
            found = _text(text, 0, values)
            if found is not None and found is not text and not self._take(found):
                return None, False
            self._read[text] = found, found is not None and not values.doubt
            self._keep(values)
        return self._read[text]

    def clean(self, text: str) -> str | None:
        """`text` with `LEFT_OUT` in place of each credential, also of those found before; None
        where one is suspected that cannot be told from the rest."""
        found, _ = self._find(text)
        if found is None or self._too_many:
            return None
        known, cleaned = self._cleaned.get(text, (-1, ""))
        if known != len(self._sorted):
            cleaned = found
            for form in self._sorted:
                cleaned = cleaned.replace(form, LEFT_OUT)
            if cleaned is not found and not self._take(cleaned):
                return None
            self._cleaned[text] = len(self._sorted), cleaned
        return cleaned

    def pieces(self, text: str) -> Iterator[bool]:
        """Finds the credentials of a text of any length, piece by piece, so that other work can go
        on in between. False for a piece where one is suspected that cannot be told from the rest:
        what saw this text may then repeat it unnoticed. Each piece begins within the one before,
        so that none stands on an edge."""
        at = 0
        while at < len(text):
            end = min(at + _PIECE, len(text))
            yield self._find(text[at:end])[1] and not self._too_many
            at = end - _OVERLAP if end < len(text) else end

    def reads(self, text: str) -> bool:
        """The same for a text in one piece."""
        return self._find(text)[1] and not self._too_many

    def relies(self, text: str) -> bool:
        """Whether a credential stands in `text` that was found only by what another text says. By
        itself it says nothing of it: once the other one no longer goes along, nobody finds it.
        Where what was found is `lost`, every text may hold one."""
        at = 0
        while at < len(text):
            end = min(at + _PIECE, len(text)) if len(text) > 2 * _PIECE else len(text)
            piece = text[at:end]
            found, _ = self._find(piece)
            if found is not None and any(form in found for form in self._sorted):
                alone = Credentials()
                if any(form in (alone.clean(piece) or "") for form in self._sorted):
                    return True
            at = end - _OVERLAP if end < len(text) else end
        return self.lost

    def look(self, text: str) -> bool:
        """The same at once."""
        return all([*self.pieces(text)])
