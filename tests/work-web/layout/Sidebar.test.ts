import type { ConversationSummary } from "@/api/types";
import { groupByDay } from "@/layout/Sidebar";

function conv(id: string, updated: string): ConversationSummary {
  return { id, title: id, model: null, created_at: updated, updated_at: updated };
}

describe("groupByDay", () => {
  it("groups by local day and drops empty groups", () => {
    const now = new Date(2026, 10, 20, 15, 0);
    const groups = groupByDay(
      [
        conv("a", new Date(2026, 10, 20, 9, 0).toISOString()),
        conv("b", new Date(2026, 10, 19, 23, 0).toISOString()),
        conv("c", new Date(2026, 9, 1).toISOString()),
      ],
      now,
    );
    expect(groups.map((g) => [g.key, g.items.map((i) => i.id)])).toEqual([
      ["nav.today", ["a"]],
      ["nav.yesterday", ["b"]],
      ["nav.older", ["c"]],
    ]);
  });
});
