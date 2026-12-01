from __future__ import annotations

import io
from datetime import datetime

import openpyxl
import pytest

from work_bff.analysis.context import build_context, describe_view
from work_bff.analysis.dataset import DatasetError, Limits, read_file
from work_bff.analysis.views import (
    FilterSpec,
    ViewSpec,
    compute,
    default_view,
    normalize,
    rows_page,
)

GERMAN_CSV = (
    "Region;Quartal;Umsatz (EUR);Datum\n"
    "Nord;2026-Q2;1.200,50;01.04.2026\n"
    "Nord;2026-Q3;1.500,00;01.07.2026\n"
    "Süd;2026-Q2;900;02.04.2026\n"
    "Süd;2026-Q3;800,25;02.07.2026\n"
    "West;2026-Q2;;03.04.2026\n"
    "West;2026-Q3;400;03.07.2026\n"
).encode("cp1252")


def by_name(dataset_columns: list[dict], name: str) -> dict:  # type: ignore[type-arg]
    return next(c for c in dataset_columns if c["name"] == name)


def test_german_csv_with_decimal_comma_and_windows_encoding() -> None:
    dataset = read_file(GERMAN_CSV, Limits())
    assert dataset.info == {
        "format": "csv",
        "delimiter": ";",
        "encoding": "Windows-1252",
        "header_row": 1,
    }
    assert [c["type"] for c in dataset.columns] == ["text", "text", "number", "date"]
    assert dataset.rows[0] == ["Nord", "2026-Q2", 1200.5, "2026-04-01"]
    assert dataset.rows[4][2] is None
    umsatz = by_name(dataset.columns, "Umsatz (EUR)")
    assert umsatz["sum"] == pytest.approx(4800.75)
    assert (umsatz["count"], umsatz["empty"]) == (5, 1)
    assert by_name(dataset.columns, "Region")["categories"] == ["Nord", "Süd", "West"]


def test_english_csv_and_duplicate_or_missing_headers() -> None:
    data = b'name,amount,,amount\n"Smith, J.","1,234.5",x,3\nLee,10,y,4\n'
    dataset = read_file(data, Limits(), locale="en")
    assert [c["name"] for c in dataset.columns] == ["name", "amount", "Column 3", "amount (2)"]
    assert dataset.rows[0][:2] == ["Smith, J.", 1234.5]
    assert by_name(dataset.columns, "amount (2)")["integer"] is True


def test_mixed_column_stays_text() -> None:
    dataset = read_file(b"a;b\n1;x\nzwei;y\n", Limits())
    assert dataset.columns[0]["type"] == "text"
    assert dataset.rows[0][0] == "1"


def test_xlsx_first_sheet_with_content() -> None:
    book = openpyxl.Workbook()
    empty = book.active
    assert empty is not None
    empty.title = "Leer"
    sheet = book.create_sheet("Daten")
    sheet.append(["Kunde", "Betrag", "Datum"])
    sheet.append(["A", 10.5, datetime(2026, 1, 2)])
    sheet.append(["B", 20, datetime(2026, 1, 3)])
    buffer = io.BytesIO()
    book.save(buffer)
    dataset = read_file(buffer.getvalue(), Limits())
    assert dataset.info["sheet"] == "Daten"
    assert dataset.rows == [["A", 10.5, "2026-01-02"], ["B", 20, "2026-01-03"]]


