// The widgets of the start page on their grid: moved and resized with the pointer or the
// keyboard while the page is edited, stacked in reading order where the page is narrow.

import { IconGripVertical, IconSettings, IconX } from "@tabler/icons-react";
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type PointerEvent,
  type RefObject,
} from "react";

import type { Widget } from "../../api/types";
import { useI18n } from "../../i18n";
import { COLUMNS, bottom, moveTo, readingOrder, resizeTo, type Rect } from "./grid";
import { kindOf } from "./kinds";
import { AnalysesWidget } from "./widgets/AnalysesWidget";
import { AnalysisWidget } from "./widgets/AnalysisWidget";
import { MailWidget } from "./widgets/MailWidget";
import { NoteWidget } from "./widgets/NoteWidget";
import { RecentWidget } from "./widgets/RecentWidget";
import { ServicesWidget } from "./widgets/ServicesWidget";

/** Height of a row and the gap between cells, in pixels. */
export const ROW = 64;
export const GAP = 16;
/** Below this width the widgets are stacked and the page cannot be edited. */
export const MIN_GRID_WIDTH = 720;

interface Props {
  widgets: Widget[];
  editing: boolean;
  /** New places of the widgets (while editing). */
  onLayout: (widgets: Widget[]) => void;
  /** A widget changed its own settings. */
  onWidgetChange: (id: string, patch: Partial<Widget>) => void;
  onRemove: (id: string) => void;
  onConfigure: (id: string) => void;
  /** Reports whether the page is wide enough for the grid. */
  onStacked?: (stacked: boolean) => void;
}

interface Drag {
  id: string;
  mode: "move" | "resize";
  pointerId: number;
  startX: number;
  startY: number;
  origin: Widget[];
  start: Rect;
  dx: number;
  dy: number;
  preview: Widget[];
}

function useWidth(ref: RefObject<HTMLElement | null>): number {
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setWidth(el.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.round(entry.contentRect.width));
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [ref]);
  return width;
}

function samePlaces(a: Widget[], b: Widget[]): boolean {
  return a.every((w, i) => {
    const o = b[i];
    return o !== undefined && o.id === w.id && o.x === w.x && o.y === w.y && o.w === w.w && o.h === w.h;
  });
}

function gridArea(rect: Rect): CSSProperties {
  return { gridColumn: `${rect.x + 1} / span ${rect.w}`, gridRow: `${rect.y + 1} / span ${rect.h}` };
}

const ARROWS: Record<string, [number, number]> = {
  ArrowLeft: [-1, 0],
  ArrowRight: [1, 0],
  ArrowUp: [0, -1],
  ArrowDown: [0, 1],
};

