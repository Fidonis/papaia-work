"""The calculation tools as pure functions: correct results, limits, hostile input and German
notation."""

from __future__ import annotations

import json
import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest

from work_bff.calc import dates, units
from work_bff.calc.expression import PI
from work_bff.calc.tools import TOOLS, run


def ok(tool: str, **arguments: Any) -> dict[str, Any]:
    answer, refused = run(tool, arguments)
    assert not refused, answer
    json.dumps(answer)
    return answer


def refused(tool: str, **arguments: Any) -> str:
    answer, failed = run(tool, arguments)
    assert failed, answer
    assert set(answer) == {"error"} and answer["error"]["message"]
    return str(answer["error"]["code"])


def value(expression: str, separator: str = ".") -> str:
    return str(ok("calculate", expression=expression, decimal_separator=separator)["result"])


# --- calculate ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expression", "result"),
    [
        ("0.1 + 0.2", "0.3"),
        ("1.10 * 3", "3.3"),
        ("2 + 3 * 4", "14"),
        ("(2 + 3) * 4", "20"),
        ("10 - 4 - 3", "3"),
        ("100 / 10 / 2", "5"),
        ("-2 ** 2", "-4"),
        ("(-2) ** 2", "4"),
        ("2 ** 3 ** 2", "512"),
        ("2 ** -2", "0.25"),
        ("--3 + +2", "5"),
        ("7 // 2", "3"),
        ("-7 // 2", "-4"),
        ("7 // -2", "-4"),
        ("7 % 3", "1"),
        ("-7 % 3", "2"),
        ("7 % (-3)", "-2"),
        ("7.5 % 2", "1.5"),
        ("1 / 3", "0.3333333333333333333333333333"),
        ("2 / 3", "0.6666666666666666666666666667"),
        ("1 / 3 * 3", "1"),
        ("1.5e3 + 1E-2", "1500.01"),
        (".5 + 1", "1.5"),
        ("2 ** 100", "1267650600228229401496703205376"),
        ("1e80", "1E+80"),
        ("0 * -1", "0"),
        # Percent, where it can mean one thing only.
        ("19%", "0.19"),
        ("200 * 19%", "38"),
        ("200 * 119%", "238"),
        ("100 + 100 * 19%", "119"),
        ("100 + (19%)", "100.19"),
        ("(19%) + 5", "5.19"),
        ("19 % 5", "4"),
        ("19 % (-5)", "-1"),
        ("max(5%; 1%)", "0.05"),
        # Functions.
        ("sqrt(2)", "1.414213562373095048801688724"),
        ("sqrt(16)", "4"),
        ("abs(-3.5)", "3.5"),
        ("round(2.5)", "3"),
        ("round(-2.5)", "-3"),
        ("round(1.005; 2)", "1.01"),
        ("round(2.345, 2)", "2.35"),
        ("round(1250; -2)", "1300"),
        ("floor(-1.5) + ceil(1.2)", "0"),
        ("min(3; 1; 2) + max(3, 1, 2)", "4"),
        ("max(1,2)", "2"),
        ("max(0,100)", "100"),
        ("round(0.125,2)", "0.13"),
        ("sum(0.1; 0.2; 0.3)", "0.6"),
        ("avg(1; 2; 4)", "2.333333333333333333333333333"),
        ("ln(e)", "1"),
        ("log10(1000)", "3"),
        ("exp(1)", "2.718281828459045235360287471"),
        ("pi", "3.141592653589793238462643383"),
        ("sin(pi)", "0"),
        ("sin(pi / 6)", "0.5"),
        ("cos(0)", "1"),
        ("tan(pi / 4)", "1"),
        ("sin(1)", "0.8414709848078965066525023216"),
        ("SQRT(9) * PI", "9.42477796076937971538793015"),
    ],
)
def test_expressions(expression: str, result: str) -> None:
    assert value(expression) == result


def test_the_input_is_returned_as_it_was_read() -> None:
    answer = ok("calculate", expression=" ( 1.250,50-80 )*19%", decimal_separator=",")
    assert answer == {"result": "222.395", "input": "(1250.5 - 80) * 19%", "exact": True}
    answer = ok("calculate", expression="max(1,2)/3")
    assert (answer["input"], answer["exact"]) == ("max(1; 2) / 3", False)
    assert ok("calculate", expression="round(10/4; 1)")["exact"] is True


