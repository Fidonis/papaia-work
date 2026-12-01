"""Reading a file of the person into a dataset: named, typed columns and rows.

The shape follows the content type `papaia.dataset/1` of the concept (§9.2). Cells are
JSON values: numbers, ISO dates ("2026-07-01" or "2026-07-01 14:30"), text, or null.

CSV files are read as UTF-8 (with or without BOM) or Windows-1252. The delimiter and the
decimal separator are detected; German files with ";" and decimal comma work as they come
out of Excel. XLSX files are read from the first sheet with content; formulas count with the
value Excel stored last.

Reports made for people rarely start with the table: a title, a date or a blank line comes
first, and total or note lines follow it. The header is the first line about as wide as the
table; total and note lines at the end are left out, so a total never counts twice. Both are
recorded in the dataset's info, so the person sees what was skipped.

Percentages keep their meaning: numbers that Excel formats as percent and CSV values such as
"51,2 %" are stored as fractions (0.512), and their column carries the format "percent".
"""

from __future__ import annotations

import csv
import io
import math
import re
import warnings
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

import openpyxl

Cell = int | float | str | None

XLSX_MAGIC = b"PK\x03\x04"
OLE_MAGIC = b"\xd0\xcf\x11\xe0"  # the old binary .xls format
CATEGORY_LIMIT = 200
TOP_VALUES = 5
HEADER_SCAN = 10  # lines above the table searched for the header
# Quoted text and escaped characters in an Excel number format: a "%" there is no percentage.
_FORMAT_LITERALS = re.compile(r'"[^"]*"|\\.')

# The first cell of a total line below the table: "Gesamt", "Summe 2026", "Ø pro Monat", …
_TOTAL_LINE = re.compile(
    r"^(?:gesamt|gesamtsumme|gesamtergebnis|insgesamt|summe|zwischensumme|ergebnis|"
    r"durchschnitt|mittelwert|median|ø|⌀|total|grand total|subtotal|sum|average|avg|mean)"
    r"(?!\w)",
    re.IGNORECASE,
)
# Cells that stand for "no value" in a number or date column: dashes and Excel's error values.
_PLACEHOLDERS = frozenset(
    {
        "-",
        "\u2013",  # en dash
        "\u2014",  # em dash
        "n/a",
        "n.a.",
        "k.a.",
        "k. a.",
        "#n/a",
        "#nv",
        "#div/0!",
        "#value!",
        "#wert!",
        "#ref!",
        "#bezug!",
        "#name?",
        "#num!",
        "#zahl!",
        "#null!",
    }
)