export function DashboardGrid({
  widgets,
  editing,
  onLayout,
  onWidgetChange,
  onRemove,
  onConfigure,
  onStacked,
}: Props) {
  const { t } = useI18n();
  const ref = useRef<HTMLDivElement>(null);
  const width = useWidth(ref);
  const stacked = width > 0 && width < MIN_GRID_WIDTH;
  const [drag, setDrag] = useState<Drag | null>(null);
  const [said, setSaid] = useState("");
  const shown = drag?.preview ?? widgets;
  const canEdit = editing && !stacked;

  useEffect(() => {
    onStacked?.(stacked);
  }, [stacked, onStacked]);

  // Escape puts a dragged widget back.
  const dragging = drag !== null;
  useEffect(() => {
    if (!dragging) return;
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") setDrag(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dragging]);

  const labelOf = (widget: Widget) => widget.title || t(kindOf(widget).title);

  const announce = (before: Widget, after: Widget | undefined, mode: "move" | "resize") => {
    if (!after) return;
    const title = labelOf(after);
    if (mode === "move" && (after.x !== before.x || after.y !== before.y)) {
      setSaid(t("dash.moved", { title, x: String(after.x + 1), y: String(after.y + 1) }));
    } else if (mode === "resize" && (after.w !== before.w || after.h !== before.h)) {
      setSaid(t("dash.resized", { title, w: String(after.w), h: String(after.h) }));
    }
  };

  const begin = (event: PointerEvent<HTMLElement>, widget: Widget, mode: Drag["mode"]) => {
    if (!canEdit || event.button !== 0) return;
    const target = event.target as HTMLElement;
    if (mode === "move" && target.closest("button:not(.widget-grip), a, input, select, textarea")) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    setDrag({
      id: widget.id,
      mode,
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      origin: widgets,
      start: { x: widget.x, y: widget.y, w: widget.w, h: widget.h },
      dx: 0,
      dy: 0,
      preview: widgets,
    });
  };

  const track = (event: PointerEvent<HTMLElement>) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const dx = event.clientX - drag.startX;
    const dy = event.clientY - drag.startY;
    const col = (width + GAP) / COLUMNS || 1;
    const row = ROW + GAP;
    const widget = drag.origin.find((w) => w.id === drag.id);
    if (!widget) return;
    const preview =
      drag.mode === "move"
        ? moveTo(drag.origin, drag.id, drag.start.x + dx / col, drag.start.y + dy / row)
        : resizeTo(drag.origin, drag.id, drag.start.w + dx / col, drag.start.h + dy / row, kindOf(widget).min);
    setDrag({ ...drag, dx, dy, preview: samePlaces(preview, drag.preview) ? drag.preview : preview });
  };

  const end = (event: PointerEvent<HTMLElement>) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    setDrag(null);
    if (samePlaces(drag.preview, drag.origin)) return;
    const before = drag.origin.find((w) => w.id === drag.id);
    if (before) announce(before, drag.preview.find((w) => w.id === drag.id), drag.mode);
    onLayout(drag.preview);
  };

  const onGripKey = (event: KeyboardEvent<HTMLButtonElement>, widget: Widget) => {
    const step = ARROWS[event.key];
    if (!step) return;
    event.preventDefault();
    const [dx, dy] = step;
    const mode = event.shiftKey ? "resize" : "move";
    const next =
      mode === "resize"
        ? resizeTo(widgets, widget.id, widget.w + dx, widget.h + dy, kindOf(widget).min)
        : moveTo(widgets, widget.id, widget.x + dx, widget.y + dy);
    if (samePlaces(next, widgets)) return;
    announce(widget, next.find((w) => w.id === widget.id), mode);
    onLayout(next);
  };

  const rows = Math.max(1, bottom(shown), drag ? bottom(drag.origin) : 0) + (canEdit ? 2 : 0);
  const style = {
    "--dash-row": `${ROW}px`,
    "--dash-gap": `${GAP}px`,
    gridTemplateRows: stacked ? undefined : `repeat(${rows}, var(--dash-row))`,
  } as CSSProperties;
  // While editing, the order stays put so that focus survives a move; otherwise the reading
  // order is the order of the tab stops.
  const ordered = canEdit ? shown : readingOrder(shown);
  const target = drag ? shown.find((w) => w.id === drag.id) : undefined;
  const classes = ["dash", stacked ? "stacked" : "", canEdit ? "editing" : "", drag ? "dragging" : ""]
    .filter(Boolean)
    .join(" ");

  return (
    <div ref={ref} className={classes} style={style} aria-label={t("dash.label")} role="region">
      {canEdit
        ? Array.from({ length: rows * COLUMNS }, (_, i) => (
            <div
              key={`cell-${i}`}
              className="dash-cell"
              style={{ gridColumn: (i % COLUMNS) + 1, gridRow: Math.floor(i / COLUMNS) + 1 }}
              aria-hidden
            />
          ))
        : null}
      {drag && target ? <div className="widget-placeholder" style={gridArea(target)} aria-hidden /> : null}
      {ordered.map((widget) => {
        const moving = drag?.mode === "move" && drag.id === widget.id;
        const place = moving ? drag.start : widget;
        const titleId = `widget-${widget.id}-title`;
        const title = labelOf(widget);
        const frameStyle: CSSProperties = stacked
          ? ({ "--h": widget.h } as CSSProperties)
          : {
              ...gridArea(place),
              transform: moving ? `translate(${drag.dx}px, ${drag.dy}px)` : undefined,
            };
        const tools = canEdit ? (
          <span className="widget-tools">
            <button
              type="button"
              className="icon-btn xs widget-grip"
              aria-label={t("dash.move", { title })}
              aria-describedby="dash-keys"
              title={t("dash.move", { title })}
              onKeyDown={(event) => onGripKey(event, widget)}
            >
              <IconGripVertical size={14} aria-hidden />
            </button>
            <button
              type="button"
              className="icon-btn xs"
              aria-label={t("dash.configure", { title })}
              title={t("dash.configure", { title })}
              onClick={() => onConfigure(widget.id)}
            >
              <IconSettings size={14} aria-hidden />
            </button>
            <button
              type="button"
              className="icon-btn xs"
              aria-label={t("dash.remove", { title })}
              title={t("dash.remove", { title })}
              onClick={() => onRemove(widget.id)}
            >
              <IconX size={14} aria-hidden />
            </button>
          </span>
        ) : null;
        return (
          <article
            key={widget.id}
            className={moving ? "widget moving" : drag?.id === widget.id ? "widget resizing" : "widget"}
            data-kind={widget.type}
            aria-labelledby={titleId}
            style={frameStyle}
            onPointerDown={(event) => begin(event, widget, "move")}
            onPointerMove={track}
            onPointerUp={end}
            onPointerCancel={() => setDrag(null)}
          >
            <Content
              widget={widget}
              titleId={titleId}
              editing={canEdit}
              tools={tools}
              onChange={(patch) => onWidgetChange(widget.id, patch)}
            />
            {canEdit ? (
              <div
                className="widget-resize"
                aria-hidden
                title={t("dash.resizeHint")}
                onPointerDown={(event) => {
                  event.stopPropagation();
                  begin(event, widget, "resize");
                }}
              />
            ) : null}
          </article>
        );
      })}
      <p id="dash-keys" className="sr-only">
        {t("dash.keysHint")}
      </p>
      <p className="sr-only" aria-live="polite">
        {said}
      </p>
    </div>
  );
}

function Content({
  widget,
  titleId,
  editing,
  tools,
  onChange,
}: {
  widget: Widget;
  titleId: string;
  editing: boolean;
  tools: React.ReactNode;
  onChange: (patch: Partial<Widget>) => void;
}) {
  const props = { titleId, editing, tools, onChange };
  switch (widget.type) {
    case "services":
      return <ServicesWidget widget={widget} {...props} />;
    case "recent":
      return <RecentWidget widget={widget} {...props} />;
    case "analyses":
      return <AnalysesWidget widget={widget} {...props} />;
    case "analysis":
      return <AnalysisWidget widget={widget} {...props} />;
    case "mail":
      return <MailWidget widget={widget} {...props} />;
    case "note":
      return <NoteWidget widget={widget} {...props} />;
  }
}
