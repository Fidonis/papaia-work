// Bar and line charts of the analysis module, drawn as SVG at the real pixel width.
//
// Marks follow the chart rules of the design system: bars at most 24px thick with a rounded
// data end and a square baseline, 2px gaps between touching bars, 2px lines, markers with a
// ring in the surface colour, hairline grid, a legend for two or more series, and text in
// text colours only. Every value is also in the table below the chart.
//
// Series take the kit's chart colours, --pk-chart-0 to --pk-chart-6, and the eighth and every
// later series --pk-chart-other; the legend names the first seven and then "Andere" (classes
// .series-* in analysis.css). The tooltip's place at the pointer is set through the CSSOM.

import {
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from "react";

import type { ViewResult, ViewSpec } from "../../api/types";
import { useI18n } from "../../i18n";
import { properties } from "../../lib/properties";
import {
  categoryLabel,
  formatKey,
  formatNumber,
  formatTick,
  niceTicks,
  type KeyKind,
  type ValueFormat,
} from "./format";
import { useFormats } from "../../frame/formats";

export const MAX_COLUMNS = 60;
export const MAX_ROWS = 30;
const GAP = 2;
const FONT = 12;
const CHAR = 6.6; // average glyph width at 12px, for fitting labels

/** The kit's chart colours for series; every later series is drawn as "other". */
export const SERIES_COLOURS = 7;

/** The class of a series' colour: series-0 to series-6, then series-other. */
export function seriesClass(index: number): string {
  return index < SERIES_COLOURS ? `series-${index}` : "series-other";
}

function useWidth(fallback = 640) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(fallback);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setWidth(el.clientWidth || fallback);
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.round(entry.contentRect.width));
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [fallback]);
  return { ref, width };
}

function fit(text: string, room: number): string {
  const max = Math.max(1, Math.floor(room / CHAR));
  return text.length <= max ? text : `${text.slice(0, Math.max(1, max - 1))}…`;
}

/** A bar with a rounded data end and a square end on the baseline. */
function barPath(horizontal: boolean, base: number, end: number, start: number, thick: number) {
  const length = Math.abs(end - base);
  const r = Math.min(4, thick / 2, length);
  if (length < 0.5) return "";
  if (horizontal) {
    const y = start;
    const h = thick;
    return end >= base
      ? `M${base},${y}L${end - r},${y}Q${end},${y} ${end},${y + r}L${end},${y + h - r}Q${end},${y + h} ${end - r},${y + h}L${base},${y + h}Z`
      : `M${base},${y}L${end + r},${y}Q${end},${y} ${end},${y + r}L${end},${y + h - r}Q${end},${y + h} ${end + r},${y + h}L${base},${y + h}Z`;
  }
  const x = start;
  const w = thick;
  return end <= base
    ? `M${x},${base}L${x},${end + r}Q${x},${end} ${x + r},${end}L${x + w - r},${end}Q${x + w},${end} ${x + w},${end + r}L${x + w},${base}Z`
    : `M${x},${base}L${x},${end - r}Q${x},${end} ${x + r},${end}L${x + w - r},${end}Q${x + w},${end} ${x + w},${end - r}L${x + w},${base}Z`;
}

interface Props {
  result: ViewResult;
  view: ViewSpec;
  xType: KeyKind | null;
  seriesType: KeyKind | null;
  /** Format of the values: percent for shares. */
  format?: ValueFormat;
  label: string;
}

