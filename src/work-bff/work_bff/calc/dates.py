"""Calendar calculation with ISO dates (Gregorian calendar, no times and no time zones).

Rules, which every answer names where they apply:

- **Months and years**: the day of the month stays; where the target month is too short, it is the
  last day of that month (31 January + 1 month = 28 or 29 February).
- **Working days**: Monday to Friday without the holidays the caller lists. No holiday is known
  otherwise, as they differ by state and country.
- **Counting**: the start is not counted and the end is, unless `include_start` is set.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from typing import Any

from work_bff.calc.numbers import CalcError

UNITS = ("days", "weeks", "months", "years", "working_days")
MAX_AMOUNT = 100_000
MAX_WORKING_DAYS = 20_000
MAX_HOLIDAYS = 1000
_ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_WEEKDAYS = (
    ("Montag", "Monday"),
    ("Dienstag", "Tuesday"),
    ("Mittwoch", "Wednesday"),
    ("Donnerstag", "Thursday"),
    ("Freitag", "Friday"),
    ("Samstag", "Saturday"),
    ("Sonntag", "Sunday"),
)
_MONTH_RULE = (
    "The day of the month stays the same; where the target month is shorter, its last day is taken."
)


def iso_date(value: object, name: str) -> date:
    if isinstance(value, str) and _ISO.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise CalcError(
                "invalid_date", f"{name}: {value} is not a day of the calendar."
            ) from None
    raise CalcError("invalid_date", f"{name} must be an ISO date such as 2026-12-24.")


def holiday_set(values: object) -> set[date]:
    if values is None:
        return set()
    if not isinstance(values, list) or len(values) > MAX_HOLIDAYS:
        raise CalcError(
            "invalid_argument", f"holidays is a list of at most {MAX_HOLIDAYS} ISO dates."
        )
    return {iso_date(value, "holidays") for value in values}


def described(day: date) -> dict[str, Any]:
    year, week, _ = day.isocalendar()
    german, english = _WEEKDAYS[day.weekday()]
    return {
        "date": day.isoformat(),
        "weekday": {"de": german, "en": english},
        "iso_week": f"{year:04d}-W{week:02d}",
    }


def _out_of_range() -> CalcError:
    return CalcError("out_of_range", "The date is outside the years 0001 to 9999.")


def _shifted(day: date, days: int) -> date:
    try:
        return day + timedelta(days=days)
    except OverflowError:
        raise _out_of_range() from None


def add_months(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    if not 1 <= year <= 9999:
        raise _out_of_range()
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, last))


def _working(day: date, holidays: set[date]) -> bool:
    return day.weekday() < 5 and day not in holidays


def add_working_days(day: date, amount: int, holidays: set[date]) -> date:
    step = 1 if amount >= 0 else -1
    left = abs(amount)
    while left:
        day = _shifted(day, step)
        if _working(day, holidays):
            left -= 1
    return day


def _weekdays_up_to(ordinal: int) -> int:
    """Mondays to Fridays among the days 1 to `ordinal` (day 1 is a Monday)."""
    weeks, rest = divmod(ordinal, 7)
    return weeks * 5 + min(rest, 5)


def working_days_between(start: date, end: date, holidays: set[date], *, start_too: bool) -> int:
    """Working days after `start` up to and with `end`; with `start_too` from `start` on."""
    first = start.toordinal() - (1 if start_too else 0)
    count = _weekdays_up_to(end.toordinal()) - _weekdays_up_to(first)
    return count - sum(
        h.weekday() < 5 and first < h.toordinal() <= end.toordinal() for h in holidays
    )


def _working_rule(holidays: set[date]) -> str:
    listed = (
        f"and without the {len(holidays)} holidays given"
        if holidays
        else "no holidays were given, so public holidays count as working days"
    )
    return f"Working days are Monday to Friday, {listed}."


def difference(
    start: date, end: date, holidays: set[date], *, include_start: bool
) -> dict[str, Any]:
    low, high = min(start, end), max(start, end)
    days = (high - low).days + (1 if include_start else 0)
    months = (high.year - low.year) * 12 + high.month - low.month
    if add_months(low, months) > high:
        months -= 1
    return {
        "result": {
            "days": days,
            "weeks": {"weeks": days // 7, "days": days % 7},
            "calendar": {
                "years": months // 12,
                "months": months % 12,
                "days": (high - add_months(low, months)).days,
            },
            "full_months": months,
            "working_days": working_days_between(low, high, holidays, start_too=include_start),
            "end_before_start": end < start,
        },
        "input": {
            "operation": "difference",
            "start": described(start),
            "end": described(end),
            "include_start": include_start,
            "holidays": sorted(h.isoformat() for h in holidays),
        },
        "rules": [
            "days, weeks and working_days count the end "
            + ("and the start." if include_start else "but not the start."),
            "calendar and full_months run from the earlier to the later date. " + _MONTH_RULE,
            _working_rule(holidays),
        ],
    }


def shift(operation: str, day: date, amount: int, unit: str, holidays: set[date]) -> dict[str, Any]:
    limit = MAX_WORKING_DAYS if unit == "working_days" else MAX_AMOUNT
    if not 0 <= amount <= limit:
        raise CalcError("out_of_range", f"amount is a whole number from 0 to {limit} for {unit}.")
    signed = -amount if operation == "subtract" else amount
    rules: list[str] = []
    if unit in ("months", "years"):
        result = add_months(day, signed * (12 if unit == "years" else 1))
        rules.append(_MONTH_RULE)
    elif unit == "working_days":
        result = add_working_days(day, signed, holidays)
        rules += [_working_rule(holidays), "The start itself is not counted."]
    else:
        result = _shifted(day, signed * (7 if unit == "weeks" else 1))
    given: dict[str, Any] = {
        "operation": operation,
        "date": described(day),
        "amount": amount,
        "unit": unit,
    }
    if unit == "working_days":
        given["holidays"] = sorted(h.isoformat() for h in holidays)
    return {"result": described(result), "input": given, "rules": rules}


def describe(day: date, holidays: set[date]) -> dict[str, Any]:
    return {
        "result": {
            **described(day),
            "day_of_year": day.timetuple().tm_yday,
            "leap_year": calendar.isleap(day.year),
            "working_day": _working(day, holidays),
        },
        "input": {
            "operation": "describe",
            "date": day.isoformat(),
            "holidays": sorted(h.isoformat() for h in holidays),
        },
        "rules": [_working_rule(holidays)],
    }
