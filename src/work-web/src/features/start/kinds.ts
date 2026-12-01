// The kinds of widget a start page can hold: title, icon, sizes and the settings of a new one.
// work-bff accepts the same closed set (src/work-bff/work_bff/dashboard.py).

import {
  IconChartBar,
  IconHistory,
  IconLayoutGrid,
  IconMail,
  IconNote,
  IconPresentationAnalytics,
} from "@tabler/icons-react";

import type { Widget, WidgetOf, WidgetType } from "../../api/types";
import type { MessageKey } from "../../i18n";
import { firstFree, newId, type Placed, type Size } from "./grid";

type Settings<K extends WidgetType> = Omit<WidgetOf<K>, "id" | "x" | "y" | "w" | "h">;

export interface WidgetKind<K extends WidgetType = WidgetType> {
  type: K;
  icon: typeof IconMail;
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
    icon: IconLayoutGrid,
    title: "widget.services",
    description: "widget.services.desc",
    size: { w: 8, h: 4 },
    min: { w: 3, h: 2 },
    defaults: { type: "services", title: "" },
  },
  recent: {
    type: "recent",
    icon: IconHistory,
    title: "widget.recent",
    description: "widget.recent.desc",
    size: { w: 4, h: 4 },
    min: { w: 3, h: 2 },
    defaults: { type: "recent", title: "", limit: 6 },
  },
  analyses: {
    type: "analyses",
    icon: IconChartBar,
    title: "widget.analyses",
    description: "widget.analyses.desc",
    size: { w: 4, h: 4 },
    min: { w: 3, h: 2 },
    defaults: { type: "analyses", title: "", limit: 5 },
  },
  analysis: {
    type: "analysis",
    icon: IconPresentationAnalytics,
    title: "widget.analysis",
    description: "widget.analysis.desc",
    size: { w: 6, h: 5 },
    min: { w: 3, h: 3 },
    defaults: { type: "analysis", title: "", analysis_id: null },
  },
  mail: {
    type: "mail",
    icon: IconMail,
    title: "widget.mail",
    description: "widget.mail.desc",
    size: { w: 4, h: 4 },
    min: { w: 3, h: 3 },
    defaults: { type: "mail", title: "", account_id: null, folder_id: null, unread_only: false, limit: 6 },
    mail: true,
  },
  note: {
    type: "note",
    icon: IconNote,
    title: "widget.note",
    description: "widget.note.desc",
    size: { w: 4, h: 3 },
    min: { w: 2, h: 2 },
    defaults: { type: "note", title: "", text: "" },
  },
};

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