def test_a_long_exact_number_is_not_rounded() -> None:
    digits = "123456789012345678901234567890.123456789012345678901234567"
    for expression in (digits, f"--{digits}", f"abs(-{digits})", f"max({digits}; 1)"):
        assert ok("calculate", expression=expression)["result"] == digits


def test_pi_by_another_formula() -> None:
    """Machin: pi/4 = 4 arctan(1/5) - arctan(1/239), in integers."""
    unity = 10**120

    def arctan(inverse: int) -> int:
        total = term = unity // inverse
        n, sign = 3, -1
        while term:
            term //= inverse * inverse
            total += sign * (term // n)
            n, sign = n + 2, -sign
        return total

    machin = 4 * (4 * arctan(5) - arctan(239))
    assert str(machin)[:100] == str(PI).replace(".", "")[:100]


@pytest.mark.parametrize(
    ("expression", "separator", "result"),
    [
        ("1,5 + 2,25", ",", "3.75"),
        ("1.234,56 * 2", ",", "2469.12"),
        ("1.234.567 + 1", ",", "1234568"),
        ("max(1,5; 2,5)", ",", "2.5"),
        ("1234,5", ",", "1234.5"),
    ],
)
def test_german_numbers_with_the_decimal_comma_named(
    expression: str, separator: str, result: str
) -> None:
    assert value(expression, separator) == result


@pytest.mark.parametrize(
    ("expression", "separator"),
    [
        ("1,234", "."),
        ("1.234,56", "."),
        ("1,234.56", "."),
        ("1.234.567", "."),
        ("1,5", "."),
        ("(1,5)", "."),
        ("sum(1,234)", "."),
        ("sum(1.234,5)", "."),
        ("1.234", ","),
        ("0.125", ","),
        ("1.5", ","),
        ("1.2345", ","),
        ("1,234,567", ","),
        ("12.34,5", ","),
        ("max(1, 2)", ","),
    ],
)
def test_ambiguous_numbers_are_refused(expression: str, separator: str) -> None:
    assert refused("calculate", expression=expression, decimal_separator=separator) == (
        "ambiguous_number"
    )


@pytest.mark.parametrize("expression", ["100 + 19%", "100 - 19%", "19% + 5", "19 % -5", "1 + -5%"])
def test_ambiguous_percentages_are_refused(expression: str) -> None:
    assert refused("calculate", expression=expression) == "ambiguous_percent"


@pytest.mark.parametrize(
    ("expression", "code"),
    [
        ("", "syntax_error"),
        ("   ", "syntax_error"),
        ("1 +", "syntax_error"),
        ("(1", "syntax_error"),
        ("1)", "syntax_error"),
        ("2 3", "syntax_error"),
        ("2pi", "syntax_error"),
        ("2(3)", "syntax_error"),
        ("5%%", "syntax_error"),
        ("sqrt 4", "syntax_error"),
        ("max()", "syntax_error"),
        ("sqrt(1; 2)", "invalid_argument"),
        ("round(1; 0.5)", "invalid_argument"),
        ("round(1; 1e900)", "invalid_argument"),
        ("1 / 0", "division_by_zero"),
        ("1 // 0", "division_by_zero"),
        ("1 % 0", "division_by_zero"),
        ("0 ** -1", "undefined"),
        ("0 ** 0", "undefined"),
        ("(-8) ** (1/3)", "undefined"),
        ("sqrt(-1)", "undefined"),
        ("ln(0)", "undefined"),
        ("log10(-1)", "undefined"),
        ("tan(pi / 2)", "undefined"),
        ("log(10)", "unknown_name"),
        ("2 ^ 3", "invalid_character"),
        # Limits.
        ("1+" * 500 + "1", "too_long"),
        ("(" * 41 + "1" + ")" * 41, "too_deep"),
        ("-" * 999 + "1", "too_deep"),
        ("2**" * 60 + "1", "too_deep"),
        ("sqrt(" * 60 + "1" + ")" * 60, "too_deep"),
        ("9" * 61, "number_too_long"),
        ("9 ** 9 ** 9", "out_of_range"),
        ("10 ** 1001", "out_of_range"),
        ("(10 ** 900) * (10 ** 900)", "out_of_range"),
        ("(10 ** -900) * (10 ** -900)", "out_of_range"),
        ("1e9999", "out_of_range"),
        ("exp(10 ** 6)", "out_of_range"),
        ("exp(-(10 ** 6))", "out_of_range"),
        ("sin(1e7)", "out_of_range"),
        ("1e100 // 3", "out_of_range"),
        # Nothing but the closed grammar.
        ("__import__('os').system('id')", "invalid_character"),
        ("import os", "unknown_name"),
        ("eval(1)", "unknown_name"),
        ("(1).__class__", "invalid_number"),
        ("lambda: 1", "invalid_character"),
        ("[1]", "invalid_character"),
        ("1 if 2 else 3", "syntax_error"),
        ("abs", "syntax_error"),
        ("\u0661 + \u0662", "invalid_character"),
        ("\uff11+\uff11", "invalid_character"),
        ("1\u00a0000", "invalid_character"),
        ("1\u202e+2", "invalid_character"),
        ("2\x00", "invalid_character"),
        ("1_000", "invalid_character"),
        ("0x10", "syntax_error"),
        ("nan", "unknown_name"),
        ("infinity", "unknown_name"),
    ],
)
def test_refused_expressions(expression: str, code: str) -> None:
    assert refused("calculate", expression=expression) == code


def test_the_costliest_expressions_stay_fast() -> None:
    started = time.perf_counter()
    for part in ("1.0000001**999.5+", "exp(700)+", "ln(7)+", "tan(9e5)+", "9.99999**999+"):
        expression = (part * 200)[: 990 // len(part) * len(part)] + "1"
        ok("calculate", expression=expression)
    ok("date_calculate", operation="add", date="2026-01-01", amount=20_000, unit="working_days")
    rows = [{"g": i % 200, "v": f"{i}.{i}"} for i in range(5000)]
    ok("aggregate_table", rows=rows, column="v", group_by=["g"])
    assert time.perf_counter() - started < 5


# --- date_calculate -------------------------------------------------------------------------


def between(start: str, end: str, **more: Any) -> dict[str, Any]:
    answer = ok("date_calculate", operation="difference", start=start, end=end, **more)
    return dict(answer["result"])


def test_the_difference_of_two_dates() -> None:
    result = between("2026-01-31", "2026-12-24")
    assert result == {
        "days": 327,
        "weeks": {"weeks": 46, "days": 5},
        "calendar": {"years": 0, "months": 10, "days": 24},
        "full_months": 10,
        "working_days": 234,
        "end_before_start": False,
    }
    back = between("2026-12-24", "2026-01-31")
    assert back == {**result, "end_before_start": True}
    assert between("2024-02-29", "2025-02-28")["calendar"] == {"years": 1, "months": 0, "days": 0}
    assert between("2026-03-01", "2026-03-31", include_start=True)["working_days"] == 22
    assert between("2026-05-05", "2026-05-05")["days"] == 0


@pytest.mark.parametrize(
    ("day", "operation", "amount", "unit", "result"),
    [
        ("2026-12-24", "add", 10, "days", "2027-01-03"),
        ("2026-12-24", "subtract", 2, "weeks", "2026-12-10"),
        ("2026-01-31", "add", 1, "months", "2026-02-28"),
        ("2024-01-31", "add", 1, "months", "2024-02-29"),
        ("2026-03-31", "subtract", 1, "months", "2026-02-28"),
        ("2026-01-15", "subtract", 13, "months", "2024-12-15"),
        ("2024-02-29", "add", 1, "years", "2025-02-28"),
        ("2024-02-29", "add", 4, "years", "2028-02-29"),
        ("2026-12-24", "add", 1, "working_days", "2026-12-25"),
        ("2026-12-24", "add", 0, "working_days", "2026-12-24"),
        ("2026-12-26", "add", 1, "working_days", "2026-12-28"),
        ("2026-12-28", "subtract", 1, "working_days", "2026-12-25"),
    ],
)
def test_adding_and_subtracting(
    day: str, operation: str, amount: int, unit: str, result: str
) -> None:
    answer = ok("date_calculate", operation=operation, date=day, amount=amount, unit=unit)
    assert answer["result"]["date"] == result


def test_holidays_are_only_those_given_and_the_answer_says_so() -> None:
    arguments = {"operation": "add", "date": "2026-12-24", "amount": 1, "unit": "working_days"}
    without = ok("date_calculate", **arguments)
    assert "no holidays were given" in " ".join(without["rules"])
    given = ok("date_calculate", **arguments, holidays=["2026-12-25", "2026-12-26"])
    assert given["result"] == {
        "date": "2026-12-28",
        "weekday": {"de": "Montag", "en": "Monday"},
        "iso_week": "2026-W53",
    }
    assert "without the 2 holidays given" in " ".join(given["rules"])
    assert given["input"]["holidays"] == ["2026-12-25", "2026-12-26"]
    # A holiday on a Saturday takes no working day away, one listed twice only one.
    days = ["2026-12-25", "2026-12-26", "2026-12-25"]
    assert between("2026-12-21", "2026-12-31", holidays=days)["working_days"] == 7


def test_working_days_agree_with_counting_each_day() -> None:
    holidays = {date(2026, 1, 1), date(2026, 1, 3), date(2026, 5, 1), date(2027, 1, 1)}
    start = date(2025, 12, 28)
    for offset in range(0, 420, 13):
        first = start + timedelta(days=offset % 9)
        end = first + timedelta(days=offset)
        counted = sum(
            (d := first + timedelta(days=n)).weekday() < 5 and d not in holidays
            for n in range(1, offset + 1)
        )
        assert dates.working_days_between(first, end, holidays, start_too=False) == counted
        reached = dates.add_working_days(first, counted, holidays)
        assert dates.working_days_between(first, reached, holidays, start_too=False) == counted


@pytest.mark.parametrize(
    ("day", "weekday", "week"),
    [
        ("2026-12-24", "Thursday", "2026-W52"),
        ("2027-01-01", "Friday", "2026-W53"),
        ("2024-12-30", "Monday", "2025-W01"),
        ("0001-01-01", "Monday", "0001-W01"),
        ("9999-12-31", "Friday", "9999-W52"),
    ],
)
def test_weekday_and_iso_week(day: str, weekday: str, week: str) -> None:
    result = ok("date_calculate", operation="describe", date=day)["result"]
    assert (result["weekday"]["en"], result["iso_week"]) == (weekday, week)


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ({"operation": "describe", "date": "24.12.2026"}, "invalid_date"),
        ({"operation": "describe", "date": "2026-02-30"}, "invalid_date"),
        ({"operation": "describe", "date": "2026-1-2"}, "invalid_date"),
        ({"operation": "describe", "date": "2026-12-24T10:00"}, "invalid_date"),
        ({"operation": "describe", "date": "\u0662026-12-24"}, "invalid_date"),
        ({"operation": "describe", "date": "0000-01-01"}, "invalid_date"),
        ({"operation": "describe", "date": 20261224}, "invalid_date"),
        ({"operation": "describe"}, "invalid_argument"),
        ({"operation": "describe", "date": "2026-12-24", "amount": 3}, "invalid_argument"),
        ({"operation": "difference", "start": "2026-01-01"}, "invalid_argument"),
        ({"operation": "today"}, "invalid_argument"),
        ({"operation": ["add"]}, "invalid_argument"),
        ({}, "invalid_argument"),
    ],
)
def test_refused_dates(arguments: dict[str, Any], code: str) -> None:
    assert refused("date_calculate", **arguments) == code


