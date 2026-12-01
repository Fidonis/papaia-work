import type { Agg, ChartKind, ColumnInfo, ColumnType, FilterSpec, ViewSpec } from "../../api/types";
import type { Locale, MessageKey } from "../../i18n";

type T = (key: MessageKey, params?: Record<string, string>) => string;

const formats = new Map<string, Intl.NumberFormat>();

function numberFormat(locale: Locale, options: Intl.NumberFormatOptions): Intl.NumberFormat {
  const key = locale + JSON.stringify(options);
  let format = formats.get(key);
  if (!format) {
    format = new Intl.NumberFormat(locale, options);
    formats.set(key, format);
  }
  return format;
}

/** How the values of a measure are shown: shares as percentages, everything else as numbers. */
export type ValueFormat = "percent" | null | undefined;

export function formatNumber(
  locale: Locale,
  value: number | null | undefined,
  format?: ValueFormat,
): string {
  if (value === null || value === undefined) return "–";
  if (format === "percent") {
    return numberFormat(locale, { style: "percent", maximumFractionDigits: 1 }).format(value);
  }
  const digits = Math.abs(value) >= 100 ? 0 : 2;
  return numberFormat(locale, { maximumFractionDigits: digits }).format(value);
}

/** Axis ticks: full numbers under 10,000, compact above; shares as percentages. */
export function formatTick(
  locale: Locale,
  value: number,
  compact: boolean,
  format?: ValueFormat,
): string {
  if (format === "percent") {
    return numberFormat(locale, { style: "percent", maximumFractionDigits: 1 }).format(value);
  }
  return compact
    ? numberFormat(locale, { notation: "compact", maximumFractionDigits: 1 }).format(value)
    : numberFormat(locale, { maximumFractionDigits: 2 }).format(value);
}

/** The format of the figures a view shows: percent for a share, unless rows are counted. */
export function measureFormat(columns: ColumnInfo[], view: Pick<ViewSpec, "measure" | "agg">): ValueFormat {
  if (!view.measure || view.agg === "count") return null;
  return columns.find((c) => c.name === view.measure)?.format ?? null;
}

export function formatChange(locale: Locale, change: number | null): string {
  if (change === null) return "–";
  return numberFormat(locale, {
    style: "percent",
    maximumFractionDigits: 1,
    signDisplay: "exceptZero",
  }).format(change);
}

export function formatBytes(locale: Locale, bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${numberFormat(locale, { maximumFractionDigits: 0 }).format(kb)} KB`;
  return `${numberFormat(locale, { maximumFractionDigits: 1 }).format(kb / 1024)} MB`;
}

export function formatDateTime(locale: Locale, iso: string): string {
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(
    new Date(iso),
  );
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
export function formatKey(locale: Locale, key: string, kind: KeyKind | null | undefined): string {
  if (kind !== "date" && kind !== "month") return key;
  const match = ISO_DATE.exec(key);
  if (!match) return key;
  const [, y, m, d, hh, mm] = match;
  const date = new Date(Number(y), Number(m) - 1, Number(d), Number(hh ?? 0), Number(mm ?? 0));
  if (kind === "month" && hh === undefined) {
    return new Intl.DateTimeFormat(locale, { month: "short", year: "numeric" }).format(date);
  }
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "medium",
    ...(hh !== undefined ? { timeStyle: "short" } : {}),
  }).format(date);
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