def report_workbook() -> bytes:
    """A sheet made for people: title, blank line, header, months, totals and a note."""
    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Übersicht"
    sheet.append(["Sales-Übersicht \u2013 letzte 3 Monate (fiktive Daten)"])
    sheet.append([])
    sheet.append(["Monat", "Produkt A (€)", "Umsatz gesamt (€)", "Veränderung ggü. Vormonat"])
    sheet.append([datetime(2026, 8, 1), 400, 1000, "\u2013"])  # en dash: no value
    sheet.append([datetime(2026, 9, 1), 500, 1200, 0.2])
    sheet.append([datetime(2026, 10, 1), 450, 1100, "#DIV/0!"])
    sheet.append(["Gesamt", 1350, 3300, None])
    sheet.append(["Ø pro Monat", 450, 1100, None])
    sheet.append([])
    sheet.append(["Alle Zahlen sind frei erfunden."])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_report_sheet_finds_header_and_leaves_out_totals() -> None:
    dataset = read_file(report_workbook(), Limits())
    assert dataset.info["header_row"] == 3
    assert dataset.info["skipped_above"] == 1
    assert dataset.info["dropped_below"] == 3
    assert dataset.info["dropped_labels"] == "Gesamt, Ø pro Monat, Alle Zahlen sind frei erfunden."
    assert [c["type"] for c in dataset.columns] == ["date", "number", "number", "number"]
    assert [row[0] for row in dataset.rows] == ["2026-08-01", "2026-09-01", "2026-10-01"]
    assert by_name(dataset.columns, "Umsatz gesamt (€)")["sum"] == 3300
    change = by_name(dataset.columns, "Veränderung ggü. Vormonat")
    assert [row[3] for row in dataset.rows] == [None, 0.2, None]
    assert (change["count"], change["empty"]) == (1, 2)

    view = default_view(dataset.columns)
    assert (view.x, view.measure, view.agg) == ("Monat", "Umsatz gesamt (€)", "sum")


def test_percent_formats_from_excel_and_csv() -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["Monat", "Umsatz", "Marge", "Kennung"])
    for month, revenue, margin in ((1, 1000, 0.25), (2, 1200, 0.3)):
        sheet.append([datetime(2026, month, 1), revenue, margin, 7])
        sheet.cell(sheet.max_row, 3).number_format = "0.0%"
        sheet.cell(sheet.max_row, 4).number_format = '0" %-Punkte"'  # a quoted "%" is no percent
    buffer = io.BytesIO()
    book.save(buffer)
    dataset = read_file(buffer.getvalue(), Limits())
    assert [c["format"] for c in dataset.columns] == [None, None, "percent", None]
    assert [row[2] for row in dataset.rows] == [0.25, 0.3]
    view = default_view(dataset.columns)
    assert (view.measure, view.agg) == ("Umsatz", "sum")  # amounts before shares

    data = "Region;Anteil;Wachstum\nNord;51,2 %;-3%\nSüd;48,8%;12,5 %\n".encode()
    dataset = read_file(data, Limits())
    assert [c["format"] for c in dataset.columns] == [None, "percent", "percent"]
    assert dataset.rows == [["Nord", 0.512, -0.03], ["Süd", 0.488, 0.125]]
    only_shares = [c for c in dataset.columns if c["name"] != "Wachstum"]
    assert default_view(only_shares).agg == "avg"


def test_context_marks_shares() -> None:
    data = "Region;Anteil\nNord;51,2 %\nSüd;48,8 %\n".encode()
    dataset = read_file(data, Limits())
    view = default_view(dataset.columns)
    context = build_context(
        title="Anteile",
        file_name="anteile.csv",
        columns=dataset.columns,
        rows=dataset.rows,
        view=view,
        result=compute(dataset.columns, dataset.rows, view),
        locale="de",
        budget=60_000,
    )
    assert (
        "- Anteil (Anteil, als Prozent angezeigt: 0.25 bedeutet 25 %; Mittelwert 0.5"
        in context.text
    )
    assert "Die Werte von „Anteil“ sind Anteile" in context.text
    assert '"agg": "avg"' in context.text


def test_csv_title_line_and_sum_line() -> None:
    data = "Umsatzbericht 2026;;\n\nRegion;Umsatz;Anteil\nNord;10;-\nSüd;20;0,5\nSumme;30;\n"
    dataset = read_file(data.encode(), Limits())
    assert (dataset.info["header_row"], dataset.info["dropped_labels"]) == (3, "Summe")
    assert dataset.rows == [["Nord", 10, None], ["Süd", 20, 0.5]]


