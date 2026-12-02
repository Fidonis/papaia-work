import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { api } from "../../api/client";
import { keys } from "../../api/queries";
import type {
  Analysis,
  Agg,
  ChartKind,
  ColumnInfo,
  FilterSpec,
  Kpi,
  ModelContext,
  RowsPage,
  ViewSpec,
} from "../../api/types";
import { Button, Field, IconButton } from "../../frame/controls";
import { Icon, type SymbolName } from "../../frame/Icon";
import { useI18n, type MessageKey } from "../../i18n";
import { Chart, MAX_COLUMNS, MAX_ROWS } from "./Chart";
import {
  aggLabel,
  categoryLabel,
  describeView,
  formatKey,
  formatBytes,
  formatChange,
  formatDateTime,
  formatNumber,
  keyKind,
  measureFormat,
  type KeyKind,
  type ValueFormat,
} from "./format";

const PAGE = 50;
const SPLIT_MAX = 12;

interface Props {
  analysis: Analysis;
  /** The view as the person set it, possibly ahead of the result still being computed. */
  view: ViewSpec;
  pending: boolean;
  showQuery: boolean;
  onCloseQuery: () => void;
  onView: (view: ViewSpec) => void;
}

export function AnalysisCanvas({ analysis, view, pending, showQuery, onCloseQuery, onView }: Props) {
  const { t } = useI18n();
  const result = analysis.result;
  // Figures are labelled by the view they were computed for; only the chart kind, which needs
  // no new result, follows the controls at once.
  const shown: ViewSpec = { ...analysis.view, chart: view.chart };
  const xColumn = analysis.columns.find((c) => c.name === shown.x) ?? null;
  const seriesColumn = analysis.columns.find((c) => c.name === shown.series) ?? null;
  const types = { x: keyKind(xColumn), series: keyKind(seriesColumn) };
  const format = measureFormat(analysis.columns, shown);
  const chartLabel = describeView(t, shown);
  const capped = result.categories.length > (shown.chart === "line" ? MAX_COLUMNS : MAX_ROWS);

  return (
    <div className={pending ? "canvas-body pending" : "canvas-body"} aria-busy={pending}>
      {showQuery ? <Provenance analysis={analysis} view={analysis.view} onClose={onCloseQuery} /> : null}
      <ViewControls columns={analysis.columns} view={view} onView={onView} />
      <FilterRow columns={analysis.columns} view={view} onView={onView} />
      {result.rows === 0 ? (
        <p className="canvas-note">{t("analysis.noData")}</p>
      ) : (
        <>
          <div className="kpis">
            {result.kpis.map((kpi, i) => (
              <KpiTile key={`${kpi.kind}-${i}`} kpi={kpi} view={shown} types={types} format={format} />
            ))}
          </div>
          {shown.chart !== "table" ? (
            <div className="pk-card chart-card">
              <Chart
                result={result}
                view={shown}
                xType={types.x}
                seriesType={types.series}
                format={format}
                label={chartLabel}
              />
              {capped ? (
                <p className="canvas-note">
                  {t("analysis.shownCategories", {
                    shown: String(shown.chart === "line" ? MAX_COLUMNS : MAX_ROWS),
                    total: String(result.categories.length),
                  })}
                </p>
              ) : null}
            </div>
          ) : null}
          <ResultTable analysis={analysis} view={shown} types={types} format={format} />
        </>
      )}
      <RowsTable analysis={analysis} view={analysis.view} />
    </div>
  );
}

// --- View controls --------------------------------------------------------------------------

interface ViewProps {
  columns: ColumnInfo[];
  view: ViewSpec;
  onView: (view: ViewSpec) => void;
}

