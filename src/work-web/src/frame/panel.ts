// The rows of the frame's module panel (kit shell.md §12): the person's newest 50 conversations,
// grouped by the kit's day periods in the zone work-bff groups its own rows in (WORK_TIME_ZONE,
// GET /api/v1/frame), labelled as work-bff labels them (frame/shell.py: label).

import { PANEL_PERIODS, panelGroupLabel, panelPeriod, type PanelPeriod } from "@papaia/kit";

import type { ConversationSummary } from "../api/types";

/** At most this many rows over all groups (the kit's MAX_PANEL_ROWS). */
export const MAX_PANEL_ROWS = 50;
const MAX_LABEL = 200;

export interface PanelRow {
  id: string;
  href: string;
  label: string;
}

export interface PanelGroup {
  period: PanelPeriod;
  /** The kit's fixed label of the period ("Heute", "Last 7 days", …). */
  label: string;
  rows: PanelRow[];
}

/**
 * A conversation's title as a label of the kit's shell: control characters become spaces, runs
 * of spaces one, at most 200 characters; `fallback` when nothing is left.
 */
export function rowLabel(title: string, fallback: string): string {
  const visible = Array.from(title, (char) => {
    const code = char.codePointAt(0) ?? 0;
    return code < 0x20 || code === 0x7f ? " " : char;
  }).join("");
  const words = visible.split(/\s+/).filter(Boolean).join(" ");
  return Array.from(words).slice(0, MAX_LABEL).join("").trim() || fallback;
}

/** The groups of the panel at `now`: newest first, at most 50 rows, empty periods left out. */
export function panelGroups(
  items: readonly ConversationSummary[],
  options: { now: Date; timeZone: string; lang: "de" | "en"; untitled: string },
): PanelGroup[] {
  const newest = [...items]
    .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))
    .slice(0, MAX_PANEL_ROWS);
  const byPeriod = new Map<PanelPeriod, PanelRow[]>(PANEL_PERIODS.map((period) => [period, []]));
  for (const item of newest) {
    const period = panelPeriod(new Date(item.updated_at), options.now, options.timeZone);
    byPeriod.get(period)?.push({ id: item.id, href: `/c/${item.id}`, label: rowLabel(item.title, options.untitled) });
  }
  return PANEL_PERIODS.flatMap((period) => {
    const rows = byPeriod.get(period) ?? [];
    return rows.length ? [{ period, label: panelGroupLabel(period, options.lang), rows }] : [];
  });
}
