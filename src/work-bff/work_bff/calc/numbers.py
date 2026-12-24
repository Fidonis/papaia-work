"""Decimal numbers of the calculation tools: reading, limits, rounding and writing.

**Precision.** Arithmetic is decimal with 60 significant digits, so 0.1 + 0.2 is 0.3. An exact
result is written in full; one that had to be rounded on the way (1/3, a root, a logarithm) is
rounded half up to 28 significant digits and marked `exact: false`.

**Reading.** ASCII digits only, one decimal separator, `.` unless the caller names `,`. A notation
that could mean two numbers is refused, never guessed:

- with `.`: `1,234` and `1.234,56` (thousands, decimals or two arguments?) and `1.234.567`;
- with `,`: a dot is read as thousands separator only where nothing else is possible, in
  `1.234,56` and `1.234.567`; `1.234` alone is refused.
"""

from __future__ import annotations

import re
from decimal import (
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    Underflow,
)
from typing import Literal

PRECISION = 60
SHOWN_DIGITS = 28
# Largest and smallest power of ten of a value.
MAGNITUDE = 1000

Separator = Literal[".", ","]

_EXPONENT = r"(?:[eE][+-]?[0-9]{1,4}(?![0-9]))?"
_POINT = re.compile(rf"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+){_EXPONENT}")
_COMMA = re.compile(rf"(?:[0-9]{{1,3}}(?:\.[0-9]{{3}})+(?![0-9])|[0-9]+)(?:,[0-9]+)?{_EXPONENT}")
_THOUSANDS_AFTER = re.compile(r",[0-9]{3}(?![0-9])")
_ONE_GROUP = re.compile(r"[0-9]{1,3}\.[0-9]{3}")
# A number with a leading zero has no thousands: `0.125,2` and `0,100` are two numbers.
_GROUPED = re.compile(r"[1-9][0-9]{0,2}\.[0-9]{3}")
_SHORT = re.compile(r"[1-9][0-9]{0,2}")
_COMMA_DIGIT = re.compile(r",[0-9]")
_MARK_DIGIT = re.compile(r"[.,][0-9]")


class CalcError(Exception):
    """Refused or impossible input. `code` is stable, the text says how to put it right."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def context() -> Context:
    """The arithmetic of one calculation; its flags say whether something was rounded."""
    return Context(
        prec=PRECISION,
        rounding=ROUND_HALF_EVEN,
        Emin=-MAGNITUDE,
        Emax=MAGNITUDE,
        traps=[DivisionByZero, InvalidOperation, Overflow, Underflow],
    )


def _ambiguous(text: str) -> CalcError:
    return CalcError(
        "ambiguous_number",
        f"{text[:40]!r} can be read as two different numbers. Write numbers without thousands "
        "separators and with a decimal point, or set decimal_separator to ',' for decimal "
        "commas; separate function arguments with ';'.",
    )


def scan(text: str, start: int, separator: Separator) -> tuple[Decimal, int]:
    """The number that begins at `start` and the position after it."""
    match = (_POINT if separator == "." else _COMMA).match(text, start)
    if match is None:
        raise CalcError("invalid_number", f"No number can be read at {text[start : start + 20]!r}.")
    raw, end = match.group(), match.end()
    around = text[start : end + 8]
    if separator == ".":
        grouped = _SHORT.fullmatch(raw) and _THOUSANDS_AFTER.match(text, end)
        # `1.234,56`: a dot group followed by a comma and digits.
        german = _GROUPED.fullmatch(raw) and _COMMA_DIGIT.match(text, end)
        if grouped or german or text[end : end + 1] == ".":
            raise _ambiguous(around)
        plain = raw
    else:
        if _ONE_GROUP.fullmatch(raw) or _MARK_DIGIT.match(text, end):
            raise _ambiguous(around)
        plain = raw.replace(".", "").replace(",", ".")
    if len(re.split("[eE]", plain)[0].replace(".", "")) > PRECISION:
        raise CalcError("number_too_long", f"A number may have at most {PRECISION} digits.")
    return checked(Decimal(plain)), end


def checked(value: Decimal) -> Decimal:
    """`value` if its size is within the limits."""
    if not value.is_finite():
        raise CalcError("invalid_number", "The value is not a finite number.")
    if value and abs(value.adjusted()) > MAGNITUDE:
        raise CalcError("out_of_range", f"Values are limited to about 10**±{MAGNITUDE}.")
    return value


def number(value: object, separator: Separator, name: str) -> Decimal:
    """A number given as JSON number or as text."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise CalcError("invalid_number", f"{name} must be a number.")
    if isinstance(value, int):
        if abs(value) >= 10**PRECISION:
            raise CalcError("number_too_long", f"{name} may have at most {PRECISION} digits.")
        return Decimal(value)
    if isinstance(value, float):
        # The shortest text of the float is what the caller wrote.
        return checked(Decimal(repr(value)))
    text = value.strip(" ")
    if len(text) > 2 * PRECISION:
        raise CalcError("number_too_long", f"{name} may have at most {PRECISION} digits.")
    sign = text[:1] if text[:1] in ("+", "-") else ""
    found, end = scan(text, len(sign), separator)
    if end != len(text):
        if text[end] == "," and separator == ".":
            raise _ambiguous(text)
        raise CalcError("invalid_number", f"{name}: {text[:40]!r} is not a number.")
    return found.copy_negate() if sign == "-" else found


def rounded(value: Decimal) -> Decimal:
    """`value` rounded half up to the digits an inexact result is shown with."""
    shown = Context(prec=SHOWN_DIGITS, rounding=ROUND_HALF_UP, Emin=-9999, Emax=9999)
    return shown.plus(value)


def written(value: Decimal, *, exact: bool = True) -> str:
    """`value` as text with a decimal point, without trailing zeros; as `1.5E+80` where the plain
    form would be mostly zeros."""
    shown = value if exact else rounded(value)
    if not shown:
        return "0"
    shown = shown.normalize(Context(prec=2 * PRECISION, Emin=-9999, Emax=9999))
    if -SHOWN_DIGITS <= shown.adjusted() <= PRECISION:
        return format(shown, "f")
    return format(shown, "E")