function ViewControls({ columns, view, onView }: ViewProps) {
  const { t } = useI18n();
  const groupable = columns.filter((c) => c.type !== "number" || c.categories !== null);
  const numbers = columns.filter((c) => c.type === "number");
  const splittable = columns.filter(
    (c) => c.name !== view.x && c.categories !== null && c.distinct <= SPLIT_MAX,
  );
  const aggs: Agg[] = ["sum", "avg", "min", "max"];
  const charts: [ChartKind, SymbolName][] = [
    ["bar", "chart-column"],
    ["line", "chart-line"],
    ["table", "table"],
  ];
  const set = (patch: Partial<ViewSpec>) => onView({ ...view, ...patch });

  return (
    <div className="view-controls">
      <Field label={t("analysis.x")}>
        {(control) => (
          <select
            {...control}
            value={view.x ?? ""}
            onChange={(e) => {
              const x = e.target.value || null;
              set({ x, series: view.series === x ? null : view.series });
            }}
          >
            <option value="">{t("analysis.none")}</option>
            {groupable.map((c) => (
              <option key={c.name} value={c.name}>
                {c.name}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label={t("analysis.measure")}>
        {(control) => (
          <select
            {...control}
            value={view.measure ?? ""}
            onChange={(e) => {
              const measure = e.target.value || null;
              const share = columns.find((c) => c.name === measure)?.format === "percent";
              const agg: Agg = !measure
                ? "count"
                : share && (view.agg === "sum" || view.agg === "count")
                  ? "avg" // a sum of percentages means nothing
                  : view.agg === "count"
                    ? "sum"
                    : view.agg;
              set({ measure, agg });
            }}
          >
            <option value="">{t("analysis.countRows")}</option>
            {numbers.map((c) => (
              <option key={c.name} value={c.name}>
                {c.name}
              </option>
            ))}
          </select>
        )}
      </Field>
      {view.measure ? (
        <Field label={t("analysis.agg")}>
          {(control) => (
            <select {...control} value={view.agg} onChange={(e) => set({ agg: e.target.value as Agg })}>
              {aggs.map((agg) => (
                <option key={agg} value={agg}>
                  {t(`analysis.agg.${agg}` as MessageKey)}
                </option>
              ))}
            </select>
          )}
        </Field>
      ) : null}
      <Field label={t("analysis.series")}>
        {(control) => (
          <select {...control} value={view.series ?? ""} onChange={(e) => set({ series: e.target.value || null })}>
            <option value="">{t("analysis.none")}</option>
            {splittable.map((c) => (
              <option key={c.name} value={c.name}>
                {c.name}
              </option>
            ))}
          </select>
        )}
      </Field>
      <fieldset className="segmented chart-kind">
        <legend>{t("analysis.chartLabel")}</legend>
        {charts.map(([kind, symbol]) => (
          <label key={kind} className={view.chart === kind ? "on" : undefined}>
            <input
              type="radio"
              name="chart-kind"
              value={kind}
              checked={view.chart === kind}
              onChange={() => set({ chart: kind })}
            />
            <Icon name={symbol} size="sm" />
            {t(`analysis.chart.${kind}` as MessageKey)}
          </label>
        ))}
      </fieldset>
    </div>
  );
}

// --- Filters --------------------------------------------------------------------------------

function filterSummary(
  t: (key: MessageKey, params?: Record<string, string>) => string,
  show: (value: string) => string,
  f: FilterSpec,
) {
  const shown = f.values.slice(0, 2).map((v) => show(v) || t("analysis.empty"));
  return f.values.length > 2 ? t("analysis.filter.values", { n: String(f.values.length) }) : shown.join(", ");
}

function FilterRow({ columns, view, onView }: ViewProps) {
  const { t, locale } = useI18n();
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const filterable = columns.filter((c) => c.categories !== null);

  const apply = (filter: FilterSpec | null, replaces: string | null) => {
    const rest = view.filters.filter((f) => f.column !== replaces && f.column !== filter?.column);
    onView({ ...view, filters: filter ? [...rest, filter] : rest });
    setEditing(null);
  };

  return (
    <div className="filter-row">
      <Icon name="funnel" size="sm" className="muted" />
      {view.filters.map((f) => (
        <span key={f.column} className="fchip">
          <button
            type="button"
            className="fchip-main"
            aria-label={t("analysis.filter.edit", { column: f.column })}
            onClick={() => setEditing(f.column)}
          >
            <b>{f.column}:</b>{" "}
            {filterSummary(
              t,
              (v) => formatKey(locale, v, keyKind(columns.find((c) => c.name === f.column))),
              f,
            )}
          </button>
          <button
            type="button"
            className="fchip-x"
            aria-label={t("analysis.filter.remove", { column: f.column })}
            onClick={() => apply(null, f.column)}
          >
            <Icon name="close" size="sm" />
          </button>
        </span>
      ))}
      {filterable.length ? (
        <div className="filter-anchor">
          <Button icon="plus" variant="ghost" size="sm" onClick={() => setEditing("new")}>
            {t("analysis.filter.add")}
          </Button>
          {editing !== null ? (
            <FilterEditor
              columns={filterable}
              initial={view.filters.find((f) => f.column === editing) ?? null}
              taken={view.filters.map((f) => f.column)}
              onApply={(filter) => apply(filter, editing === "new" ? null : editing)}
              onCancel={() => setEditing(null)}
            />
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function FilterEditor({
  columns,
  initial,
  taken,
  onApply,
  onCancel,
}: {
  columns: ColumnInfo[];
  initial: FilterSpec | null;
  taken: string[];
  onApply: (filter: FilterSpec | null) => void;
  onCancel: () => void;
}) {
  const { t, locale } = useI18n();
  const choices = initial ? columns : columns.filter((c) => !taken.includes(c.name));
  const [column, setColumn] = useState(initial?.column ?? choices[0]?.name ?? "");
  const [selected, setSelected] = useState<Set<string>>(new Set(initial?.values ?? []));
  const [search, setSearch] = useState("");
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onPointer = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) onCancel();
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCancel();
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [onCancel]);

  const info = columns.find((c) => c.name === column);
  const values = info?.categories ?? [];
  const kind = keyKind(info);
  const label = (value: string) => formatKey(locale, value, kind) || t("analysis.empty");
  const needle = search.trim().toLowerCase();
  const visible = needle
    ? values.filter((v) => v.toLowerCase().includes(needle) || label(v).toLowerCase().includes(needle))
    : values;
  const toggle = (value: string) => {
    const next = new Set(selected);
    if (next.has(value)) next.delete(value);
    else next.add(value);
    setSelected(next);
  };

  return (
    <div className="popover filter-pop" role="dialog" aria-label={t("analysis.filter.add")} ref={root}>
      <Field label={t("analysis.filter.column")}>
        {(control) => (
          <select
            {...control}
            value={column}
            disabled={Boolean(initial)}
            onChange={(e) => {
              setColumn(e.target.value);
              setSelected(new Set());
              setSearch("");
            }}
          >
            {choices.map((c) => (
              <option key={c.name} value={c.name}>
                {c.name}
              </option>
            ))}
          </select>
        )}
      </Field>
      {values.length > 8 ? (
        <input
          type="search"
          placeholder={t("analysis.filter.search")}
          aria-label={t("analysis.filter.search")}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      ) : null}
      <div className="filter-tools">
        <Button variant="ghost" size="sm" onClick={() => setSelected(new Set([...selected, ...visible]))}>
          {t("analysis.filter.all")}
        </Button>
        <Button variant="ghost" size="sm" onClick={() => setSelected(new Set())}>
          {t("analysis.filter.clear")}
        </Button>
      </div>
      <ul className="filter-values">
        {visible.map((value) => (
          <li key={value || "(empty)"}>
            <label>
              <input type="checkbox" checked={selected.has(value)} onChange={() => toggle(value)} />
              <span className="ellipsis">{label(value)}</span>
            </label>
          </li>
        ))}
      </ul>
      <div className="pk-form-actions">
        <Button
          variant="primary"
          onClick={() =>
            onApply(selected.size ? { column, values: values.filter((v) => selected.has(v)) } : null)
          }
        >
          {t("analysis.filter.apply")}
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          {t("analysis.filter.cancel")}
        </Button>
      </div>
    </div>
  );
}

// --- Figures --------------------------------------------------------------------------------

function Delta({ change, base }: { change: number | null; base: string | null }) {
  const { t, locale } = useI18n();
  if (change === null) return <span className="kpi-sub">–</span>;
  return (
    <span className="kpi-sub">
      <Icon name={change >= 0 ? "arrow-up-right" : "arrow-down-right"} size="sm" />
      {t("kpi.vs", { change: formatChange(locale, change), base: base ?? "" })}
    </span>
  );
}

export interface Types {
  x: KeyKind | null;
  series: KeyKind | null;
}

/** One figure of the view; also shown by the analysis pinned to the start page. */
export function KpiTile({
  kpi,
  view,
  types,
  format,
}: {
  kpi: Kpi;
  view: ViewSpec;
  types: Types;
  format: ValueFormat;
}) {
  const { t, locale } = useI18n();
  const hasX = Boolean(view.x);
  let label: string;
  let value: string;
  let sub: ReactNode = null;
  switch (kpi.kind) {
    case "overall":
      label = t(`kpi.overall.${view.measure ? view.agg : "count"}` as MessageKey, {
        measure: view.measure ?? "",
      });
      value = formatNumber(locale, kpi.value, format);
      break;
    case "rows":
      label = t("kpi.rows");
      value = formatNumber(locale, kpi.value);
      break;
    case "top":
    case "bottom":
      label = `${t(kpi.kind === "top" ? "kpi.top" : "kpi.bottom")} · ${view.x ?? ""}`;
      value = categoryLabel(t, formatKey(locale, kpi.label ?? "", types.x), hasX);
      sub = <span className="kpi-sub">{formatNumber(locale, kpi.value, format)}</span>;
      break;
    case "series":
      label = `${aggLabel(t, view)} · ${formatKey(locale, kpi.label ?? "", types.series) || t("analysis.empty")}`;
      value = formatNumber(locale, kpi.value, format);
      sub = kpi.base !== null ? <Delta change={kpi.change} base={kpi.base} /> : <span className="kpi-sub">{t("kpi.base")}</span>;
      break;
    default:
      label = t(kpi.kind === "best" ? "kpi.best" : "kpi.worst");
      value = categoryLabel(t, formatKey(locale, kpi.label ?? "", types.x), hasX);
      sub = <Delta change={kpi.change} base={kpi.base} />;
  }
  return (
    <div className="kpi">
      <small>{label}</small>
      <b className="ellipsis" title={value}>
        {value}
      </b>
      {sub}
    </div>
  );
}

function ResultTable({
  analysis,
  view,
  types,
  format,
}: {
  analysis: Analysis;
  view: ViewSpec;
  types: Types;
  format: ValueFormat;
}) {
  const { t, locale } = useI18n();
  const result = analysis.result;
  const hasX = Boolean(view.x);
  const series = result.series;
  return (
    <section className="pk-card table-card" aria-label={t("analysis.table")}>
      <div className="pk-card-head">
        <h3>{t("analysis.table")}</h3>
      </div>
      <div className="table-scroll">
        <table className="data">
          <thead>
            <tr>
              <th>{view.x ?? t("analysis.allRows")}</th>
              {series.length ? (
                <>
                  {series.map((s) => (
                    <th key={s || "(empty)"} className="n">
                      {formatKey(locale, s, types.series) || t("analysis.empty")}
                    </th>
                  ))}
                  <th className="n">{t("analysis.total")}</th>
                </>
              ) : (
                <th className="n">{aggLabel(t, view)}</th>
              )}
            </tr>
          </thead>
          <tbody>
            {result.categories.map((c, i) => (
              <tr key={c || `empty-${i}`}>
                <td>{categoryLabel(t, formatKey(locale, c, types.x), hasX)}</td>
                {series.length
                  ? (result.values[i] ?? []).map((v, s) => (
                      <td key={s} className="n">
                        {formatNumber(locale, v, format)}
                      </td>
                    ))
                  : null}
                <td className="n">{formatNumber(locale, result.totals[i] ?? null, format)}</td>
              </tr>
            ))}
          </tbody>
          {series.length && hasX ? (
            <tfoot>
              <tr>
                <th>{t("analysis.total")}</th>
                {result.series_totals.map((v, s) => (
                  <td key={s} className="n">
                    {formatNumber(locale, v, format)}
                  </td>
                ))}
                <td className="n">{formatNumber(locale, result.overall, format)}</td>
              </tr>
            </tfoot>
          ) : null}
        </table>
      </div>
      {result.categories_total > result.categories.length ? (
        <p className="canvas-note">
          {t("analysis.limitCategories", {
            shown: String(result.categories.length),
            total: String(result.categories_total),
          })}
        </p>
      ) : null}
      {result.series_total > result.series.length ? (
        <p className="canvas-note">
          {t("analysis.limitSeries", {
            shown: String(result.series.length),
            total: String(result.series_total),
          })}
        </p>
      ) : null}
    </section>
  );
}

// --- Rows -----------------------------------------------------------------------------------

function RowsTable({ analysis, view }: { analysis: Analysis; view: ViewSpec }) {
  const { t, locale } = useI18n();
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const [sort, setSort] = useState<{ column: string; desc: boolean } | null>(null);
  const filterKey = JSON.stringify(view.filters);
  const [seenFilters, setSeenFilters] = useState(filterKey);
  if (seenFilters !== filterKey) {
    // Other filters: back to the first page.
    setSeenFilters(filterKey);
    setOffset(0);
  }

  const rows = useQuery({
    queryKey: [...keys.analysisRows(analysis.id), offset, sort, filterKey],
    queryFn: () => {
      const params = new URLSearchParams({ offset: String(offset), limit: String(PAGE) });
      if (sort) {
        params.set("sort", sort.column);
        params.set("desc", String(sort.desc));
      }
      return api<RowsPage>(`/api/v1/analyses/${analysis.id}/rows?${params}`);
    },
    enabled: open,
    placeholderData: (previous) => previous,
  });

  const total = rows.data?.total ?? analysis.result.rows;
  const kinds = analysis.columns.map((c) => keyKind(c));
  return (
    <details className="pk-card rows-card" open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <Icon name="chevron-down" size="sm" className="chev" />
        {t("analysis.rows")}
        <span className="muted"> · {formatNumber(locale, total)}</span>
      </summary>
      {open && rows.data ? (
        <>
          <div className="table-scroll">
            <table className="data rows">
              <thead>
                <tr>
                  {analysis.columns.map((c) => {
                    const current = sort?.column === c.name ? sort : null;
                    return (
                      <th
                        key={c.name}
                        className={c.type === "number" ? "n" : undefined}
                        aria-sort={current ? (current.desc ? "descending" : "ascending") : undefined}
                      >
                        <button
                          type="button"
                          className="sort"
                          title={t("analysis.sortBy", { column: c.name })}
                          onClick={() => {
                            setOffset(0);
                            setSort(current && !current.desc ? { column: c.name, desc: true } : current ? null : { column: c.name, desc: false });
                          }}
                        >
                          {c.name}
                          {current ? (
                            current.desc ? <Icon name="chevron-down" size="sm" /> : <Icon name="chevron-up" size="sm" />
                          ) : null}
                        </button>
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                {rows.data.rows.map((row, i) => (
                  <tr key={offset + i}>
                    {row.map((cell, j) => (
                      <td key={j} className={typeof cell === "number" ? "n" : undefined}>
                        {typeof cell === "number"
                          ? formatNumber(locale, cell, analysis.columns[j]?.format)
                          : formatKey(locale, cell ?? "", kinds[j])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="pager">
            <span className="muted">
              {t("analysis.rowsOf", {
                from: formatNumber(locale, total ? offset + 1 : 0),
                to: formatNumber(locale, Math.min(offset + PAGE, total)),
                total: formatNumber(locale, total),
              })}
            </span>
            <Button
              variant="ghost"
              size="sm"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - PAGE))}
            >
              {t("analysis.prev")}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              disabled={offset + PAGE >= total}
              onClick={() => setOffset(offset + PAGE)}
            >
              {t("analysis.next")}
            </Button>
          </div>
        </>
      ) : null}
    </details>
  );
}

// --- Provenance -----------------------------------------------------------------------------

function Provenance({ analysis, view, onClose }: { analysis: Analysis; view: ViewSpec; onClose: () => void }) {
  const { t, locale } = useI18n();
  const context = useQuery({
    queryKey: [...keys.analysisContext(analysis.id), locale, JSON.stringify(view)],
    queryFn: () => api<ModelContext>(`/api/v1/analyses/${analysis.id}/model-context?locale=${locale}`),
  });
  const info = analysis.source_info;
  const delimiter = info.delimiter === "\t" ? t("prov.tab") : `„${String(info.delimiter ?? "")}“`;
  const read =
    info.format === "xlsx"
      ? t("prov.xlsx", { sheet: String(info.sheet ?? ""), sheets: String(info.sheets ?? 1) })
      : t("prov.csv", { delimiter, encoding: String(info.encoding ?? "") });
  // Lines above the header and total or note lines below the table that were left out.
  const table = [
    info.skipped_above ? t("prov.headerRow", { row: String(info.header_row ?? "") }) : null,
    info.dropped_below
      ? t("prov.dropped", { n: String(info.dropped_below), labels: String(info.dropped_labels ?? "") })
      : null,
  ]
    .filter(Boolean)
    .join(" ");
  const counts = (["number", "date", "text"] as const)
    .map((type) => [type, analysis.columns.filter((c) => c.type === type).length] as const)
    .filter(([, n]) => n > 0)
    .map(([type, n]) => `${t(`prov.type.${type}` as MessageKey)}: ${n}`)
    .join(" · ");

  return (
    <section className="pk-card prov" aria-labelledby="prov-title">
      <div className="pk-card-head">
        <h3 id="prov-title">
          <Icon name="database" size="sm" /> {t("prov.title")}
        </h3>
        <IconButton label={t("analysis.hideQuery")} icon="close" onClick={onClose} />
      </div>
      <dl>
        <dt>{t("prov.source")}</dt>
        <dd>
          {t("prov.sourceValue", { name: analysis.source_name, size: formatBytes(locale, analysis.source_size) })}
        </dd>
        <dt>{t("prov.read")}</dt>
        <dd>{read}</dd>
        {table ? (
          <>
            <dt>{t("prov.table")}</dt>
            <dd>{table}</dd>
          </>
        ) : null}
        <dt>{t("prov.uploaded")}</dt>
        <dd>{formatDateTime(locale, analysis.created_at)}</dd>
        <dt>{t("prov.scope")}</dt>
        <dd>
          {t("prov.scopeValue", {
            rows: formatNumber(locale, analysis.row_count),
            columns: formatNumber(locale, analysis.column_count),
            types: counts,
          })}
        </dd>
        <dt>{t("prov.view")}</dt>
        <dd>{describeView(t, view)}</dd>
        <dt>{t("prov.visible")}</dt>
        <dd>{t("prov.visibleValue")}</dd>
        <dt>{t("prov.model")}</dt>
        <dd>
          {context.data ? (
            <>
              {t("prov.modelValue", {
                sent: formatNumber(locale, context.data.rows_sent),
                total: formatNumber(locale, context.data.rows_total),
                chars: formatNumber(locale, context.data.chars),
              })}
              <details className="wording">
                <summary>{t("prov.wording")}</summary>
                <pre>{context.data.text}</pre>
              </details>
            </>
          ) : (
            "…"
          )}
        </dd>
      </dl>
    </section>
  );
}
