import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";

import { keys } from "@/api/queries";
import type { McpServer, ModelList, Selection } from "@/api/types";
import { ConversationView } from "@/features/chat/ConversationView";
import { TurnProvider } from "@/features/chat/turns";
import { ToolChips, ToolsMenu, type ToolSelection } from "@/features/tools/ToolsMenu";
import { I18nProvider } from "@/i18n";

function server(overrides: Partial<McpServer> = {}): McpServer {
  return {
    id: "s1",
    title: "Web-Crawler",
    description: "",
    external: false,
    mode: "exchange",
    max_class: "internal",
    state: "connected",
    detail: "",
    default_on: true,
    personal_default: null,
    key_scope: null,
    tools: [{ name: "crawl", title: "Seite lesen", access: "read" }],
    ...overrides,
  };
}

const SERVERS = [server(), server({ id: "s2", title: "Vektorsuche", max_class: "professional_secret" })];

const MODELS: ModelList = {
  models: ["papaia-chat"],
  default: "papaia-chat",
  text_class: "internal",
  mail_class: "professional_secret",
};

const BOTH: Selection = { items: SERVERS.map((s) => ({ server_id: s.id, tools: null })) };

const WITHHELD =
  "Web-Crawler wird in diesem Gespräch nicht angeboten: Das Gespräch hat die Datenklasse „Berufsgeheimnis (§ 203 StGB)“, die Anbindung ist nur bis „Intern“ freigegeben.";

function client(models: ModelList = MODELS): QueryClient {
  const queries = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  queries.setQueryData(keys.models, models);
  queries.setQueryData(keys.mcpServers, { items: SERVERS, max_tools: 80, warn_tools: 40 });
  return queries;
}

function show(children: ReactNode, queries: QueryClient, locale: "de" | "en" = "de") {
  return render(
    <QueryClientProvider client={queries}>
      <I18nProvider locale={locale}>
        <MemoryRouter>{children}</MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

const selection: ToolSelection = { items: BOTH.items, save: async () => undefined };

describe("servers below the class of the conversation", () => {
  it("names the withheld server and the reason", () => {
    show(<ToolChips selection={selection} dataClass="professional_secret" />, client());
    expect(screen.getByText(WITHHELD)).toBeInTheDocument();
    expect(screen.queryByText(/^Vektorsuche wird/)).not.toBeInTheDocument();
  });

  it("says it in English", () => {
    show(<ToolChips selection={selection} dataClass="confidential" />, client(), "en");
    expect(
      screen.getByText(
        "Web-Crawler is not offered in this conversation: the conversation has the data class “Confidential”, and the connection is cleared only up to “Internal”.",
      ),
    ).toBeInTheDocument();
  });

  it("names nothing while every server takes the class", () => {
    show(<ToolChips selection={selection} dataClass="internal" />, client());
    expect(screen.queryByText(/nicht angeboten/)).not.toBeInTheDocument();
  });

  it("takes the class of typed text for a conversation that does not exist yet", () => {
    show(<ToolChips selection={selection} />, client({ ...MODELS, text_class: "professional_secret" }));
    expect(screen.getByText(WITHHELD)).toBeInTheDocument();
  });

  it("marks it in the menu, where it cannot be switched on but off", async () => {
    let chosen: Selection["items"] = [];
    const none: ToolSelection = { items: chosen, save: async (next) => void (chosen = next) };
    const { rerender } = show(<ToolsMenu selection={none} model={null} dataClass="confidential" />, client());
    await userEvent.click(screen.getByText("Werkzeuge"));
    const crawler = await screen.findByRole("switch", { name: "Web-Crawler" });
    expect(crawler).toBeDisabled();
    expect(screen.getByText("nicht angeboten: nur bis „Intern“ freigegeben")).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Vektorsuche" })).toBeEnabled();
    rerender(<></>);
    show(<ToolsMenu selection={selection} model={null} dataClass="confidential" />, client());
    await userEvent.click(screen.getByText("Werkzeuge"));
    expect(await screen.findByRole("switch", { name: "Web-Crawler" })).toBeEnabled();
  });

  it("names the writing tools a server that takes the conversation leaves out", async () => {
    const archive = server({
      id: "s3",
      title: "Ablage",
      max_class: "confidential",
      tools: [
        { name: "search", title: "Suchen", access: "read", max_class: "confidential" },
        { name: "tag", title: "Schlagwort anlegen", access: "write", max_class: "internal" },
        { name: "file", title: "Ablegen", access: "write", max_class: "confidential" },
      ],
    });
    const queries = client();
    queries.setQueryData(keys.mcpServers, { items: [archive], max_tools: 80, warn_tools: 40 });
    const on: ToolSelection = { items: [{ server_id: "s3", tools: null }], save: async () => undefined };
    const chips = show(<ToolChips selection={on} dataClass="confidential" />, queries);
    expect(
      screen.getByText(
        "In diesem Gespräch nicht angeboten bei Ablage: Schlagwort anlegen. Das Gespräch hat die Datenklasse „Vertraulich“, diese Aktionen sind nur für niedrigere Klassen freigegeben.",
      ),
    ).toBeInTheDocument();
    chips.unmount();

    // A tool switched off is not missed.
    const without: ToolSelection = { items: [{ server_id: "s3", tools: ["search"] }], save: on.save };
    const narrowed = show(<ToolChips selection={without} dataClass="confidential" />, queries);
    expect(screen.queryByText(/nicht angeboten/)).not.toBeInTheDocument();
    narrowed.unmount();

    show(<ToolsMenu selection={on} model={null} dataClass="confidential" />, queries);
    await userEvent.click(screen.getByText("Werkzeuge"));
    await userEvent.click(await screen.findByRole("button", { name: "Werkzeuge einzeln wählen …" }));
    const marked = screen.getAllByText("nicht angeboten: nur bis „Intern“ freigegeben");
    expect(marked).toHaveLength(1);
    expect(marked[0]?.closest("label")).toHaveTextContent("Schlagwort anlegen");
  });

  // The chat page, and the conversation beside an analysis or a mailbox, are this view.
  it("says it in the conversation", () => {
    const queries = client();
    queries.setQueryData(keys.me, {
      partner_name: "papaia",
      mcp: {},
      mail: { enabled: false },
      settings: { send_on_enter: true, show_reasoning: false },
    });
    queries.setQueryData(keys.selection("c1"), BOTH);
    queries.setQueryData(keys.conversation("c1"), {
      id: "c1",
      title: "Post",
      model: "papaia-chat",
      messages: [],
      data_class: "professional_secret",
    });
    const { container } = show(
      <TurnProvider>
        <ConversationView conversationId="c1" tools />
      </TurnProvider>,
      queries,
    );
    expect(within(container).getByText(WITHHELD)).toBeInTheDocument();
  });
});