class DatasetError(Exception):
    def __init__(self, code: str, status: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(slots=True, frozen=True)
class Limits:
    max_rows: int = 20_000
    max_columns: int = 100
    max_cell_chars: int = 500
    # Unpacked size of an XLSX archive; guards against zip bombs.
    max_unpacked_bytes: int = 200 * 1024 * 1024


@dataclass(slots=True)
class Dataset:
    columns: list[dict[str, Any]]
    rows: list[list[Cell]]
    info: dict[str, Any]


def read_file(data: bytes, limits: Limits, locale: str = "de") -> Dataset:
    percent: set[int] = set()
    if data.startswith(XLSX_MAGIC):
        raw, info, percent = _read_xlsx(data, limits)
        hint = "de"
    elif data.startswith(OLE_MAGIC):
        raise DatasetError("unsupported_format")
    else:
        raw, info = _read_text(data, limits)
        hint = "de" if info["delimiter"] == ";" else "en"
    return _build(raw, info, limits, hint, locale, percent)


# --- Reading ------------------------------------------------------------------------------


def _read_text(data: bytes, limits: Limits) -> tuple[list[list[Any]], dict[str, Any]]:
    if b"\x00" in data[:8192]:
        raise DatasetError("unsupported_format")
    text, encoding = _decode(data)
    if not text.strip():
        raise DatasetError("file_empty")
    delimiter = _delimiter(text)
    rows: list[list[Any]] = []
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            rows.append(row)
            if len(rows) > limits.max_rows + 1:
                raise DatasetError("too_many_rows", 413)
    except csv.Error as exc:
        raise DatasetError("unreadable_file") from exc
    return rows, {"format": "csv", "delimiter": delimiter, "encoding": encoding}


def _decode(data: bytes) -> tuple[str, str]:
    for encoding, label in (("utf-8-sig", "UTF-8"), ("cp1252", "Windows-1252")):
        try:
            return data.decode(encoding), label
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1"), "ISO-8859-1"


def _delimiter(text: str) -> str:
    """The delimiter that splits the first lines into the same number of fields, widest first."""
    lines = [line for line in text[:64_000].splitlines()[:50] if line.strip()]
    best, best_score = ",", -1
    for candidate in (";", ",", "\t", "|"):
        counts = [len(next(csv.reader([line], delimiter=candidate))) for line in lines]
        if not counts or counts[0] < 2:
            continue
        score = sum(1 for count in counts if count == counts[0]) * 1000 + counts[0]
        if score > best_score:
            best, best_score = candidate, score
    return best


def _percent_format(number_format: str | None) -> bool:
    """Whether an Excel number format shows a percentage ("0.0%", not a literal "%" in quotes)."""
    return bool(number_format) and "%" in _FORMAT_LITERALS.sub("", number_format or "")


def _read_xlsx(data: bytes, limits: Limits) -> tuple[list[list[Any]], dict[str, Any], set[int]]:
    """The rows of the first sheet with content, and the indexes of the columns whose numbers
    are mostly formatted as percentages (the cells hold fractions: 0.25 is shown as 25 %)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            unpacked = sum(item.file_size for item in archive.infolist())
    except zipfile.BadZipFile as exc:
        raise DatasetError("unsupported_format") from exc
    if unpacked > limits.max_unpacked_bytes:
        raise DatasetError("file_too_large", 413)
    with warnings.catch_warnings():
        # openpyxl warns about styles and extensions it does not read; they do not matter here.
        warnings.simplefilter("ignore")
        try:
            book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:  # openpyxl raises many kinds for broken files
            raise DatasetError("unreadable_file") from exc
        try:
            for sheet in book.worksheets:
                rows: list[list[Any]] = []
                numbers: Counter[int] = Counter()
                percents: Counter[int] = Counter()
                for cells in sheet.iter_rows():
                    values: list[Any] = []
                    for index, cell in enumerate(cells):
                        value = cell.value
                        values.append(value)
                        if _is_native_number(value):
                            numbers[index] += 1
                            if _percent_format(getattr(cell, "number_format", None)):
                                percents[index] += 1
                    rows.append(values)
                    if len(rows) > limits.max_rows + 50:
                        raise DatasetError("too_many_rows", 413)
                if any(_present(v) for row in rows for v in row):
                    info = {"format": "xlsx", "sheet": sheet.title, "sheets": len(book.sheetnames)}
                    percent = {i for i, n in percents.items() if n * 2 > numbers[i]}
                    return rows, info, percent
        finally:
            book.close()
    raise DatasetError("file_empty")


# --- Building the dataset -----------------------------------------------------------------


def _present(value: Any) -> bool:
    return value is not None and not (isinstance(value, str) and not value.strip())


def _filled(row: list[Any]) -> int:
    return sum(1 for value in row if _present(value))


def _build(
    raw: list[list[Any]],
    info: dict[str, Any],
    limits: Limits,
    hint: str,
    locale: str,
    percent: set[int],
) -> Dataset:
    # Line numbers as in the file (1-based), blank lines left out.
    lines = [(number, row) for number, row in enumerate(raw, start=1) if _filled(row)]
    if not lines:
        raise DatasetError("file_empty")
    width = max(len(row) for _, row in lines)
    while width > 0 and not any(len(row) >= width and _present(row[width - 1]) for _, row in lines):
        width -= 1
    if width > limits.max_columns:
        raise DatasetError("too_many_columns")
    content = [row for _, row in lines]
    start = _header_index(content)
    end = _table_end(content, start)
    header, body = content[start], content[start + 1 : end]
    if not body:
        raise DatasetError("no_rows")
    if len(body) > limits.max_rows:
        raise DatasetError("too_many_rows", 413)

    info = {**info, "header_row": lines[start][0]}
    if start:
        info["skipped_above"] = start
    if end < len(content):
        labels = [_text(next(v for v in row if _present(v)), 40) for row in content[end:]]
        info["dropped_below"] = len(labels)
        info["dropped_labels"] = ", ".join(labels)[:300]

    names = _names(header, width, locale)
    rows: list[list[Cell]] = [[None] * width for _ in body]
    columns: list[dict[str, Any]] = []
    for index, name in enumerate(names):
        cells = [row[index] if index < len(row) else None for row in body]
        kind, values, fmt = _infer(cells, hint, limits.max_cell_chars)
        if kind == "number" and index in percent:
            fmt = "percent"
        for row, value in zip(rows, values, strict=True):
            row[index] = value
        columns.append(column_info(name, kind, values, fmt))
    return Dataset(columns=columns, rows=rows, info=info)


def _header_index(lines: list[list[Any]]) -> int:
    """The line with the column names: the first one that fills at least half of the table.

    A title, a date or a remark above the table fills one or two cells; a header fills about as
    many as the rows below it.
    """
    counts = [_filled(row) for row in lines[: HEADER_SCAN + 40]]
    need = max(2, math.ceil(max(counts) / 2))
    for index, count in enumerate(counts[:HEADER_SCAN]):
        if count >= need:
            return index
    return 0


def _table_end(lines: list[list[Any]], start: int) -> int:
    """The end of the data rows: total lines ("Gesamt", "Summe", "Ø …") and note lines (one
    text cell in a wider table) at the end are no data, and a total would count twice."""
    wide = max(_filled(row) for row in lines[start:]) >= 3
    end = len(lines)
    while end > start + 2:  # at least one data row stays
        row = lines[end - 1]
        first = next((v for v in row if _present(v)), None)
        if not isinstance(first, str):
            break
        total = _TOTAL_LINE.match(first.strip()) is not None
        note = wide and _filled(row) == 1
        if not (total or note):
            break
        end -= 1
    return end


def _names(header: list[Any], width: int, locale: str) -> list[str]:
    word = "Column" if locale.startswith("en") else "Spalte"
    names: list[str] = []
    seen: Counter[str] = Counter()
    for index in range(width):
        value = header[index] if index < len(header) else None
        name = _text(value, 100).strip() if _present(value) else f"{word} {index + 1}"
        seen[name] += 1
        if seen[name] > 1:
            name = f"{name} ({seen[name]})"
        names.append(name)
    return names


def _infer(cells: list[Any], hint: str, max_chars: int) -> tuple[str, list[Cell], str | None]:
    """The type of a column, its cells, and its display format ("percent" or None)."""
    cleaned = [cell.strip() if isinstance(cell, str) else cell for cell in cells]
    present = [cell for cell in cleaned if _present(cell)]
    if not present:
        return "text", [None] * len(cells), None

    # In number and date columns, dashes and error values are empty cells.
    values = [cell for cell in present if not _placeholder(cell)]
    if values:
        # "51,2 %" as text, as CSV files from Excel carry percentages: stored as 0.512.
        if all(isinstance(cell, str) and cell.endswith("%") for cell in values):
            style = _number_style([_without_percent(cell) for cell in values], hint)
            if style is not None:
                return (
                    "number",
                    [_percent_value(cell, style) if _value(cell) else None for cell in cleaned],
                    "percent",
                )

        style = _number_style(values, hint)
        if style is not None:
            return (
                "number",
                [_to_number(cell, style) if _value(cell) else None for cell in cleaned],
                None,
            )

        dates = [_to_date(cell) for cell in values]
        if all(d is not None for d in dates):
            with_time = any(isinstance(d, datetime) and d.time() != time() for d in dates)
            return (
                "date",
                [_iso(_to_date(cell), with_time) if _value(cell) else None for cell in cleaned],
                None,
            )

    return "text", [_text(cell, max_chars) if _present(cell) else None for cell in cleaned], None


def _without_percent(text: str) -> str:
    return text[:-1].rstrip()


def _percent_value(cell: Any, style: str) -> int | float | None:
    number = _parse_number(_without_percent(str(cell)), style)
    return None if number is None else _tidy(round(number / 100, 12))


def _placeholder(cell: Any) -> bool:
    return isinstance(cell, str) and cell.strip().casefold() in _PLACEHOLDERS


def _value(cell: Any) -> bool:
    return _present(cell) and not _placeholder(cell)


# --- Numbers ------------------------------------------------------------------------------

_NUMBER = {
    "de": re.compile(r"^[+-]?(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?$"),
    "en": re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?$"),
}
_CURRENCY = re.compile(r"^(?:€|EUR|\$|USD|CHF)\s*|\s*(?:€|EUR|\$|USD|CHF)$")


def _is_native_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _parse_number(text: str, style: str) -> int | float | None:
    value = _CURRENCY.sub("", text.replace("\u00a0", " ").strip()).replace(" ", "")
    if not _NUMBER[style].match(value):
        return None
    if style == "de":
        value = value.replace(".", "").replace(",", ".")
    else:
        value = value.replace(",", "")
    return _tidy(float(value))


def _tidy(value: float) -> int | float | None:
    if not math.isfinite(value):
        return None
    if value.is_integer() and abs(value) < 2**53:
        return int(value)
    return value


def _number_style(present: list[Any], hint: str) -> str | None:
    texts = [cell for cell in present if not _is_native_number(cell)]
    if any(not isinstance(cell, str) for cell in texts):
        return None  # dates, booleans or times among the cells
    if not texts:
        return hint
    fits = {s: all(_parse_number(t, s) is not None for t in texts) for s in ("de", "en")}
    if fits["de"] and fits["en"]:
        return hint
    if fits["de"]:
        return "de"
    if fits["en"]:
        return "en"
    return None


def _to_number(cell: Any, style: str) -> int | float | None:
    if _is_native_number(cell):
        return _tidy(float(cell))
    return _parse_number(str(cell), style)


# --- Dates --------------------------------------------------------------------------------

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$")
_GERMAN = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})(?: (\d{1,2}):(\d{2})(?::(\d{2}))?)?$")


def _to_date(cell: Any) -> date | datetime | None:
    if isinstance(cell, datetime):
        return cell
    if isinstance(cell, date):
        return cell
    if not isinstance(cell, str):
        return None
    try:
        if _ISO.match(cell):
            return datetime.fromisoformat(cell) if len(cell) > 10 else date.fromisoformat(cell)
        match = _GERMAN.match(cell)
        if match:
            day, month, year, hour, minute, second = match.groups()
            if hour is None:
                return date(int(year), int(month), int(day))
            return datetime(
                int(year), int(month), int(day), int(hour), int(minute), int(second or 0)
            )
    except ValueError:
        return None
    return None


def _iso(value: date | datetime | None, with_time: bool) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M") if with_time else value.date().isoformat()
    return value.isoformat()


# --- Text ---------------------------------------------------------------------------------


def _text(value: Any, max_chars: int) -> str:
    if isinstance(value, datetime):
        text = (
            value.strftime("%Y-%m-%d %H:%M") if value.time() != time() else value.date().isoformat()
        )
    elif isinstance(value, date | time):
        text = value.isoformat()
    elif isinstance(value, float):
        tidy = _tidy(value)
        text = str(tidy) if tidy is not None else ""
    else:
        text = str(value)
    return text[:max_chars]


# --- Column facts -------------------------------------------------------------------------


def cell_key(value: Cell) -> str:
    """The text a cell is grouped and filtered by; empty cells share the key ""."""
    if value is None:
        return ""
    return str(value)


def sort_value(kind: str, value: Cell) -> tuple[int, Any]:
    """Orders cells of one column; empty cells last."""
    if value is None:
        return (1, 0)
    if kind == "number" and _is_native_number(value):
        return (0, value)
    return (0, str(value).casefold())


def column_info(name: str, kind: str, values: list[Cell], fmt: str | None = None) -> dict[str, Any]:
    present = [v for v in values if v is not None]
    keys = Counter(cell_key(v) for v in present)
    info: dict[str, Any] = {
        "name": name,
        "type": kind,
        # "percent": the cells hold fractions that are shown as percentages (0.25 = 25 %).
        "format": fmt,
        "count": len(present),
        "empty": len(values) - len(present),
        "distinct": len(keys),
        "integer": False,
        "sum": None,
        "mean": None,
        "min": None,
        "max": None,
        "categories": None,
        "top": None,
    }
    if kind == "number" and present:
        numbers = [float(v) for v in present if _is_native_number(v)]
        info["integer"] = all(isinstance(v, int) for v in present)
        info["sum"] = _tidy(math.fsum(numbers))
        info["mean"] = math.fsum(numbers) / len(numbers)
        info["min"] = _tidy(min(numbers))
        info["max"] = _tidy(max(numbers))
    elif kind == "date" and present:
        info["min"] = min(str(v) for v in present)
        info["max"] = max(str(v) for v in present)
    if len(keys) <= CATEGORY_LIMIT:
        by_value = {cell_key(v): v for v in present}
        info["categories"] = sorted(keys, key=lambda k: sort_value(kind, by_value[k]))
    if kind == "text":
        info["top"] = [[key, count] for key, count in keys.most_common(TOP_VALUES)]
    return info
