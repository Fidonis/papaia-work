"""The calculation tools as the model gets them: definitions, checked arguments and typed errors.

Every answer is a JSON object with `result` and `input`, the arguments as they were understood; a
refusal is `{"error": {"code", "message"}}`. All tools read only their arguments.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from work_bff.calc import dates, expression, table, units
from work_bff.calc.numbers import CalcError, Separator, number

_SEPARATOR = {
    "type": "string",
    "enum": [".", ","],
    "description": "Decimal separator of the numbers given as text; default '.'.",
}
_HOLIDAYS = {
    "type": "array",
    "items": {"type": "string"},
    "maxItems": dates.MAX_HOLIDAYS,
    "description": "ISO dates that are no working days. No holiday is known otherwise.",
}


@dataclass(frozen=True, slots=True)
class CalcTool:
    name: str
    # German, as the titles of the tool servers; the front end has both languages.
    title: str
    description: str
    parameters: dict[str, Any]
    required: tuple[str, ...]
    run: Callable[[Mapping[str, Any]], dict[str, Any]]

    @property
    def input_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": self.parameters,
            "required": list(self.required),
            "additionalProperties": False,
        }


def _separator(arguments: Mapping[str, Any]) -> Separator:
    value = arguments.get("decimal_separator") or "."
    if value == ",":
        return ","
    if value == ".":
        return "."
    raise CalcError("invalid_argument", "decimal_separator is '.' or ','.")


def _calculate(arguments: Mapping[str, Any]) -> dict[str, Any]:
    text = arguments["expression"]
    if not isinstance(text, str):
        raise CalcError("invalid_argument", "expression must be text.")
    return expression.calculate(text, _separator(arguments))


def _whole(value: object, name: str) -> int:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise CalcError("invalid_argument", f"{name} must be a whole number.")
    return value


def _date_calculate(arguments: Mapping[str, Any]) -> dict[str, Any]:
    operation = arguments["operation"]
    expected = {
        "difference": {"start", "end"},
        "add": {"date", "amount", "unit"},
        "subtract": {"date", "amount", "unit"},
        "describe": {"date"},
    }.get(operation if isinstance(operation, str) else "")
    if expected is None:
        raise CalcError("invalid_argument", "operation is difference, add, subtract or describe.")
    optional = {"operation", "holidays"} | ({"include_start"} if "start" in expected else set())
    given = {name for name, value in arguments.items() if value is not None}
    if missing := expected - given:
        raise CalcError("invalid_argument", f"{operation} needs {', '.join(sorted(missing))}.")
    if unused := given - expected - optional:
        raise CalcError(
            "invalid_argument", f"{operation} does not take {', '.join(sorted(unused))}."
        )
    holidays = dates.holiday_set(arguments.get("holidays"))
    if operation == "difference":
        include_start = arguments.get("include_start") or False
        if not isinstance(include_start, bool):
            raise CalcError("invalid_argument", "include_start is true or false.")
        start = dates.iso_date(arguments["start"], "start")
        end = dates.iso_date(arguments["end"], "end")
        return dates.difference(start, end, holidays, include_start=include_start)
    day = dates.iso_date(arguments["date"], "date")
    if operation == "describe":
        return dates.describe(day, holidays)
    unit = arguments["unit"]
    if unit not in dates.UNITS:
        raise CalcError("invalid_argument", f"unit is one of: {', '.join(dates.UNITS)}.")
    return dates.shift(operation, day, _whole(arguments["amount"], "amount"), unit, holidays)


def _convert_unit(arguments: Mapping[str, Any]) -> dict[str, Any]:
    value = number(arguments["value"], _separator(arguments), "value")
    source = units.unit(arguments["from_unit"], "from_unit")
    return units.convert(value, source, units.unit(arguments["to_unit"], "to_unit"))


def _aggregate_table(arguments: Mapping[str, Any]) -> dict[str, Any]:
    return table.aggregate(
        values=arguments.get("values"),
        rows=arguments.get("rows"),
        column=arguments.get("column"),
        group_by=arguments.get("group_by"),
        functions=arguments.get("functions"),
        separator=_separator(arguments),
    )


TOOLS: dict[str, CalcTool] = {
    tool.name: tool
    for tool in (
        CalcTool(
            "calculate",
            "Berechnen",
            "Computes an arithmetic expression exactly (decimal, 60 digits; 0.1 + 0.2 is 0.3). "
            "Operators: + - * / // (rounded down) % (remainder) ** and brackets. Functions: "
            "sqrt, abs, round(x; places) (half up), floor, ceil, min, max, sum, avg, ln, log10, "
            "exp, sin, cos, tan (radians). Constants: pi, e. A percentage is '19%' at the end of "
            "a value: write 200 * 19% or 200 * 119%, not 200 + 19%. Numbers have a decimal point "
            "and no thousands separators; separate arguments with ';'. For numbers with a "
            "decimal comma set decimal_separator to ','. Ambiguous numbers such as 1,234 are "
            "refused. The answer repeats the input as it was understood; compare it.",
            {
                "expression": {
                    "type": "string",
                    "maxLength": expression.MAX_LENGTH,
                    "description": "For example (1250.50 - 80) * 19% or round(10 / 3; 2).",
                },
                "decimal_separator": _SEPARATOR,
            },
            ("expression",),
            _calculate,
        ),
        CalcTool(
            "date_calculate",
            "Mit Daten rechnen",
            "Calculates with calendar dates (ISO, YYYY-MM-DD). operation 'difference' takes start "
            "and end and returns days, weeks, calendar years/months/days and working days; the "
            "end counts, the start only with include_start. 'add' and 'subtract' take date, "
            "amount and unit (days, weeks, months, years, working_days). 'describe' takes date "
            "and returns weekday, ISO week and day of the year. Working days are Monday to "
            "Friday without the dates in holidays; no public holiday is known by itself, so say "
            "which ones were left out. The answer names the rules that were applied.",
            {
                "operation": {
                    "type": "string",
                    "enum": ["difference", "add", "subtract", "describe"],
                },
                "date": {"type": "string", "description": "For add, subtract and describe."},
                "start": {"type": "string", "description": "For difference."},
                "end": {"type": "string", "description": "For difference."},
                "amount": {"type": "integer", "minimum": 0, "maximum": dates.MAX_AMOUNT},
                "unit": {"type": "string", "enum": list(dates.UNITS)},
                "holidays": _HOLIDAYS,
                "include_start": {"type": "boolean", "description": "For difference."},
            },
            ("operation",),
            _date_calculate,
        ),
        CalcTool(
            "convert_unit",
            "Einheiten umrechnen",
            "Converts a value between units of length, mass, area, volume, temperature, time, "
            "speed, energy, power, pressure or data size with exact factors. Units are symbols "
            "(km, kg, m², l, °C, km/h, kWh, PS, bar, MB, MiB; case matters) or German or English "
            "names. Names that stand for several units (gallon, ton, Pfund, hp) are refused with "
            "the choices.",
            {
                "value": {"type": ["number", "string"]},
                "from_unit": {"type": "string", "maxLength": 60},
                "to_unit": {"type": "string", "maxLength": 60},
                "decimal_separator": _SEPARATOR,
            },
            ("value", "from_unit", "to_unit"),
            _convert_unit,
        ),
        CalcTool(
            "aggregate_table",
            "Tabelle auswerten",
            "Computes count, sum, avg, min, max and median exactly, either over values (a list of "
            "numbers) or over the column of rows (a list of objects), optionally per group "
            f"(group_by: a column or up to {table.MAX_GROUP_COLUMNS}). At most {table.MAX_ROWS} "
            "entries. Empty cells are left out and counted; anything else that is not a number "
            "is refused.",
            {
                "values": {
                    "type": "array",
                    "items": {"type": ["number", "string"]},
                    "maxItems": table.MAX_ROWS,
                },
                "rows": {
                    "type": "array",
                    "items": {"type": "object"},
                    "maxItems": table.MAX_ROWS,
                },
                "column": {"type": "string", "description": "The column with the numbers."},
                "group_by": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": table.MAX_GROUP_COLUMNS,
                },
                "functions": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(table.FUNCTIONS)},
                    "description": "Default: all.",
                },
                "decimal_separator": _SEPARATOR,
            },
            (),
            _aggregate_table,
        ),
    )
}


def run(name: str, arguments: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    """The answer of a tool and whether it is a refusal."""
    tool = TOOLS[name]
    try:
        if unknown := sorted(set(arguments) - set(tool.parameters)):
            raise CalcError(
                "invalid_argument",
                f"Unknown arguments: {', '.join(json.dumps(n[:40]) for n in unknown[:5])}.",
            )
        if missing := [n for n in tool.required if arguments.get(n) is None]:
            raise CalcError("invalid_argument", f"Missing arguments: {', '.join(missing)}.")
        return tool.run(arguments), False
    except CalcError as exc:
        return {"error": {"code": exc.code, "message": exc.message}}, True
