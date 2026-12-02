import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";

import { keys } from "@/api/queries";
import type { Me, WidgetOf } from "@/api/types";
import { StartProvider } from "@/features/start/parts";
import { ServicesWidget } from "@/features/start/widgets/ServicesWidget";
import { I18nProvider } from "@/i18n";

const widget: WidgetOf<"services"> = { id: "s", type: "services", title: "", x: 0, y: 0, w: 12, h: 3 };

function setup(me: Partial<Me>, focusComposer = vi.fn()) {
  const client = new QueryClient();
  client.setQueryData(keys.me, {
    partner_name: "papaia",
    me_url: null,
    mail: { enabled: false },
    ...me,
  } as Me);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale="de">
        <MemoryRouter>
          <StartProvider value={{ focusComposer }}>
            <ServicesWidget widget={widget} titleId="w-s" editing={false} tools={null} onChange={vi.fn()} />
          </StartProvider>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
  return focusComposer;
}

describe("ServicesWidget", () => {
  it("shows the areas as the kit's module tiles, each with one target named by its title", async () => {
    const focusComposer = setup({});
    const tiles = screen.getAllByRole("listitem");
    expect(tiles.map((tile) => tile.className)).toEqual(["pk-tile", "pk-tile", "pk-tile"]);
    expect(tiles[0]?.parentElement).toHaveClass("pk-tiles");

    const analyses = within(tiles[1] as HTMLElement);
    expect(analyses.getByRole("heading", { level: 3, name: "Analysen" })).toHaveClass("pk-tile-name");
    expect(analyses.getByRole("link", { name: "Analysen" })).toHaveAttribute("href", "/analyses");
    expect(analyses.getByText("Eigene Tabellen auswerten")).toHaveClass("pk-tile-purpose");
    expect(tiles[1]?.querySelector(".pk-tile-go svg")).toHaveAttribute("data-pk-symbol", "go");

    // The new conversation is a button: it moves the focus into the prompt box.
    await userEvent.click(screen.getByRole("button", { name: "Neues Gespräch" }));
    expect(focusComposer).toHaveBeenCalledOnce();
    expect(screen.getByRole("link", { name: "Einstellungen" })).toHaveAttribute("href", "/settings");
  });

  it("adds the mailbox and papaia Me, which opens in a new tab and says so", () => {
    setup({ mail: { enabled: true } as Me["mail"], me_url: "https://me.example.org/" });
    expect(screen.getByRole("link", { name: "Post" })).toHaveAttribute("href", "/mail");
    const me = screen.getByRole("link", { name: "papaia Me (öffnet in neuem Tab)" });
    expect(me).toHaveAttribute("target", "_blank");
    expect(me).toHaveAttribute("rel", "noopener noreferrer");
    expect(me.closest("li")?.querySelector(".pk-tile-go svg")).toHaveAttribute("data-pk-symbol", "external-link");
  });
});
