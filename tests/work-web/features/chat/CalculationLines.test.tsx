import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";

import { keys } from "@/api/queries";
import type { McpServer, ToolLine } from "@/api/types";
import { ToolLines } from "@/features/chat/ToolLines";
import { HelpPage } from "@/features/help/HelpPage";
import { ToolSettings } from "@/features/settings/ToolSettings";
import { CALCULATION_ID, toolTitle } from "@/features/tools/builtin";
import { ToolChips } from "@/features/tools/ToolsMenu";
import { I18nProvider } from "@/i18n";

const SERVER: McpServer = {
  id: CALCULATION_ID,
  title: "Rechnen",
  description: "",
  external: false,
  mode: "none",
  max_class: "professional_secret",
  state: "connected",
  detail: "",
  default_on: true,
  personal_default: null,
  key_scope: null,
  tools: [{ name: "calculate", title: "Berechnen", access: "read" }],
};

const LINE: ToolLine = {
  id: "t1",
  server_id: CALCULATION_ID,
  server: "Rechnen",
  tool: "calculate",
  title: "Berechnen",
  access: "read",
  external: false,
  data_class: "public",
  status: "done",
  error: null,
  arguments: { expression: "0.1+0.2" },
  action_id: null,
  sources: null,
  calculation: { result: "0.3", input: "0.1 + 0.2", exact: true },
};

function show(children: ReactNode, locale: "de" | "en" = "de", items: McpServer[] = [SERVER]) {
  const queries = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  queries.setQueryData(keys.me, { partner_name: "papaia", mcp: {}, mail: { enabled: false } });
  queries.setQueryData(keys.models, { models: [], default: null, text_class: "internal", mail_class: "internal" });
  queries.setQueryData(keys.mcpServers, { items, max_tools: 80, warn_tools: 40 });
  return render(
    <QueryClientProvider client={queries}>
      <I18nProvider locale={locale}>
        <MemoryRouter>{children}</MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("the line of a calculation", () => {
  it.each([
    ["de", "Werkzeug: Rechnen · Berechnen", "Ergebnis"],
    ["en", "Tool: Calculation · Calculate", "Result"],
  ] as const)("names the tool and shows input and result (%s)", (locale, label, heading) => {
    show(<ToolLines conversationId="c1" tools={[LINE]} busy={false} />, locale);
    expect(screen.getByText(label)).toBeInTheDocument();
    expect(screen.getByText(heading)).toBeInTheDocument();
    expect(screen.getByText("0.1 + 0.2")).toBeInTheDocument();
    expect(screen.getByText("0.3")).toBeInTheDocument();
    // It brings no data of a class of its own.
    expect(screen.queryByText("public")).not.toBeInTheDocument();
  });

  it("has a title in both languages for every tool, and leaves those of servers alone", () => {
    const keysOf = (key: string) => key;
    for (const name of ["calculate", "date_calculate", "convert_unit", "aggregate_table"]) {
      expect(toolTitle(CALCULATION_ID, { name, title: "x" }, keysOf)).toBe(`tools.calculation.${name}`);
    }
    expect(toolTitle("other", { name: "calculate", title: "Fremd" }, keysOf)).toBe("Fremd");
  });
});

describe("the entry in the lists", () => {
  it("is named in the language of the page and can be switched off", () => {
    const selection = { items: [{ server_id: CALCULATION_ID, tools: null }], save: async () => undefined };
    show(<ToolChips selection={selection} dataClass="professional_secret" />, "en");
    expect(screen.getByText("Calculation")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Switch off Calculation" })).toBeInTheDocument();
  });

  it("says in the settings that it is built in", () => {
    show(<ToolSettings credentials={false} />);
    const row = screen.getByRole("rowheader", { name: "Rechnen" }).closest("tr")!;
    expect(within(row).getByText("eingebaut, nichts verlässt den Arbeitsplatz")).toBeInTheDocument();
  });

  it("is explained in the help where it is offered", () => {
    const { unmount } = show(<HelpPage />, "en");
    expect(screen.getByRole("heading", { name: "Calculation" })).toBeInTheDocument();
    unmount();
    show(<HelpPage />, "en", []);
    expect(screen.queryByRole("heading", { name: "Calculation" })).not.toBeInTheDocument();
  });
});
