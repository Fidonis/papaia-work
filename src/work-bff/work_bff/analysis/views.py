"""The view on a dataset: grouping, measure, split and filters, and its computed result.

The result is computed here, not in the browser, so that the person and the model see the
same figures (the model gets the result of the view the person has open).
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

from work_bff.analysis.dataset import Cell, cell_key, sort_value

Agg = Literal["sum", "avg", "count", "min", "max"]
MAX_CATEGORIES = 100
MAX_SERIES = 8
GROUPABLE_MAX = 50
_TOTAL_NAME = re.compile(r"gesamt|insgesamt|summe|total", re.IGNORECASE)


class FilterSpec(BaseModel):
    column: str = Field(max_length=255)
    values: list[str] = Field(max_length=500)


class ViewSpec(BaseModel):
    chart: Literal["bar", "line", "table"] = "bar"
    x: str | None = Field(default=None, max_length=255)
    measure: str | None = Field(default=None, max_length=255)
    agg: Agg = "sum"
    series: str | None = Field(default=None, max_length=255)
    filters: list[FilterSpec] = Field(default_factory=list, max_length=20)


class Kpi(BaseModel):
    kind: Literal["overall", "rows", "series", "best", "worst", "top", "bottom"]
    value: float | None
    label: str | None = None
    change: float | None = None
    base: str | None = None


class ViewResult(BaseModel):
    categories: list[str]
    series: list[str]
    # values[category][series]
    values: list[list[float | None]]
    totals: list[float | None]
    series_totals: list[float | None]
    overall: float | None
    rows: int
    categories_total: int
    series_total: int
    kpis: list[Kpi]


def _types(columns: list[dict[str, Any]]) -> dict[str, str]:
    return {c["name"]: c["type"] for c in columns}


def normalize(view: ViewSpec, columns: list[dict[str, Any]]) -> ViewSpec:
    """Drops what does not fit the columns, e.g. after a suggestion naming an unknown column."""
    types = _types(columns)
    x = view.x if view.x in types else None
    measure = view.measure if view.measure in types and types[view.measure] == "number" else None
    agg: Agg = view.agg if measure else "count"
    series = view.series if view.series in types and view.series != x else None
    filters: list[FilterSpec] = []
    seen: set[str] = set()
    for spec in view.filters:
        if spec.column in types and spec.column not in seen and spec.values:
            seen.add(spec.column)
            filters.append(FilterSpec(column=spec.column, values=list(dict.fromkeys(spec.values))))
    return ViewSpec(chart=view.chart, x=x, measure=measure, agg=agg, series=series, filters=filters)


def default_view(columns: list[dict[str, Any]]) -> ViewSpec:
    def groupable(c: dict[str, Any]) -> bool:
        return bool(2 <= c["distinct"] <= GROUPABLE_MAX)

    text = [c for c in columns if c["type"] == "text" and groupable(c)]
    dates = [c for c in columns if c["type"] == "date"]
    others = [c for c in columns if groupable(c)]
    candidates = text or dates or others
    x_col = candidates[0] if candidates else None
    x = x_col["name"] if x_col else None
    numbers = [c for c in columns if c["type"] == "number" and c["name"] != x]
    # Prefer amounts to shares, a total ("Umsatz gesamt") to its parts, and amounts to codes and
    # years: integer columns with few distinct values come last.
    numbers.sort(
        key=lambda c: (
            is_percent(c),
            _TOTAL_NAME.search(c["name"]) is None,
            bool(c["integer"] and c["distinct"] <= GROUPABLE_MAX),
        )
    )
    first = numbers[0] if numbers else None
    chart: Literal["bar", "line", "table"] = "line" if x_col and x_col["type"] == "date" else "bar"
    agg: Agg = "count" if first is None else default_agg(first)
    return ViewSpec(chart=chart, x=x, measure=first["name"] if first else None, agg=agg)


def is_percent(column: dict[str, Any] | None) -> bool:
    return bool(column and column.get("format") == "percent")


def default_agg(column: dict[str, Any]) -> Agg:
    """Shares are averaged; a sum of percentages means nothing."""
    return "avg" if is_percent(column) else "sum"


@dataclass(slots=True)
class _Acc:
    rows: int = 0
    count: int = 0
    total: float = 0.0
    low: float | None = None
    high: float | None = None

    def add(self, value: Cell) -> None:
        self.rows += 1
        if isinstance(value, int | float):
            number = float(value)
            self.count += 1
            self.total += number
            self.low = number if self.low is None else min(self.low, number)
            self.high = number if self.high is None else max(self.high, number)

    def value(self, agg: Agg) -> float | None:
        if agg == "count":
            return float(self.rows)
        if not self.count:
            return None
        if agg == "sum":
            return self.total
        if agg == "avg":
            return self.total / self.count
        return self.low if agg == "min" else self.high


def filtered_rows(
    columns: list[dict[str, Any]], rows: list[list[Cell]], view: ViewSpec
) -> list[list[Cell]]:
    index = {c["name"]: i for i, c in enumerate(columns)}
    checks = [(index[f.column], set(f.values)) for f in view.filters if f.column in index]
    if not checks:
        return rows
    return [row for row in rows if all(cell_key(row[i]) in allowed for i, allowed in checks)]


def compute(columns: list[dict[str, Any]], rows: list[list[Cell]], view: ViewSpec) -> ViewResult:
    index = {c["name"]: i for i, c in enumerate(columns)}
    types = _types(columns)
    selected = filtered_rows(columns, rows, view)
    m = index.get(view.measure) if view.measure else None
    agg: Agg = view.agg if m is not None else "count"
    xi = index.get(view.x) if view.x else None
    si = index.get(view.series) if view.series else None

    cells: dict[tuple[str, str], _Acc] = defaultdict(_Acc)
    by_category: dict[str, _Acc] = defaultdict(_Acc)
    by_series: dict[str, _Acc] = defaultdict(_Acc)
    overall = _Acc()
    sample: dict[tuple[str, str], Cell] = {}
    for row in selected:
        xv = row[xi] if xi is not None else None
        sv = row[si] if si is not None else None
        xk, sk = cell_key(xv), cell_key(sv)
        sample.setdefault(("x", xk), xv)
        sample.setdefault(("s", sk), sv)
        value = row[m] if m is not None else None
        for acc in (cells[(xk, sk)], by_category[xk], by_series[sk], overall):
            acc.add(value)

    def order(axis: str, keys: list[str], kind: str | None, by_value: dict[str, _Acc]) -> list[str]:
        if kind in ("date", "number") or axis == "s":
            return sorted(keys, key=lambda k: sort_value(kind or "text", sample[(axis, k)]))
        # Categories of text: largest first, as in a ranking.
        return sorted(keys, key=lambda k: (_none_last(by_value[k].value(agg)), k.casefold()))

    x_kind = types.get(view.x or "")
    s_kind = types.get(view.series or "")
    categories = order("x", list(by_category), x_kind, by_category)
    series = order("s", list(by_series), s_kind, by_series) if si is not None else [""]
    categories_total, series_total = len(categories), len(series)
    categories, series = categories[:MAX_CATEGORIES], series[:MAX_SERIES]

    values = [
        [_clean(cells[(c, s)].value(agg)) if (c, s) in cells else None for s in series]
        for c in categories
    ]
    result = ViewResult(
        categories=categories,
        series=series if si is not None else [],
        values=values,
        totals=[_clean(by_category[c].value(agg)) for c in categories],
        series_totals=[_clean(by_series[s].value(agg)) for s in series] if si is not None else [],
        overall=_clean(overall.value(agg)) if selected else None,
        rows=len(selected),
        categories_total=categories_total,
        series_total=series_total if si is not None else 0,
        kpis=[],
    )
    result.kpis = _kpis(result, agg, has_x=xi is not None, periods=_periods(s_kind, result.series))
    return result


def _periods(kind: str | None, keys: list[str]) -> bool:
    """Whether the split runs over time (dates, years, "2026-Q2"): only then a change means much."""
    if kind in ("date", "number"):
        return True
    return bool(keys) and all(any(ch.isdigit() for ch in key) for key in keys)


def _none_last(value: float | None) -> tuple[int, float]:
    return (1, 0.0) if value is None else (0, -value)


def _clean(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, 6)


def change(base: float | None, value: float | None) -> float | None:
    if base is None or value is None or base == 0:
        return None
    return (value - base) / abs(base)


def _kpis(result: ViewResult, agg: Agg, *, has_x: bool, periods: bool) -> list[Kpi]:
    """At most four figures above the chart.

    A split into two periods (e.g. two quarters) is compared: both totals, the change, and the
    groups with the best and the worst change. Otherwise: the overall figure, rows, largest and
    smallest group.
    """
    kpis: list[Kpi] = []
    if len(result.series) == 2 and periods:
        first, second = result.series
        a, b = result.series_totals
        kpis.append(Kpi(kind="series", value=b, label=second, change=change(a, b), base=first))
        kpis.append(Kpi(kind="series", value=a, label=first))
        changes = [
            (change(row[0], row[1]), category)
            for category, row in zip(result.categories, result.values, strict=True)
        ]
        known = [(c, k) for c, k in changes if c is not None]
        if has_x and len(known) >= 2:
            best = max(known, key=lambda item: item[0])
            worst = min(known, key=lambda item: item[0])
            kpis.append(Kpi(kind="best", value=best[0], label=best[1], change=best[0], base=first))
            kpis.append(
                Kpi(kind="worst", value=worst[0], label=worst[1], change=worst[0], base=first)
            )
        return kpis
    kpis.append(Kpi(kind="overall", value=result.overall))
    if agg != "count":
        kpis.append(Kpi(kind="rows", value=float(result.rows)))
    ranked = [
        (t, c) for t, c in zip(result.totals, result.categories, strict=True) if t is not None
    ]
    if has_x and len(ranked) >= 2:
        top = max(ranked, key=lambda item: item[0])
        bottom = min(ranked, key=lambda item: item[0])
        kpis.append(Kpi(kind="top", value=top[0], label=top[1]))
        kpis.append(Kpi(kind="bottom", value=bottom[0], label=bottom[1]))
    return kpis[:4]


def rows_page(
    columns: list[dict[str, Any]],
    rows: list[list[Cell]],
    view: ViewSpec,
    *,
    offset: int,
    limit: int,
    sort: str | None,
    descending: bool,
) -> tuple[int, list[list[Cell]]]:
    selected = filtered_rows(columns, rows, view)
    index = {c["name"]: i for i, c in enumerate(columns)}
    if sort in index:
        i = index[sort]
        kind = columns[i]["type"]
        present = [r for r in selected if r[i] is not None]
        empty = [r for r in selected if r[i] is None]
        present.sort(key=lambda r: sort_value(kind, r[i]), reverse=descending)
        selected = present + empty
    return len(selected), selected[offset : offset + limit]