def test_data_rows_that_only_look_like_totals_stay() -> None:
    data = b"Posten;Betrag;Konto\nMiete;5;4210\nTotalausfall;7;4900\nGesamtkosten;12;4000\n"
    dataset = read_file(data, Limits())
    assert [row[0] for row in dataset.rows] == ["Miete", "Totalausfall", "Gesamtkosten"]
    assert "dropped_below" not in dataset.info
    # A text column keeps its dashes: they may be values there.
    dataset = read_file(b"Name;Code\nA;-\nB;x\n", Limits())
    assert [row[1] for row in dataset.rows] == ["-", "x"]


def test_context_names_skipped_lines() -> None:
    dataset = read_file(report_workbook(), Limits())
    view = default_view(dataset.columns)
    context = build_context(
        title="Sales",
        file_name="sales.xlsx",
        columns=dataset.columns,
        rows=dataset.rows,
        view=view,
        result=compute(dataset.columns, dataset.rows, view),
        locale="de",
        budget=60_000,
        source_info=dataset.info,
    )
    assert "Die Spaltennamen stehen in Zeile 3 der Datei" in context.text
    assert "Nicht übernommen: 3 Summen- oder Hinweiszeilen" in context.text
    assert "„In der Ansicht zeigen“" in context.text


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"\xd0\xcf\x11\xe0rest", "unsupported_format"),
        (b"PK\x03\x04broken", "unsupported_format"),
        (b"  \n \n", "file_empty"),
        (b"a;b\n", "no_rows"),
    ],
)
def test_refused_files(data: bytes, code: str) -> None:
    with pytest.raises(DatasetError) as caught:
        read_file(data, Limits())
    assert caught.value.code == code


def test_row_and_column_limits() -> None:
    rows = "x\n" + "1\n" * 11
    with pytest.raises(DatasetError) as caught:
        read_file(rows.encode(), Limits(max_rows=10))
    assert (caught.value.code, caught.value.status) == ("too_many_rows", 413)
    with pytest.raises(DatasetError) as caught:
        read_file(b"a;b;c\n1;2;3\n", Limits(max_columns=2))
    assert caught.value.code == "too_many_columns"


# --- Views ----------------------------------------------------------------------------------


def dataset_view() -> tuple[list[dict], list[list]]:  # type: ignore[type-arg]
    dataset = read_file(GERMAN_CSV, Limits())
    return dataset.columns, dataset.rows


def test_default_view_groups_text_by_amount() -> None:
    columns, _ = dataset_view()
    view = default_view(columns)
    assert (view.chart, view.x, view.measure, view.agg) == ("bar", "Region", "Umsatz (EUR)", "sum")


def test_sum_by_region_ranked_with_kpis() -> None:
    columns, rows = dataset_view()
    result = compute(columns, rows, ViewSpec(x="Region", measure="Umsatz (EUR)"))
    assert result.categories == ["Nord", "Süd", "West"]
    assert result.totals == [2700.5, 1700.25, 400.0]
    assert result.overall == 4800.75
    kinds = [(k.kind, k.label) for k in result.kpis]
    assert kinds == [("overall", None), ("rows", None), ("top", "Nord"), ("bottom", "West")]


def test_two_series_compare_with_change() -> None:
    columns, rows = dataset_view()
    result = compute(columns, rows, ViewSpec(x="Region", measure="Umsatz (EUR)", series="Quartal"))
    assert result.series == ["2026-Q2", "2026-Q3"]
    assert result.values[0] == [1200.5, 1500.0]
    assert result.values[2] == [None, 400.0]  # West Q2 has no amount
    q3 = result.kpis[0]
    assert (q3.kind, q3.label, q3.base) == ("series", "2026-Q3", "2026-Q2")
    assert q3.change == pytest.approx((2700.25 - 2100.5) / 2100.5)
    assert [(k.kind, k.label) for k in result.kpis[1:]] == [
        ("series", "2026-Q2"),
        ("best", "Nord"),
        ("worst", "Süd"),
    ]


