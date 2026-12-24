"""Totals over a list of numbers or a list of rows, optionally per group.

`analysis/views.py` computes the views of an uploaded table with binary floating point, rounds
to six places and cuts the groups to what a chart shows. Here the figures are decimal, a median
is needed and nothing may be left out silently, so the grouping is a small one of its own.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, DecimalException, Inexact
from typing import Any

from work_bff.calc.numbers import CalcError, Separator, context, number, written

FUNCTIONS = ("count", "sum", "avg", "min", "max", "median")
MAX_ROWS = 5000
MAX_GROUPS = 200
MAX_GROUP_COLUMNS = 3
_NAME_MAX = 200
# Numbers repeated in the answer, so that a person can compare them with the source.
_ECHO = 50


@dataclass(slots=True)
class _Group:
    members: dict[str, Any]
    values: list[Decimal] = field(default_factory=list)
    rows: int = 0


def _totals(values: list[Decimal], functions: list[str]) -> dict[str, Any]:
    arithmetic = context()
    ordered = sorted(values)
    count = len(values)
    middle = count // 2

    def total() -> Decimal:
        result = Decimal(0)
        for value in values:
            result = arithmetic.add(result, value)
        return result

    def median() -> Decimal:
        if count % 2:
            return ordered[middle]
        return arithmetic.divide(arithmetic.add(ordered[middle - 1], ordered[middle]), Decimal(2))

    compute = {
        "sum": total,
        "avg": lambda: arithmetic.divide(total(), Decimal(count)),
        "min": lambda: ordered[0],
        "max": lambda: ordered[-1],
        "median": median,
    }
    answer: dict[str, Any] = {}
    rounded: list[str] = []
    for function in functions:
        if function == "count":
            answer["count"] = count
        elif not values:
            # Without a number only the count and the sum are known.
            answer[function] = "0" if function == "sum" else None
        else:
            arithmetic.clear_flags()
            try:
                value = compute[function]()
            except DecimalException:
                raise CalcError("out_of_range", "A total is too large.") from None
            exact = not arithmetic.flags[Inexact]
            answer[function] = written(value, exact=exact)
            if not exact:
                rounded.append(function)
    if rounded:
        answer["rounded"] = rounded
    return answer


def _functions(value: object) -> list[str]:
    if value is None:
        return list(FUNCTIONS)
    if not isinstance(value, list) or not value or any(f not in FUNCTIONS for f in value):
        raise CalcError("invalid_argument", f"functions is a list of: {', '.join(FUNCTIONS)}.")
    return list(dict.fromkeys(value))


def _limited(value: object, name: str) -> list[Any]:
    if not isinstance(value, list) or not value:
        raise CalcError("invalid_argument", f"{name} must be a list that is not empty.")
    if len(value) > MAX_ROWS:
        raise CalcError("too_many_rows", f"{name} may hold at most {MAX_ROWS} entries.")
    return value


def _column(value: object, name: str) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= _NAME_MAX:
        raise CalcError("invalid_argument", f"{name} must be the name of a column.")
    return value


def _group_columns(value: object) -> list[str]:
    if value is None:
        return []
    columns = value if isinstance(value, list) else [value]
    if not 0 < len(columns) <= MAX_GROUP_COLUMNS:
        raise CalcError("invalid_argument", f"group_by takes one to {MAX_GROUP_COLUMNS} columns.")
    return [_column(column, "group_by") for column in columns]


def _member(row: Mapping[str, Any], column: str, place: str) -> Any:
    value = row.get(column)
    if value is not None and not isinstance(value, str | int | float | bool):
        raise CalcError("invalid_row", f"{place}: {column!r} is not a single value.")
    return value[:_NAME_MAX] if isinstance(value, str) else value


def aggregate(
    *,
    values: object = None,
    rows: object = None,
    column: object = None,
    group_by: object = None,
    functions: object = None,
    separator: Separator = ".",
) -> dict[str, Any]:
    wanted = _functions(functions)
    if (values is None) == (rows is None):
        raise CalcError("invalid_argument", "Give either values or rows, not both.")
    if values is not None:
        if column is not None or group_by is not None:
            raise CalcError("invalid_argument", "column and group_by belong to rows.")
        numbers = [
            number(value, separator, f"values[{i}]")
            for i, value in enumerate(_limited(values, "values"))
        ]
        return {"result": _totals(numbers, wanted), "input": _echo(numbers)}

    table = _limited(rows, "rows")
    columns = _group_columns(group_by)
    measure = _column(column, "column") if column is not None else None
    if measure is None and wanted != ["count"]:
        raise CalcError("invalid_argument", "column names the numbers of the rows.")
    numbers = []
    empty = 0
    groups: dict[str, _Group] = {}
    for i, row in enumerate(table):
        if not isinstance(row, Mapping):
            raise CalcError("invalid_row", f"rows[{i}] is not an object.")
        if measure is not None and measure not in row:
            raise CalcError("unknown_column", f"rows[{i}] has no column {measure!r}.")
        cell = row.get(measure) if measure is not None else 1
        found = []
        if cell is None or (isinstance(cell, str) and not cell.strip()):
            empty += 1
        else:
            found = [number(cell, separator, f"rows[{i}].{measure}")]
        numbers += found
        if columns:
            members = {c: _member(row, c, f"rows[{i}]") for c in columns}
            # 1, "1" and true are three groups.
            key = json.dumps(list(members.values()))
            if key not in groups and len(groups) >= MAX_GROUPS:
                raise CalcError("too_many_groups", f"At most {MAX_GROUPS} groups are possible.")
            group = groups.setdefault(key, _Group(members))
            group.values += found
            group.rows += 1
    given = {
        "rows": len(table),
        "column": measure,
        "group_by": columns,
        "empty_cells_left_out": empty,
        **(_echo(numbers) if measure is not None else {}),
    }
    answer: dict[str, Any] = {"result": _totals(numbers, wanted), "input": given}
    if columns:
        answer["groups"] = [
            {"group": group.members, "rows": group.rows, **_totals(group.values, wanted)}
            for group in groups.values()
        ]
    return answer


def _echo(numbers: list[Decimal]) -> dict[str, Any]:
    echo: dict[str, Any] = {"numbers": [written(n) for n in numbers[:_ECHO]]}
    if len(numbers) > _ECHO:
        echo["numbers_not_shown"] = len(numbers) - _ECHO
    return echo
