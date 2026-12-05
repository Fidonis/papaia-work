// The figures, keys and views of an analysis as a person reads them. Numbers and dates go
// through the kit's formats (frame/formats.tsx, pattern 9) in the person's language.

import { LANGUAGE_FORMATS } from "@papaia/kit";

import type { Agg, ChartKind, ColumnInfo, ColumnType, FilterSpec, ViewSpec } from "../../api/types";
import { calendarDateText, monthText, type Formats } from "../../frame/formats";
import type { MessageKey } from "../../i18n";

type T = (key: MessageKey, params?: Record<string, string>) => string;

/** What the number formats of this module need: the kit's formats of the person. */
export type NumberFormats = Pick<Formats, "lang" | "number" | "decimal" | "percent" | "compact">;

/** How the values of a measure are shown: shares as percentages, everything else as numbers. */
export type ValueFormat = "percent" | null | undefined;

export function formatNumber(f: NumberFormats, value: number | null | undefined, format?: ValueFormat): string {
  if (value === null || value === undefined) return "–";
  if (format === "percent") return f.percent(value, 1);
  // Large values whole, small ones with up to two places.
  return f.decimal(value, Math.abs(value) >= 100 ? 0 : 2);
}

/** Axis ticks: full numbers under 10,000, shortened above; shares as percentages. */
export function formatTick(f: NumberFormats, value: number, compact: boolean, format?: ValueFormat): string {
  if (format === "percent") return f.percent(value, 1);
  return compact ? f.compact(value) : f.decimal(value, 2);
}

/** The format of the figures a view shows: percent for a share, unless rows are counted. */
export function measureFormat(columns: ColumnInfo[], view: Pick<ViewSpec, "measure" | "agg">): ValueFormat {
  if (!view.measure || view.agg === "count") return null;
  return columns.find((c) => c.name === view.measure)?.format ?? null;
}

/** A change against the base as a signed percentage ("+12,5 %"). */
export function formatChange(f: NumberFormats, change: number | null): string {
  if (change === null) return "–";
  return f.percent(change, 1, true);
}

/** Clean axis steps (1, 2, 5 × 10^n) covering min..max, always including 0. */
export function niceTicks(min: number, max: number, count = 5): number[] {
  let low = Math.min(0, min);
  let high = Math.max(0, max);
  if (low === high) high = low + 1;
  const raw = (high - low) / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * power).find((s) => raw <= s) ?? 10 * power;
  low = Math.floor(low / step) * step;
  high = Math.ceil(high / step) * step;
  const ticks: number[] = [];
  for (let v = low; v <= high + step / 2; v += step) ticks.push(Number(v.toPrecision(12)));
  return ticks;
}

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})(?: (\d{2}):(\d{2}))?$/;
const FIRST_OF_MONTH = /^\d{4}-\d{2}-01$/;

/** How the keys of a column are shown: "month" for dates that are all the first of a month. */
export type KeyKind = ColumnType | "month";

export function keyKind(column: ColumnInfo | null | undefined): KeyKind | null {
  if (!column) return null;
  const keys = column.categories;
  if (column.type === "date" && keys?.length && keys.every((k) => FIRST_OF_MONTH.test(k))) {
    return "month";
  }
  return column.type;
}

/** A cell key for display: dates in the person's format, everything else as it is. */
export function formatKey(f: Pick<Formats, "lang">, key: string, kind: KeyKind | null | undefined): string {
  if (kind !== "date" && kind !== "month") return key;
  const match = ISO_DATE.exec(key);
  if (!match) return key;
  const [, y, m, d, hh, mm] = match;
  const year = Number(y);
  const month = Number(m);
  if (kind === "month" && hh === undefined) return monthText(f.lang, year, month);
  const date = calendarDateText(f.lang, year, month, Number(d));
  // A key with a time of day keeps it as written: it has no time zone.
  return hh === undefined ? date : `${date}${LANGUAGE_FORMATS[f.lang].date_time_separator}${hh}:${mm}`;
}

export function aggLabel(t: T, view: Pick<ViewSpec, "agg" | "measure">): string {
  if (!view.measure) return t("analysis.countRows");
  return `${t(`analysis.agg.${view.agg}` as MessageKey)} ${view.measure}`;
}

export function categoryLabel(t: T, key: string, hasX: boolean): string {
  if (key) return key;
  return hasX ? t("analysis.empty") : t("analysis.allRows");
}

export function describeView(t: T, view: ViewSpec): string {
  const agg = aggLabel(t, view);
  const parts = [
    view.x ? t("analysis.viewBy", { agg, x: view.x }) : t("analysis.viewAll", { agg }),
  ];
  if (view.series) parts.push(t("analysis.viewSplit", { series: view.series }));
  if (view.filters.length) {
    const filters = view.filters
      .map((f) => `${f.column} = ${f.values.map((v) => v || t("analysis.empty")).join(", ")}`)
      .join("; ");
    parts.push(t("analysis.viewFilters", { filters }));
  }
  return parts.join(", ");
}

const CHARTS: ChartKind[] = ["bar", "line", "table"];
const AGGS: Agg[] = ["sum", "avg", "count", "min", "max"];

/**
 * Reads a view the model suggested in a `papaia-view` block. Only known keys and columns of
 * this analysis are taken (closed catalogue, data not code); null when nothing fits.
 */
export function parseViewSuggestion(text: string, columns: ColumnInfo[]): ViewSpec | null {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    return null;
  }
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const input = raw as Record<string, unknown>;
  const byName = new Map(columns.map((c) => [c.name, c]));
  const column = (value: unknown) =>
    typeof value === "string" && byName.has(value) ? value : null;

  const x = column(input.x);
  const measureName = column(input.measure);
  const measure = measureName && byName.get(measureName)?.type === "number" ? measureName : null;
  const agg = AGGS.includes(input.agg as Agg) ? (input.agg as Agg) : measure ? "sum" : "count";
  const chart = CHARTS.includes(input.chart as ChartKind) ? (input.chart as ChartKind) : "bar";
  const seriesName = column(input.series);
  const series = seriesName && seriesName !== x ? seriesName : null;
  const filters: FilterSpec[] = [];
  const asValues = (value: unknown): string[] =>
    (Array.isArray(value) ? value : [value])
      .filter((v): v is string | number => typeof v === "string" || typeof v === "number")
      .map(String);
  const addFilter = (name: string | null, values: string[]) => {
    if (name && values.length && !filters.some((g) => g.column === name)) {
      filters.push({ column: name, values });
    }
  };
  if (Array.isArray(input.filters)) {
    // [{"column": "Region", "values": ["Nord"]}], also with "value" for a single value
    for (const item of input.filters) {
      if (!item || typeof item !== "object") continue;
      const f = item as Record<string, unknown>;
      addFilter(column(f.column), asValues(f.values ?? f.value));
    }
  } else if (input.filters && typeof input.filters === "object") {
    // Short form models like to write: {"Region": "Süd"} or {"Region": ["Nord", "Süd"]}
    for (const [name, value] of Object.entries(input.filters as Record<string, unknown>)) {
      addFilter(column(name), asValues(value));
    }
  }
  if (!x && !measure && !series && !filters.length) return null;
  return { chart, x, measure, agg: measure ? agg : "count", series, filters };
}

export function sameView(a: ViewSpec, b: ViewSpec): boolean {
  const norm = (v: ViewSpec) =>
    JSON.stringify({
      ...v,
      filters: [...v.filters]
        .map((f) => ({ column: f.column, values: [...f.values].sort() }))
        .sort((p, q) => p.column.localeCompare(q.column)),
    });
  return norm(a) === norm(b);
}
