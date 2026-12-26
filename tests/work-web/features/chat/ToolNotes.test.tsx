import { render, screen } from "@testing-library/react";

import type { ToolPick } from "@/api/types";
import { ToolNotes } from "@/features/chat/ToolNotes";
import { I18nProvider } from "@/i18n";

function note(overrides: Partial<ToolPick>): ToolPick {
  return { server_id: "crm", title: "Kundenverwaltung", sign_in: false, ask: false, ...overrides };
}

function setup(picks: ToolPick[], locale: "de" | "en" = "de") {
  render(
    <I18nProvider locale={locale}>
      <ToolNotes picks={picks} />
    </I18nProvider>,
  );
}

describe("ToolNotes", () => {
  it("says why a server was not offered", () => {
    setup([
      note({ reason: "class_too_high" }),
      note({ server_id: "wiki", title: "Wiki", reason: "no_access" }),
    ]);
    expect(
      screen.getByText(
        "Nicht angeboten: Kundenverwaltung (für die Datenklasse dieses Gesprächs nicht zugelassen), Wiki (kein Zugriff)",
      ),
    ).toBeInTheDocument();
  });

  it("names an unreachable map once, in English too", () => {
    setup([note({ server_id: "", title: "", reason: "map_unreachable" })], "en");
    expect(screen.getByText("The knowledge map is not reachable. No tool servers are offered.")).toBeInTheDocument();
  });

  it("counts the servers it does not list and says when the map has not approved the workplace", () => {
    setup([
      note({ reason: "no_access" }),
      { server_id: "", title: "", sign_in: false, ask: false, reason: "more", count: 6 },
    ]);
    expect(screen.getByText("Nicht angeboten: Kundenverwaltung (kein Zugriff), und 6 weitere")).toBeInTheDocument();
  });

  it("names a refusal of the map on its own", () => {
    setup([note({ server_id: "", title: "", reason: "map_refused" })], "en");
    expect(screen.getByText(/has not approved this workplace/)).toBeInTheDocument();
  });
});
