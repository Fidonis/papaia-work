"""The expression calculator: a tokenizer and a recursive descent parser with a closed grammar.

    sum     = term { ("+" | "-") term }
    term    = unary { ("*" | "/" | "//" | "%") unary }
    unary   = { "+" | "-" } power
    power   = percent [ "**" unary ]
    percent = atom [ "%" ]
    atom    = number | constant | function "(" sum { ";" sum } ")" | "(" sum ")"

With a decimal point, `,` separates arguments as well. Names come from two closed tables; nothing
of the text is ever evaluated as code. `-2**2` is `-(2**2)`. `//` rounds down and `%` takes the
sign of the divisor, so `a == (a//b)*b + a%b`.

**Percent.** `%` between two values is the remainder; after a value and before the end, a bracket,
a separator or `*`, `/`, `**` it is "percent" (19% is 0.19). Refused as ambiguous: `%` before `+`
or `-`, and a bare percentage added or subtracted (`100 + 19%`: 100.19 or 119?). `100 * 119%`,
`100 + 100 * 19%` and `100 + (19%)` are clear.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import (
    ROUND_CEILING,
    ROUND_FLOOR,
    ROUND_HALF_UP,
    Context,
    Decimal,
    DecimalException,
    DivisionByZero,
    Inexact,
    InvalidOperation,
)
from typing import Any, NamedTuple

from work_bff.calc.numbers import PRECISION, CalcError, Separator, context, scan, written

MAX_LENGTH = 1000
MAX_NESTING = 40
MAX_EXPONENT = 1000
MAX_ARGUMENTS = 200
MAX_PLACES = 30
_ANGLE_MAX = 10**6
# Decimal places of sine, cosine and tangent.
_ANGLE_PLACES = Decimal(1).scaleb(-28)

PI = Decimal(
    "3.1415926535897932384626433832795028841971693993751"
    "058209749445923078164062862089986280348253421170679"
)
_WIDE = Context(prec=90, Emin=-9999, Emax=9999)
# Rounding a person asked for loses no precision of the calculation: it sets no flag there.
_QUIET = Context(prec=2 * PRECISION, Emin=-9999, Emax=9999)

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]*")
_OPERATORS = ("**", "//", "+", "-", "*", "/", "%", "(", ")", ";", ",")
CONSTANTS = ("pi", "e")
_HINTS = {
    "log": "Use ln (base e) or log10 (base 10).",
    "average": "Use avg.",
    "mean": "Use avg.",
}


class Token(NamedTuple):
    kind: str  # number | name | end | one of _OPERATORS
    value: Any
    position: int


def _tokens(text: str, separator: Separator) -> list[Token]:
    tokens: list[Token] = []
    at = 0
    while at < len(text):
        char = text[at]
        if char in " \t\r\n":
            at += 1
        elif char in "0123456789" or (char == "." and separator == "."):
            value, end = scan(text, at, separator)
            tokens.append(Token("number", value, at))
            at = end
        elif match := _NAME.match(text, at):
            tokens.append(Token("name", match.group().lower(), at))
            at = match.end()
        elif operator := next((o for o in _OPERATORS if text.startswith(o, at)), None):
            tokens.append(Token(operator, operator, at))
            at += len(operator)
        else:
            hint = " Use ** for powers." if char == "^" else ""
            raise CalcError(
                "invalid_character", f"{char!r} at position {at + 1} is not allowed.{hint}"
            )
    return [*tokens, Token("end", "", len(text))]


def _series(first: Decimal, x: Decimal, start: int) -> Decimal:
    """Taylor series of sine (`start` 1) and cosine (`start` 0) for a small angle."""
    total = term = first
    square = _WIDE.multiply(x, x)
    n = start
    while abs(term) > Decimal(1).scaleb(-80):
        n += 2
        term = _WIDE.divide(_WIDE.multiply(term.copy_negate(), square), Decimal(n * (n - 1)))
        total = _WIDE.add(total, term)
    return total


def _angle(x: Decimal) -> Decimal:
    if abs(x) > _ANGLE_MAX:
        raise CalcError("out_of_range", f"Angles are limited to ±{_ANGLE_MAX} radians.")
    return _WIDE.remainder_near(x, _WIDE.multiply(PI, Decimal(2)))


def _sin(x: Decimal) -> Decimal:
    angle = _angle(x)
    return _series(angle, angle, 1).quantize(_ANGLE_PLACES, context=_WIDE)


def _cos(x: Decimal) -> Decimal:
    return _series(Decimal(1), _angle(x), 0).quantize(_ANGLE_PLACES, context=_WIDE)


def _tan(x: Decimal) -> Decimal:
    angle = _angle(x)
    cosine = _series(Decimal(1), angle, 0)
    if abs(cosine) < _ANGLE_PLACES:
        raise CalcError("undefined", "The tangent is not defined at this angle.")
    sine = _series(angle, angle, 1)
    return _WIDE.divide(sine, cosine).quantize(_ANGLE_PLACES, context=_WIDE)


class _Parser:
    def __init__(self, text: str, separator: Separator) -> None:
        self.tokens = _tokens(text, separator)
        self.separators = (";", ",") if separator == "." else (";",)
        self.at = 0
        self.depth = 0
        self.context = context()
        # The expression as it was read, with decimal points and `;` between arguments.
        self.read: list[str] = []
        one = Decimal(1)
        self.functions: dict[str, tuple[int, int, Callable[..., Decimal]]] = {
            "sqrt": (1, 1, self._sqrt),
            "abs": (1, 1, lambda x: x.copy_abs()),
            "round": (1, 2, self._round),
            "floor": (1, 1, lambda x: x.to_integral_value(ROUND_FLOOR, _QUIET)),
            "ceil": (1, 1, lambda x: x.to_integral_value(ROUND_CEILING, _QUIET)),
            "min": (1, MAX_ARGUMENTS, lambda *x: min(x)),
            "max": (1, MAX_ARGUMENTS, lambda *x: max(x)),
            "sum": (1, MAX_ARGUMENTS, self._sum),
            "avg": (
                1,
                MAX_ARGUMENTS,
                lambda *x: self.context.divide(self._sum(*x), Decimal(len(x))),
            ),
            "ln": (1, 1, lambda x: self._positive(x).ln(self.context)),
            "log10": (1, 1, lambda x: self._positive(x).log10(self.context)),
            "exp": (1, 1, lambda x: x.exp(self.context)),
            "sin": (1, 1, lambda x: self._approximate(_sin(x))),
            "cos": (1, 1, lambda x: self._approximate(_cos(x))),
            "tan": (1, 1, lambda x: self._approximate(_tan(x))),
        }
        self.constants = {
            "pi": lambda: self.context.plus(PI),
            "e": lambda: one.exp(self.context),
        }

    # --- values -----------------------------------------------------------------------------

    def _approximate(self, value: Decimal) -> Decimal:
        self.context.flags[Inexact] = True
        return value

    def _positive(self, x: Decimal) -> Decimal:
        if x <= 0:
            raise CalcError("undefined", "A logarithm needs a value above 0.")
        return x

    def _sqrt(self, x: Decimal) -> Decimal:
        if x < 0:
            raise CalcError("undefined", "The square root of a negative number is not real.")
        return x.sqrt(self.context)

    def _sum(self, *values: Decimal) -> Decimal:
        total = Decimal(0)
        for value in values:
            total = self.context.add(total, value)
        return total

    def _round(self, x: Decimal, places: Decimal = Decimal(0)) -> Decimal:
        if abs(places) > MAX_PLACES or places != int(places):
            raise CalcError(
                "invalid_argument", f"round takes whole places from -{MAX_PLACES} to {MAX_PLACES}."
            )
        if x.adjusted() + int(places) >= 2 * PRECISION:
            return x
        return x.quantize(Decimal(1).scaleb(-int(places)), ROUND_HALF_UP, _QUIET)

    def _floored(self, a: Decimal, b: Decimal) -> tuple[Decimal, Decimal]:
        """Quotient rounded down and the remainder that belongs to it."""
        if not b:
            raise CalcError("division_by_zero", "Division by zero.")
        if a and a.adjusted() - b.adjusted() >= PRECISION - 1:
            raise CalcError("out_of_range", "The whole quotient has too many digits.")
        quotient = self.context.divide_int(a, b)
        rest = self.context.remainder(a, b)
        if rest and (rest < 0) != (b < 0):
            quotient = self.context.subtract(quotient, Decimal(1))
            rest = self.context.add(rest, b)
        return quotient, rest

    def _power(self, base: Decimal, exponent: Decimal) -> Decimal:
        if abs(exponent) > MAX_EXPONENT:
            raise CalcError("out_of_range", f"Exponents are limited to ±{MAX_EXPONENT}.")
        if not base and exponent <= 0:
            raise CalcError("undefined", "0 to the power of 0 or less is not defined.")
        if exponent != exponent.to_integral_value():
            if base < 0:
                raise CalcError("undefined", "A root of a negative number is not real.")
            return self.context.power(base, exponent)
        # By squaring, so that an exact power stays exact.
        result, factor, left = Decimal(1), base, abs(int(exponent))
        while left:
            if left & 1:
                result = self.context.multiply(result, factor)
            left >>= 1
            if left:
                factor = self.context.multiply(factor, factor)
        return self.context.divide(Decimal(1), result) if exponent < 0 else result

    # --- grammar ----------------------------------------------------------------------------

    @property
    def token(self) -> Token:
        return self.tokens[self.at]

    def _take(self, written_as: str) -> Token:
        token = self.token
        self.at += 1
        self.read.append(written_as)
        return token

    def _unexpected(self) -> CalcError:
        token = self.token
        if token.kind == ",":
            return CalcError(
                "ambiguous_number",
                "A comma stands only between the arguments of a function, and only where the "
                "decimal separator is a point. Separate arguments with ';'; for decimal commas "
                "set decimal_separator to ','.",
            )
        what = "the end" if token.kind == "end" else repr(str(token.value))
        return CalcError("syntax_error", f"Unexpected {what} at position {token.position + 1}.")

    @contextmanager
    def _nested(self) -> Iterator[None]:
        self.depth += 1
        if self.depth > MAX_NESTING:
            raise CalcError("too_deep", f"At most {MAX_NESTING} levels can be nested.")
        yield
        self.depth -= 1

    def parse(self) -> Decimal:
        value = self._additive()
        if self.token.kind != "end":
            raise self._unexpected()
        return value

    def _additive(self) -> Decimal:
        value, _ = self._term()
        while self.token.kind in ("+", "-"):
            operator = self._take(f" {self.token.kind} ").kind
            right, percentage = self._term()
            if percentage:
                raise CalcError(
                    "ambiguous_percent",
                    "A percentage that is added or subtracted can mean two things. Write "
                    "100 * 119% or 100 + 100 * 19% for a share of the value, 100 + (19%) for 0.19.",
                )
            add = self.context.add if operator == "+" else self.context.subtract
            value = add(value, right)
        return value

    def _term(self) -> tuple[Decimal, bool]:
        """A product and whether it is nothing but a percentage."""
        value, percentage = self._unary()
        while self.token.kind in ("*", "/", "//", "%"):
            operator = self._take(f" {self.token.kind} ").kind
            right, _ = self._unary()
            percentage = False
            if operator == "*":
                value = self.context.multiply(value, right)
            elif operator == "/":
                if not right:
                    raise CalcError("division_by_zero", "Division by zero.")
                value = self.context.divide(value, right)
            else:
                value = self._floored(value, right)[0 if operator == "//" else 1]
        return value, percentage

    def _unary(self) -> tuple[Decimal, bool]:
        if self.token.kind not in ("+", "-"):
            return self._raised()
        with self._nested():
            sign = self._take(self.token.kind).kind
            value, percentage = self._unary()
            return (value.copy_negate() if sign == "-" else value), percentage

    def _raised(self) -> tuple[Decimal, bool]:
        value, percentage = self._percent()
        if self.token.kind != "**":
            return value, percentage
        with self._nested():
            self._take("**")
            exponent, _ = self._unary()
            return self._power(value, exponent), False

    def _percent(self) -> tuple[Decimal, bool]:
        value = self._atom()
        if self.token.kind != "%":
            return value, False
        following = self.tokens[self.at + 1].kind
        if following in ("+", "-"):
            raise CalcError(
                "ambiguous_percent",
                "'%' before '+' or '-' can be percent or the remainder. Write (19%) + 5 or "
                "19 % (-5).",
            )
        if following in ("number", "name", "("):
            return value, False  # the remainder, read by `_term`
        self._take("%")
        return self.context.divide(value, Decimal(100)), True

    def _atom(self) -> Decimal:
        token = self.token
        if token.kind == "number":
            self._take(written(token.value))
            return self.context.plus(token.value)
        if token.kind == "(":
            with self._nested():
                self._take("(")
                value = self._additive()
                self._close()
                return value
        if token.kind != "name":
            raise self._unexpected()
        name = str(token.value)
        if name in self.constants:
            self._take(name)
            return self.constants[name]()
        if name not in self.functions:
            known = ", ".join([*self.functions, *CONSTANTS])
            hint = _HINTS.get(name, f"Known are: {known}.")
            raise CalcError(
                "unknown_name", f"There is no function or constant {name[:40]!r}. {hint}"
            )
        return self._call(name)

    def _call(self, name: str) -> Decimal:
        low, high, function = self.functions[name]
        self._take(name)
        if self.token.kind != "(":
            raise CalcError("syntax_error", f"{name} needs its arguments in brackets.")
        with self._nested():
            self._take("(")
            values = [self._additive()]
            while self.token.kind in self.separators:
                self._take("; ")
                values.append(self._additive())
            self._close()
        if not low <= len(values) <= high:
            wanted = str(low) if low == high else f"{low} to {high}"
            raise CalcError("invalid_argument", f"{name} takes {wanted} arguments.")
        return function(*values)

    def _close(self) -> None:
        if self.token.kind != ")":
            raise self._unexpected()
        self._take(")")


def calculate(expression: str, separator: Separator = ".") -> dict[str, Any]:
    if not expression.strip():
        raise CalcError("syntax_error", "The expression is empty.")
    if len(expression) > MAX_LENGTH:
        raise CalcError("too_long", f"An expression may have at most {MAX_LENGTH} characters.")
    parser = _Parser(expression, separator)
    try:
        value = parser.parse()
    except DivisionByZero:
        raise CalcError("division_by_zero", "Division by zero.") from None
    except InvalidOperation:
        raise CalcError("undefined", "The calculation has no defined result.") from None
    except DecimalException:
        raise CalcError(
            "out_of_range", "An intermediate result is too large or too small."
        ) from None
    exact = not parser.context.flags[Inexact]
    return {
        "result": written(value, exact=exact),
        "input": "".join(parser.read),
        "exact": exact,
    }