@pytest.mark.parametrize(
    ("amount", "unit", "code"),
    [
        (100_001, "days", "out_of_range"),
        (20_001, "working_days", "out_of_range"),
        (-1, "days", "out_of_range"),
        (100_000, "years", "out_of_range"),
        (100_000, "weeks", "ok"),
        (1.5, "days", "invalid_argument"),
        (True, "days", "invalid_argument"),
        ("3", "days", "invalid_argument"),
        (3, "hours", "invalid_argument"),
        (3, ["days"], "invalid_argument"),
    ],
)
def test_limits_of_an_amount(amount: Any, unit: Any, code: str) -> None:
    arguments = {"operation": "add", "date": "2026-12-24", "amount": amount, "unit": unit}
    if code == "ok":
        assert ok("date_calculate", **arguments)["result"]["date"] == "3943-07-08"
    else:
        assert refused("date_calculate", **arguments) == code


def test_too_many_or_wrong_holidays() -> None:
    base = {"operation": "describe", "date": "2026-12-24"}
    assert refused("date_calculate", **base, holidays=["2026-12-25"] * 1001) == "invalid_argument"
    assert refused("date_calculate", **base, holidays="Bayern") == "invalid_argument"
    assert refused("date_calculate", **base, holidays=["Weihnachten"]) == "invalid_date"


