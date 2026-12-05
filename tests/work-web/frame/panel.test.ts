import { MAX_PANEL_ROWS, panelGroups, rowLabel } from "@/frame/panel";
import type { ConversationSummary } from "@/api/types";

function conversation(id: string, updated_at: string, title = id): ConversationSummary {
  return { id, title, model: null, created_at: updated_at, updated_at };
}

// 00:30 on 8 March 2026 in Europe/Berlin, still 7 March in UTC.
const NOW = new Date("2026-03-07T23:30:00Z");
const OPTIONS = { now: NOW, lang: "de" as const, untitled: "Unbenanntes Gespräch" };

describe("the panel's rows", () => {
  it("group across midnight by the configured zone", () => {
    const items = [
      conversation("after-midnight", "2026-03-07T23:10:00Z"),
      conversation("before-midnight", "2026-03-07T22:50:00Z"),
      conversation("tuesday", "2026-03-03T09:00:00Z"),
      conversation("february", "2026-02-01T08:00:00Z"),
    ];
    const berlin = panelGroups(items, { ...OPTIONS, timeZone: "Europe/Berlin" });
    expect(berlin.map((g) => [g.label, g.rows.map((r) => r.id)])).toEqual([
      ["Heute", ["after-midnight"]],
      ["Gestern", ["before-midnight"]],
      ["Letzte 7 Tage", ["tuesday"]],
      ["Älter", ["february"]],
    ]);
    const utc = panelGroups(items, { ...OPTIONS, timeZone: "UTC" });
    expect(utc.map((g) => [g.period, g.rows.length])).toEqual([
      ["today", 2],
      ["week", 1],
      ["older", 1],
    ]);
  });

  it("show the newest 50, newest first, each once", () => {
    const items = Array.from({ length: 60 }, (_, i) =>
      conversation(`c${i}`, new Date(NOW.getTime() - i * 60_000).toISOString()),
    ).reverse();
    const rows = panelGroups(items, { ...OPTIONS, timeZone: "Europe/Berlin" }).flatMap((g) => g.rows);
    expect(rows).toHaveLength(MAX_PANEL_ROWS);
    expect(rows[0]).toEqual({ id: "c0", href: "/c/c0", label: "c0" });
    expect(new Set(rows.map((r) => r.id)).size).toBe(MAX_PANEL_ROWS);
  });

  it("take an English label for each group", () => {
    const groups = panelGroups([conversation("a", "2026-03-01T10:00:00Z")], {
      ...OPTIONS,
      lang: "en",
      timeZone: "Europe/Berlin",
    });
    expect(groups.map((g) => g.label)).toEqual(["Last 7 days"]);
  });

  it("are labelled as work-bff labels them", () => {
    expect(rowLabel("  Bericht\t\u0007 Q1 \n", "x")).toBe("Bericht Q1");
    expect(rowLabel(" \u0000 ", "Unbenanntes Gespräch")).toBe("Unbenanntes Gespräch");
    expect(Array.from(rowLabel("ä".repeat(250), "x"))).toHaveLength(200);
  });
});
