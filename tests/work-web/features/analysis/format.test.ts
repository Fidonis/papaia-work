import type { ColumnInfo, ViewSpec } from "@/api/types";
import { makeFormats } from "@/frame/formats";
import { translate } from "@/i18n";
import {
  describeView,
  formatKey,
  formatNumber,
  formatTick,
  keyKind,
  measureFormat,
  niceTicks,
  parseViewSuggestion,
  sameView,
} from "@/features/analysis/format";

const de = makeFormats("de", "Europe/Berlin", (key, params) => translate("de", key, params));
const en = makeFormats("en", "Europe/Berlin", (key, params) => translate("en", key, params));

function column(name: string, type: ColumnInfo["type"]): ColumnInfo {
  return {
    name,
    type,
    count: 4,
    empty: 0,
    distinct: 2,
    integer: false,
    sum: null,
    mean: null,
    min: null,
    max: null,
    categories: type === "number" ? null : ["a", "b"],
    top: null,
  };
}

const columns = [column("Region", "text"), column("Quartal", "text"), column("Umsatz", "number")];

describe("niceTicks", () => {
  it("covers the range with clean steps from zero", () => {
    expect(niceTicks(0, 2700)).toEqual([0, 1000, 2000, 3000]);
    expect(niceTicks(-40, 90)).toEqual([-50, 0, 50, 100]);
    expect(niceTicks(0, 480)).toEqual([0, 100, 200, 300, 400, 500]);
    expect(niceTicks(0, 0)).toEqual([0, 0.2, 0.4, 0.6, 0.8, 1]);
  });
});

describe("parseViewSuggestion", () => {
  it("takes known columns and settings only", () => {
    const view = parseViewSuggestion(
      JSON.stringify({
        chart: "line",
        x: "Region",
        measure: "Umsatz",
        agg: "avg",
        series: "Quartal",
        filters: [{ column: "Region", values: ["a", 1] }, { column: "Nope", values: ["x"] }],
        script: "alert(1)",
      }),
      columns,
    );
    expect(view).toEqual({
      chart: "line",
      x: "Region",
      measure: "Umsatz",
      agg: "avg",
      series: "Quartal",
      filters: [{ column: "Region", values: ["a", "1"] }],
    });
  });

  it("accepts the short filter form", () => {
    const view = parseViewSuggestion(
      '{"chart": "table", "x": "Quartal", "measure": "Umsatz", "filters": {"Region": "a", "Nope": "x"}}',
      columns,
    );
    expect(view?.filters).toEqual([{ column: "Region", values: ["a"] }]);
    expect(view?.agg).toBe("sum");
  });

  it("refuses broken or unfitting suggestions", () => {
    expect(parseViewSuggestion("{not json", columns)).toBeNull();
    expect(parseViewSuggestion('{"x": "Nope"}', columns)).toBeNull();
    expect(parseViewSuggestion("[1, 2]", columns)).toBeNull();
  });

  it("counts rows when the measure is not a number column", () => {
    const view = parseViewSuggestion('{"x": "Region", "measure": "Quartal", "agg": "sum"}', columns);
    expect(view).toMatchObject({ measure: null, agg: "count", chart: "bar" });
  });
});

describe("view helpers", () => {
  const view: ViewSpec = {
    chart: "bar",
    x: "Region",
    measure: "Umsatz",
    agg: "sum",
    series: null,
    filters: [{ column: "Quartal", values: ["Q3", "Q2"] }],
  };

  it("compares views regardless of filter order", () => {
    expect(sameView(view, { ...view, filters: [{ column: "Quartal", values: ["Q2", "Q3"] }] })).toBe(true);
    expect(sameView(view, { ...view, chart: "line" })).toBe(false);
  });

  it("describes a view in words", () => {
    const t = (key: Parameters<typeof translate>[1], params?: Record<string, string>) =>
      translate("de", key, params);
    expect(describeView(t, view)).toBe("Summe Umsatz je „Region“, Filter: Quartal = Q3, Q2");
  });
});

describe("date keys", () => {
  const months = { ...column("Monat", "date"), categories: ["2025-11-01", "2025-12-01", "2026-01-01"] };
  const days = { ...column("Datum", "date"), categories: ["2026-01-01", "2026-01-02"] };

  it("shows dates that are all the first of a month as months", () => {
    expect(keyKind(months)).toBe("month");
    expect(keyKind(days)).toBe("date");
    expect(keyKind(column("Region", "text"))).toBe("text");
    expect(keyKind(null)).toBeNull();
    expect(formatKey(de, "2025-11-01", "month")).toBe("11.2025");
    expect(formatKey(en, "2025-11-01", "month")).toBe("Nov 2025");
    expect(formatKey(de, "2026-01-02", "date")).toBe("02.01.2026");
    expect(formatKey(en, "2026-01-02", "date")).toBe("2 Jan 2026");
    expect(formatKey(de, "2026-01-02 09:30", "date")).toBe("02.01.2026, 09:30");
    expect(formatKey(de, "Gesamt", "month")).toBe("Gesamt");
  });
});

describe("shares", () => {
  const margin: ColumnInfo = { ...column("Marge", "number"), format: "percent" };

  it("shows shares as percentages and counts as numbers", () => {
    expect(formatNumber(de, 0.5111, "percent")).toBe("51,1 %");
    expect(formatNumber(en, 0.5111, "percent")).toBe("51.1%");
    expect(formatTick(de, 0.2, false, "percent")).toBe("20 %");
    expect(formatNumber(de, 0.5111)).toBe("0,51");
    expect(measureFormat([margin], { measure: "Marge", agg: "avg" })).toBe("percent");
    expect(measureFormat([margin], { measure: null, agg: "count" })).toBeNull();
    expect(measureFormat(columns, { measure: "Umsatz", agg: "sum" })).toBeNull();
  });
});