# --- convert_unit ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "source", "target", "result", "exact"),
    [
        (1, "mi", "km", "1.609344", True),
        ("72", "km/h", "m/s", "20", True),
        (100, "km/h", "mph", "62.13711922373339696174341844", False),
        (1, "Zoll", "cm", "2.54", True),
        (6, "Fuß", "Meter", "1.8288", True),
        (1, "sm", "km", "1.852", True),
        (1, "lb", "kg", "0.45359237", True),
        (1, "metrisches Pfund", "g", "500", True),
        (1, "Tonne", "kg", "1000", True),
        (1, "ha", "qm", "10000", True),
        (1, "m^2", "cm2", "10000", True),
        (1, "Kubikmeter", "Liter", "1000", True),
        (1, "US gal", "l", "3.785411784", True),
        (0, "°C", "°F", "32", True),
        (100, "Grad Celsius", "K", "373.15", True),
        (-40, "F", "C", "-40", True),
        (0, "K", "°C", "-273.15", True),
        (90, "Minuten", "h", "1.5", True),
        (1, "kWh", "MJ", "3.6", True),
        (1, "kcal", "kJ", "4.184", True),
        (100, "PS", "kW", "73.549875", True),
        (1, "bar", "hPa", "1000", True),
        (1, "atm", "Torr", "760", True),
        (1, "psi", "Pa", "6894.757293168361336722673445", False),
        (1, "GiB", "MB", "1073.741824", True),
        (100, "Mbit", "MB", "12.5", True),
        (0.1, "m", "cm", "10", True),
    ],
)
def test_conversions(given: Any, source: str, target: str, result: str, exact: bool) -> None:
    answer = ok("convert_unit", value=given, from_unit=source, to_unit=target)
    assert (answer["result"]["value"], answer["exact"]) == (result, exact)
    assert set(answer["input"]) == {"value", "unit", "to"}