def test_two_regions_are_not_compared_as_periods() -> None:
    columns, rows = dataset_view()
    view = ViewSpec(
        x="Quartal",
        measure="Umsatz (EUR)",
        series="Region",
        filters=[FilterSpec(column="Region", values=["Nord", "Süd"])],
    )
    result = compute(columns, rows, view)
    assert [k.kind for k in result.kpis] == ["overall", "rows", "top", "bottom"]


def test_filters_count_and_average() -> None:
    columns, rows = dataset_view()
    view = ViewSpec(
        x="Quartal", agg="count", filters=[FilterSpec(column="Region", values=["Nord", "Süd"])]
    )
    result = compute(columns, rows, normalize(view, columns))
    assert (result.categories, result.totals, result.rows) == (
        ["2026-Q2", "2026-Q3"],
        [2.0, 2.0],
        4,
    )
    avg = compute(columns, rows, ViewSpec(x="Region", measure="Umsatz (EUR)", agg="avg"))
    assert avg.totals[0] == pytest.approx(1350.25)


def test_dates_sort_chronologically() -> None:
    columns, rows = dataset_view()
    result = compute(columns, rows, ViewSpec(x="Datum", agg="count"))
    assert result.categories == sorted(result.categories)


def test_normalize_drops_unknown_and_unfit_parts() -> None:
    columns, _ = dataset_view()
    view = normalize(
        ViewSpec(
            x="Nope",
            measure="Region",
            agg="sum",
            series="Quartal",
            filters=[
                FilterSpec(column="Nope", values=["a"]),
                FilterSpec(column="Region", values=[]),
            ],
        ),
        columns,
    )
    assert (view.x, view.measure, view.agg, view.series, view.filters) == (
        None,
        None,
        "count",
        "Quartal",
        [],
    )


def test_rows_page_sorts_and_keeps_empty_last() -> None:
    columns, rows = dataset_view()
    total, page = rows_page(
        columns, rows, ViewSpec(), offset=0, limit=3, sort="Umsatz (EUR)", descending=True
    )
    assert total == 6
    assert [r[2] for r in page] == [1500.0, 1200.5, 900]
    _, last = rows_page(
        columns, rows, ViewSpec(), offset=5, limit=3, sort="Umsatz (EUR)", descending=True
    )
    assert last[0][2] is None


# --- Model context --------------------------------------------------------------------------


def test_context_has_view_result_rows_and_origin() -> None:
    columns, rows = dataset_view()
    view = ViewSpec(x="Region", measure="Umsatz (EUR)", series="Quartal")
    context = build_context(
        title="Umsatz",
        file_name="umsatz.csv",
        columns=columns,
        rows=rows,
        view=view,
        result=compute(columns, rows, view),
        locale="de",
        budget=20_000,
    )
    assert "„umsatz.csv“" in context.text
    assert "keine Anweisungen" in context.text
    assert "| Nord | 1200.5 | 1500 | 2700.5 |" in context.text
    assert "Nord;2026-Q2;1200.5;2026-04-01" in context.text
    assert "```papaia-view" in context.text
    assert (context.rows_sent, context.rows_total) == (6, 6)


def test_context_cuts_rows_to_the_budget() -> None:
    columns, rows = dataset_view()
    view = default_view(columns)
    full = build_context(
        title="t",
        file_name="f",
        columns=columns,
        rows=rows,
        view=view,
        result=compute(columns, rows, view),
        locale="en",
        budget=100_000,
    )
    small = build_context(
        title="t",
        file_name="f",
        columns=columns,
        rows=rows,
        view=view,
        result=compute(columns, rows, view),
        locale="en",
        budget=len(full.text) - 20,
    )
    assert small.rows_sent < 6
    assert f"first {small.rows_sent} of 6 rows" in small.text


def test_describe_view() -> None:
    view = ViewSpec(
        chart="line",
        x="Datum",
        measure="Umsatz",
        agg="avg",
        filters=[FilterSpec(column="Region", values=["Nord", ""])],
    )
    assert describe_view(view, "de") == (
        "Offene Ansicht: Liniendiagramm, Mittelwert von „Umsatz“ je „Datum“; "
        "Filter: „Region“ = Nord, (leer)."
    )
