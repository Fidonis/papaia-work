// The kinds of widget a start page can hold: title, icon, sizes and the settings of a new one.
// work-bff accepts the same closed set (src/work-bff/work_bff/dashboard.py).

import type { Widget, WidgetOf, WidgetType } from "../../api/types";
import type { SymbolName } from "../../frame/Icon";
import type { MessageKey } from "../../i18n";
import { firstFree, newId, type Placed, type Size } from "./grid";

type Settings<K extends WidgetType> = Omit<WidgetOf<K>, "id" | "x" | "y" | "w" | "h">;

export interface WidgetKind<K extends WidgetType = WidgetType> {
  type: K;
  /** A symbol of the kit's sprite. */
  icon: SymbolName;
  title: MessageKey;
  description: MessageKey;
  /** Size of a new widget, and the smallest it may get. */
  size: Size;
  min: Size;
  defaults: Settings<K>;
  /** Offered only while the mail module is on. */
  mail?: boolean;
}

type Kinds = { [K in WidgetType]: WidgetKind<K> };

export const KINDS: Kinds = {
  services: {
    type: "services",
    icon: "layout-grid",
    title: "widget.services",
    description: "widget.services.desc",
    size: { w: 8, h: 4 },
    min: { w: 3, h: 2 },
    defaults: { type: "services", title: "" },
  },
  recent: {
    type: "recent",
    icon: "history",
    title: "widget.recent",
    description: "widget.recent.desc",
    size: { w: 4, h: 4 },
    min: { w: 3, h: 2 },
    defaults: { type: "recent", title: "", limit: 6 },
  },
  analyses: {
    type: "analyses",
    icon: "chart-column",
    title: "widget.analyses",
    description: "widget.analyses.desc",
    size: { w: 4, h: 4 },
    min: { w: 3, h: 2 },
    defaults: { type: "analyses", title: "", limit: 5 },
  },
  analysis: {
    type: "analysis",
    icon: "presentation",
    title: "widget.analysis",
    description: "widget.analysis.desc",
    size: { w: 6, h: 5 },
    min: { w: 3, h: 3 },
    defaults: { type: "analysis", title: "", analysis_id: null },
  },
  mail: {
    type: "mail",
    icon: "mail",
    title: "widget.mail",
    description: "widget.mail.desc",
    size: { w: 4, h: 4 },
    min: { w: 3, h: 3 },
    defaults: { type: "mail", title: "", account_id: null, folder_id: null, unread_only: false, limit: 6 },
    mail: true,
  },
  note: {
    type: "note",
    icon: "sticky-note",
    title: "widget.note",
    description: "widget.note.desc",
    size: { w: 4, h: 3 },
    min: { w: 2, h: 2 },
    defaults: { type: "note", title: "", text: "" },
  },
  // One kind for every widget of the platform catalogue; which one it is, the widget says.
  catalog: {
    type: "catalog",
    icon: "list",
    title: "widget.catalog",
    description: "widget.catalog.desc",
    size: { w: 4, h: 4 },
    min: { w: 3, h: 2 },
    defaults: { type: "catalog", title: "", entry: "", widget_id: "" },
  },
};

/** The kinds the picker offers as such; catalogue widgets are offered one by one. */
export const KIND_ORDER: WidgetType[] = ["services", "recent", "analyses", "analysis", "mail", "note"];

export function kindOf(widget: Widget): WidgetKind {
  return KINDS[widget.type] as WidgetKind;
}

/** A new widget of a kind at the first free place, with its default settings and `extra`. */
export function createWidget<K extends WidgetType>(
  type: K,
  items: readonly Placed[],
  extra: Partial<Settings<K>> = {},
): Widget {
  const kind = KINDS[type] as WidgetKind<K>;
  const place = firstFree(items, kind.size);
  return { ...kind.defaults, ...extra, id: newId(items), ...place, ...kind.size } as Widget;
}