def test_every_unit_converts_to_itself_and_back() -> None:
    for dimension, rows in units._UNITS.items():
        base = next(s for s, row in rows.items() if row[0] == "1")
        for symbol in rows:
            unit = units.unit(symbol, "unit")
            assert (unit.symbol, unit.dimension) == (symbol, dimension)
            assert units.convert(Decimal(7), unit, unit)["result"]["value"] == "7"
            there = units.convert(Decimal(7), unit, units.unit(base, "unit"))["result"]
            back = units.convert(Decimal(there["value"]), units.unit(base, "unit"), unit)
            assert abs(Decimal(back["result"]["value"]) - 7) < Decimal("1E-20"), symbol


@pytest.mark.parametrize(
    "name",
    (
        "gallon Gallone ton Pfund Zentner ounce Unze hp KB mb Kalorie Barrel pint Monat Jahr Grad"
    ).split(),
)
def test_ambiguous_units_are_refused_with_the_choices(name: str) -> None:
    assert refused("convert_unit", value=1, from_unit=name, to_unit="kg") == "ambiguous_unit"


@pytest.mark.parametrize(
    ("given", "source", "target", "code"),
    [
        (1, "kg", "m", "incompatible_units"),
        (1, "parsec", "m", "unknown_unit"),
        (1, "MM", "m", "unknown_unit"),
        (1, "", "m", "invalid_argument"),
        (1, "x" * 61, "m", "invalid_argument"),
        (1, ["m"], "m", "invalid_argument"),
        (-300, "°C", "K", "out_of_range"),
        ("1.234,5", "m", "km", "ambiguous_number"),
        ("1,5", "m", "km", "ambiguous_number"),
        ("zwei", "m", "km", "invalid_number"),
        ("1 2", "m", "km", "invalid_number"),
        ("9" * 200, "m", "km", "number_too_long"),
        (10**60, "m", "km", "number_too_long"),
        (float("nan"), "m", "km", "invalid_number"),
        (float("inf"), "m", "km", "invalid_number"),
        (True, "m", "km", "invalid_number"),
        ("1e1000", "km", "nm", "out_of_range"),
    ],
)
def test_refused_conversions(given: Any, source: Any, target: str, code: str) -> None:
    assert refused("convert_unit", value=given, from_unit=source, to_unit=target) == code


def test_a_value_with_a_decimal_comma() -> None:
    arguments = {"value": "-1.234,5", "from_unit": "m", "to_unit": "km"}
    answer = ok("convert_unit", **arguments, decimal_separator=",")
    assert answer["input"]["value"] == "-1234.5"
    assert answer["result"] == {"value": "-1.2345", "unit": "km"}


# --- aggregate_table ------------------------------------------------------------------------