export function Chart({ result, view, xType, seriesType, format, label }: Props) {
  const { t } = useI18n();
  const formats = useFormats();
  const { ref, width } = useWidth();
  // The highlighted group belongs to one result; a new result starts without one.
  const [hover, setHover] = useState<{ result: ViewResult; index: number } | null>(null);
  const active = hover && hover.result === result ? hover.index : null;
  const setActive = (index: number | null) =>
    setHover(index === null ? null : { result, index });

  const kind = view.chart === "line" ? "line" : "bar";
  // Text groups get horizontal bars; dates, months and numbers run along the x axis.
  const horizontal = kind === "bar" && (xType === "text" || xType === null);
  const cap = horizontal ? MAX_ROWS : MAX_COLUMNS;
  const categories = result.categories.slice(0, cap);
  const rows = result.values.slice(0, cap);
  const names = result.series.length ? result.series : [""];
  const nSeries = names.length;
  const hasX = Boolean(view.x);

  const values = rows.flat().filter((v): v is number => v !== null);
  const ticks = niceTicks(values.length ? Math.min(...values) : 0, values.length ? Math.max(...values) : 1);
  const lo = ticks[0] ?? 0;
  const hi = ticks[ticks.length - 1] ?? 1;
  const compact = Math.max(Math.abs(lo), Math.abs(hi)) >= 10_000;
  const tickText = ticks.map((v) => formatTick(formats, v, compact, format));
  const catText = categories.map((c) => categoryLabel(t, formatKey(formats, c, xType), hasX));
  const seriesText = names.map((n) => formatKey(formats, n, seriesType) || t("analysis.empty"));

  const move = (step: number | "first" | "last") => {
    const n = categories.length;
    if (!n) return;
    if (step === "first") return setActive(0);
    if (step === "last") return setActive(n - 1);
    if (active === null) return setActive(step > 0 ? 0 : n - 1);
    setActive(Math.min(n - 1, Math.max(0, active + step)));
  };
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const keys: Record<string, number | "first" | "last"> = {
      ArrowRight: 1,
      ArrowDown: 1,
      ArrowLeft: -1,
      ArrowUp: -1,
      Home: "first",
      End: "last",
    };
    const step = keys[event.key];
    if (step !== undefined) {
      event.preventDefault();
      move(step);
    } else if (event.key === "Escape") {
      setActive(null);
    }
  };

  let svg: ReactNode;
  let height: number;
  let anchor: { x: number; y: number } | null = null;

  if (horizontal) {
    const thick = nSeries === 1 ? 20 : Math.max(6, Math.min(14, Math.floor(36 / nSeries)));
    const rowH = nSeries * thick + (nSeries - 1) * GAP + 12;
    const labelW = Math.min(width * 0.38, Math.max(56, Math.max(...catText.map((s) => s.length)) * CHAR + 20));
    const tipLabels = nSeries === 1 && categories.length <= 20;
    const right = tipLabels ? 64 : 16;
    const plotW = Math.max(40, width - labelW - right);
    const top = 4;
    height = top + categories.length * rowH + 24;
    const x = (v: number) => labelW + ((v - lo) / (hi - lo || 1)) * plotW;
    const base = x(Math.min(Math.max(0, lo), hi));
    const indexAt = (event: PointerEvent<SVGSVGElement>) => {
      const box = event.currentTarget.getBoundingClientRect();
      const i = Math.floor((event.clientY - box.top - top) / rowH);
      return i >= 0 && i < categories.length ? i : null;
    };
    if (active !== null) {
      const row = rows[active] ?? [];
      const peak = Math.max(...row.map((v) => (v === null ? lo : v)));
      anchor = { x: Math.min(x(peak) + 12, width - 200), y: top + active * rowH + rowH / 2 };
    }
    svg = (
      <svg
        width={width}
        height={height}
        role="presentation"
        onPointerMove={(event) => setActive(indexAt(event))}
        onPointerLeave={() => setActive(null)}
      >
        {ticks.map((v, i) => (
          <g key={v}>
            <line x1={x(v)} x2={x(v)} y1={top} y2={height - 20} stroke="var(--color-grid)" />
            <text x={x(v)} y={height - 6} textAnchor="middle" className="axis">
              {tickText[i]}
            </text>
          </g>
        ))}
        {categories.map((c, i) => {
          const y = top + i * rowH;
          return (
            <g key={c || `empty-${i}`}>
              {active === i ? (
                <rect x={0} y={y} width={width} height={rowH} fill="var(--color-surface-hover)" />
              ) : null}
              <text x={labelW - 8} y={y + rowH / 2 + FONT / 3} textAnchor="end" className="cat">
                {fit(catText[i] ?? "", labelW - 10)}
              </text>
              {names.map((_, s) => {
                const v = rows[i]?.[s];
                if (v === null || v === undefined) return null;
                const start = y + 6 + s * (thick + GAP);
                return (
                  <path
                    key={s}
                    className={seriesClass(s)}
                    d={barPath(true, base, x(v), start, thick)}
                    fill="var(--series)"
                  />
                );
              })}
              {tipLabels && rows[i]?.[0] !== null && rows[i]?.[0] !== undefined ? (
                <text
                  x={(rows[i]?.[0] ?? 0) >= 0 ? x(rows[i]?.[0] ?? 0) + 6 : x(rows[i]?.[0] ?? 0) - 6}
                  y={y + rowH / 2 + FONT / 3}
                  textAnchor={(rows[i]?.[0] ?? 0) >= 0 ? "start" : "end"}
                  className="val"
                >
                  {formatNumber(formats, rows[i]?.[0] ?? null, format)}
                </text>
              ) : null}
            </g>
          );
        })}
        <line x1={base} x2={base} y1={top} y2={height - 20} stroke="var(--color-axis)" />
      </svg>
    );
  } else {
    const leftW = Math.max(...tickText.map((s) => s.length)) * CHAR + 12;
    const endLabels = kind === "line" && nSeries >= 2 && nSeries <= 4;
    const rightW = endLabels ? Math.min(120, Math.max(...seriesText.map((s) => s.length)) * CHAR + 16) : 12;
    const top = 10;
    const bottom = 26;
    height = 280;
    const plotW = Math.max(40, width - leftW - rightW);
    const plotH = height - top - bottom;
    const band = plotW / Math.max(1, categories.length);
    const y = (v: number) => top + (1 - (v - lo) / (hi - lo || 1)) * plotH;
    const base = y(Math.min(Math.max(0, lo), hi));
    const cx = (i: number) => leftW + band * (i + 0.5);
    const longest = Math.max(...catText.map((s) => s.length));
    const every = Math.max(1, Math.ceil((Math.min(longest, 16) * CHAR + 10) / band));
    const indexAt = (event: PointerEvent<SVGSVGElement>) => {
      const box = event.currentTarget.getBoundingClientRect();
      const i = Math.floor((event.clientX - box.left - leftW) / band);
      return i >= 0 && i < categories.length ? i : null;
    };
    if (active !== null) anchor = { x: cx(active), y: top };

    const groupW = Math.min(band * 0.8, nSeries * 24 + (nSeries - 1) * GAP);
    const thick = Math.min(24, Math.max(1, (groupW - (nSeries - 1) * GAP) / nSeries));
    const markers = categories.length <= 40;

    const lines = names.map((_, s) => {
      let d = "";
      let open = false;
      rows.forEach((row, i) => {
        const v = row[s];
        if (v === null || v === undefined) {
          open = false;
          return;
        }
        d += `${open ? "L" : "M"}${cx(i)},${y(v)}`;
        open = true;
      });
      return d;
    });

    // End labels for 2–4 lines, only when they do not collide.
    const ends = names.map((name, s) => {
      for (let i = rows.length - 1; i >= 0; i--) {
        const v = rows[i]?.[s];
        if (v !== null && v !== undefined) return { name, s, y: y(v), x: cx(i) };
      }
      return null;
    });
    const placed = ends.filter((e): e is NonNullable<typeof e> => e !== null).sort((a, b) => a.y - b.y);
    const collide = placed.some((e, i) => i > 0 && e.y - (placed[i - 1]?.y ?? 0) < 14);

    svg = (
      <svg
        width={width}
        height={height}
        role="presentation"
        onPointerMove={(event) => setActive(indexAt(event))}
        onPointerLeave={() => setActive(null)}
      >
        {ticks.map((v, i) => (
          <g key={v}>
            <line x1={leftW} x2={leftW + plotW} y1={y(v)} y2={y(v)} stroke="var(--color-grid)" />
            <text x={leftW - 8} y={y(v) + FONT / 3} textAnchor="end" className="axis">
              {tickText[i]}
            </text>
          </g>
        ))}
        {active !== null && kind === "bar" ? (
          <rect x={leftW + band * active} y={top} width={band} height={plotH} fill="var(--color-surface-hover)" />
        ) : null}
        {categories.map((c, i) =>
          i % every === 0 ? (
            <text key={c || `empty-${i}`} x={cx(i)} y={height - 8} textAnchor="middle" className="cat">
              {fit(catText[i] ?? "", band * every - 6)}
            </text>
          ) : null,
        )}
        {kind === "bar"
          ? categories.map((c, i) =>
              names.map((_, s) => {
                const v = rows[i]?.[s];
                if (v === null || v === undefined) return null;
                const start = cx(i) - groupW / 2 + s * (thick + GAP) + (groupW - (nSeries * thick + (nSeries - 1) * GAP)) / 2;
                return (
                  <path
                    key={`${c}-${s}`}
                    className={seriesClass(s)}
                    d={barPath(false, base, y(v), start, thick)}
                    fill="var(--series)"
                  />
                );
              }),
            )
          : null}
        <line x1={leftW} x2={leftW + plotW} y1={base} y2={base} stroke="var(--color-axis)" />
        {kind === "line" ? (
          <>
            {active !== null ? (
              <line x1={cx(active)} x2={cx(active)} y1={top} y2={top + plotH} stroke="var(--color-axis)" />
            ) : null}
            {lines.map((d, s) => (
              <path
                key={s}
                className={seriesClass(s)}
                d={d}
                fill="none"
                stroke="var(--series)"
                strokeWidth={2}
                strokeLinejoin="round"
                strokeLinecap="round"
              />
            ))}
            {names.map((_, s) =>
              rows.map((row, i) => {
                const v = row[s];
                if (v === null || v === undefined) return null;
                if (!markers && active !== i) return null;
                return (
                  <circle
                    key={`${s}-${i}`}
                    cx={cx(i)}
                    cy={y(v)}
                    r={active === i ? 5 : 4}
                    className={seriesClass(s)}
                    fill="var(--series)"
                    stroke="var(--color-surface-raised)"
                    strokeWidth={2}
                  />
                );
              }),
            )}
            {endLabels && !collide
              ? placed.map((e) => (
                  <text key={e.s} x={e.x + 10} y={e.y + FONT / 3} className="cat">
                    {fit(seriesText[e.s] ?? "", rightW - 12)}
                  </text>
                ))
              : null}
          </>
        ) : null}
      </svg>
    );
  }

  const activeRow = active !== null ? rows[active] : undefined;
  const keyClass = kind === "line" ? "key line" : "key";
  const legend = names.slice(0, SERIES_COLOURS).map((_, s) => ({
    id: `s${s}`,
    colour: seriesClass(s),
    text: seriesText[s],
  }));
  if (nSeries > SERIES_COLOURS) {
    legend.push({ id: "other", colour: seriesClass(SERIES_COLOURS), text: t("analysis.series.other") });
  }

  return (
    <figure className="chart">
      {nSeries >= 2 ? (
        <ul className="legend" aria-label={view.series ?? undefined}>
          {legend.map((item) => (
            <li key={item.id}>
              <i className={`${keyClass} ${item.colour}`} />
              {item.text}
            </li>
          ))}
        </ul>
      ) : null}
      <div
        ref={ref}
        className="chart-plot"
        tabIndex={0}
        role="group"
        aria-label={label}
        onKeyDown={onKeyDown}
        onBlur={() => setActive(null)}
      >
        {svg}
        {active !== null && anchor && activeRow ? (
          <div
            className={horizontal ? "tooltip centered" : "tooltip"}
            role="status"
            ref={properties({
              "--tip-x": `${Math.max(4, Math.min(anchor.x, width - 200))}px`,
              "--tip-y": `${anchor.y}px`,
            })}
          >
            <b className="tooltip-title">{catText[active]}</b>
            {names.map((name, s) => (
              <span key={name || `empty-${s}`} className="tooltip-row">
                {nSeries > 1 ? <i className={`key line ${seriesClass(s)}`} /> : null}
                <strong>{formatNumber(formats, activeRow[s] ?? null, format)}</strong>
                {nSeries > 1 ? <small>{seriesText[s]}</small> : null}
              </span>
            ))}
          </div>
        ) : null}
      </div>
      <figcaption className="pk-sr-only">{label}</figcaption>
    </figure>
  );
}