ROWS = [
    {"region": "Nord", "umsatz": 0.1, "jahr": 2025},
    {"region": "Süd", "umsatz": "0.2", "jahr": 2025},
    {"region": "Nord", "umsatz": 0.2, "jahr": 2026},
    {"region": "Süd", "umsatz": None, "jahr": 2026},
]


def test_totals_of_numbers() -> None:
    answer = ok("aggregate_table", values=[0.1, 0.2, "3", 4])
    assert answer["result"] == {
        "count": 4,
        "sum": "7.3",
        "avg": "1.825",
        "min": "0.1",
        "max": "4",
        "median": "1.6",
    }
    assert answer["input"] == {"numbers": ["0.1", "0.2", "3", "4"]}
    thirds = ok("aggregate_table", values=[1, 1, 2], functions=["avg", "median"])["result"]
    assert thirds == {
        "avg": "1.333333333333333333333333333",
        "median": "1",
        "rounded": ["avg"],
    }


def test_totals_per_group() -> None:
    answer = ok(
        "aggregate_table",
        rows=ROWS,
        column="umsatz",
        group_by=["region"],
        functions=["sum", "count"],
    )
    assert answer["result"] == {"sum": "0.5", "count": 3}
    assert answer["groups"] == [
        {"group": {"region": "Nord"}, "rows": 2, "sum": "0.3", "count": 2},
        {"group": {"region": "Süd"}, "rows": 2, "sum": "0.2", "count": 1},
    ]
    assert answer["input"] == {
        "rows": 4,
        "column": "umsatz",
        "group_by": ["region"],
        "empty_cells_left_out": 1,
        "numbers": ["0.1", "0.2", "0.2"],
    }
    two = ok("aggregate_table", rows=ROWS, column="umsatz", group_by=["region", "jahr"])
    assert len(two["groups"]) == 4
    empty = two["groups"][-1]
    assert (empty["count"], empty["sum"], empty["avg"], empty["median"]) == (0, "0", None, None)


def test_rows_are_counted_without_a_column() -> None:
    answer = ok("aggregate_table", rows=ROWS, group_by="jahr", functions=["count"])
    assert answer["result"] == {"count": 4}
    assert [g["count"] for g in answer["groups"]] == [2, 2]


def test_values_that_look_alike_are_different_groups() -> None:
    rows = [{"k": k, "v": 1} for k in (1, "1", True, None)]
    assert len(ok("aggregate_table", rows=rows, column="v", group_by=["k"])["groups"]) == 4


def test_only_some_numbers_are_repeated() -> None:
    given = ok("aggregate_table", values=list(range(60)))["input"]
    assert (len(given["numbers"]), given["numbers_not_shown"]) == (50, 10)


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ({}, "invalid_argument"),
        ({"values": []}, "invalid_argument"),
        ({"values": [1], "rows": [{}]}, "invalid_argument"),
        ({"values": [1], "column": "a"}, "invalid_argument"),
        ({"values": [1] * 5001}, "too_many_rows"),
        ({"values": ["1,5"]}, "ambiguous_number"),
        ({"values": ["n/a"]}, "invalid_number"),
        ({"values": [None]}, "invalid_number"),
        ({"values": [1], "functions": ["stdev"]}, "invalid_argument"),
        ({"values": [1], "functions": []}, "invalid_argument"),
        ({"values": [1], "functions": [["sum"]]}, "invalid_argument"),
        ({"values": ["9e1000", "9e1000"]}, "out_of_range"),
        ({"rows": [{"a": 1}]}, "invalid_argument"),
        ({"rows": [{"a": 1}, {"b": 2}], "column": "a"}, "unknown_column"),
        ({"rows": [[1]], "column": "a"}, "invalid_row"),
        ({"rows": [{"a": 1, "g": {}}], "column": "a", "group_by": ["g"]}, "invalid_row"),
        ({"rows": [{"a": 1}], "column": "a", "group_by": ["a"] * 4}, "invalid_argument"),
        (
            {"rows": [{"a": 1, "g": i} for i in range(201)], "column": "a", "group_by": ["g"]},
            "too_many_groups",
        ),
        ({"values": [1], "surprise": 1}, "invalid_argument"),
        ({"values": [1], "decimal_separator": "'"}, "invalid_argument"),
    ],
)
def test_refused_tables(arguments: dict[str, Any], code: str) -> None:
    assert refused("aggregate_table", **arguments) == code


def test_the_definitions_name_every_argument() -> None:
    for tool in TOOLS.values():
        schema = tool.input_schema
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) <= set(schema["properties"])
        assert len(tool.description) < 1000
