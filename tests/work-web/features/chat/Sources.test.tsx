import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, renderHook, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";

import { keys } from "@/api/queries";
import type { McpServer, ToolLine } from "@/api/types";
import { MessageView, type ViewMessage } from "@/features/chat/MessageView";
import { answerSources, sourcesBefore, webAddress } from "@/features/chat/Sources";
import { HelpPage } from "@/features/help/HelpPage";
import { ToolChips, useDraftTools, type ToolSelection } from "@/features/tools/ToolsMenu";
import { I18nProvider } from "@/i18n";

const MINISTRY = { title: "Bundesministerium", url: "https://www.bund.de/haushalt" };
const NEWS = { title: "Nachrichten", url: "http://news.example.org/a" };

function search(overrides: Partial<ToolLine> = {}): ToolLine {
  return {
    id: "t1",
    server_id: "w",
    server: "Websuche",
    tool: "web_search",
    title: "Im Web suchen",
    access: "read",
    external: false,
    data_class: "internal",
    status: "done",
    error: null,
    arguments: { query: "Haushalt 2027" },
    action_id: null,
    sources: [MINISTRY, NEWS],
    ...overrides,
  };
}

function answer(content: string, tools: ToolLine[] = [search()]): ViewMessage {
  return { id: "m1", role: "assistant", content, reasoning: null, status: "complete", error: null, model: null, tools };
}

function show(children: ReactNode, queries = new QueryClient(), locale: "de" | "en" = "de") {
  return render(
    <QueryClientProvider client={queries}>
      <I18nProvider locale={locale}>
        <MemoryRouter>{children}</MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

const view = (message: ViewMessage) => (
  <MessageView conversationId="c1" message={message} partnerName="papaia" isLast busy={false} />
);

describe("an answer that searched the web", () => {
  it("lists title and address of what the search returned and numbers the cited statements", () => {
    const text = `Der Haushalt steht ([Quelle](${NEWS.url})), sagt das [Ministerium](${MINISTRY.url}).`;
    const { container } = show(view(answer(`${text} Siehe [dort](https://invented.example/).`)));

    const list = screen.getByRole("region", { name: "Quellen" });
    const links = within(list).getAllByRole("link");
    expect(links.map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
      [NEWS.title, NEWS.url],
      [MINISTRY.title, MINISTRY.url],
    ]);
    expect(links[0]).toHaveAttribute("rel", "noopener noreferrer nofollow");
    expect(within(list).getByText(MINISTRY.url)).toBeInTheDocument();

    const cited = container.querySelectorAll(".md a");
    // "Quelle" becomes the number, a text of its own keeps it; an invented address gets none.
    expect([...cited].map((a) => a.textContent)).toEqual(["[1]", "Ministerium[2]", "dort"]);
  });

  it("shows the sent terms on the collapsed line, also of a failed search", () => {
    show(view(answer("", [search({ status: "failed", error: "PK-RATE-001", error_class: "rate_limited", sources: [] })])));
    expect(screen.getByText("Gesucht: „Haushalt 2027“").closest("summary")).not.toBeNull();
    expect(screen.queryByRole("region", { name: "Quellen" })).not.toBeInTheDocument();
  });

  it("links nothing but http and https", () => {
    for (const url of ["javascript:alert(1)", "data:text/html,x", "//a.example", "https://a.de@b.example/", "no url"]) {
      expect(webAddress(url)).toBeNull();
    }
    const unsafe = search({ sources: [{ title: "x", url: "javascript:alert(1)" }] });
    expect(answerSources({ tools: [unsafe], content: "" }, [])).toEqual({ cited: [], searched: [] });
  });

  it("lists an earlier source again only where the answer cites exactly it", () => {
    const before = sourcesBefore([{ tools: [search()] }, { tools: [] }]);
    expect(before).toEqual([[], [MINISTRY, NEWS]]);
    const content = `Wie gesagt ([1](${MINISTRY.url})). Anderes: ${NEWS.url}-mehr`;
    expect(answerSources({ tools: [], content }, before[1] ?? [])).toEqual({ cited: [MINISTRY], searched: [] });
  });

  it("does not call a hit the answer does not cite a source", () => {
    const { unmount } = show(view(answer("Dazu habe ich nichts gefunden.")));
    expect(screen.queryByRole("region", { name: "Quellen" })).not.toBeInTheDocument();
    const list = screen.getByRole("region", { name: "Durchsucht, in der Antwort nicht genannt" });
    expect(within(list).getAllByRole("link").map((a) => a.textContent)).toEqual([MINISTRY.title, NEWS.title]);
    unmount();

    show(view(answer(`Siehe [1](${NEWS.url}).`)));
    expect(within(screen.getByRole("region", { name: "Quellen" })).getAllByRole("listitem")).toHaveLength(1);
    expect(within(screen.getByRole("region", { name: /^Durchsucht/ })).getByText(MINISTRY.title)).toBeInTheDocument();
  });
});

function server(overrides: Partial<McpServer> = {}): McpServer {
  return {
    id: "w",
    title: "Websuche",
    description: "",
    external: false,
    mode: "exchange",
    max_class: "internal",
    state: "connected",
    detail: "",
    default_on: true,
    personal_default: null,
    web_search: true,
    key_scope: null,
    tools: [{ name: "web_search", title: "Im Web suchen", access: "read" }],
    ...overrides,
  };
}

function client(web: McpServer): QueryClient {
  const queries = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  queries.setQueryData(keys.me, { partner_name: "papaia", mcp: {}, mail: { enabled: false } });
  queries.setQueryData(keys.models, { models: [], default: null, text_class: "internal", mail_class: "internal" });
  queries.setQueryData(keys.mcpServers, { items: [web], max_tools: 80, warn_tools: 40 });
  return queries;
}

const NONE: ToolSelection = { items: [], save: async () => undefined };
const OFF =
  "Die Websuche ist in diesem Gespräch aus: Das Gespräch hat die Datenklasse „Vertraulich“, die Websuche ist nur bis „Intern“ freigegeben. Suchbegriffe verlassen die Installation.";

describe("the web search above its class", () => {
  it("says why it is off, also where the conversation did not start with it", () => {
    show(<ToolChips selection={NONE} dataClass="confidential" />, client(server()));
    expect(screen.getByText(OFF)).toBeInTheDocument();
  });

  it("says nothing while the class is taken or where it is off by default", () => {
    const { rerender } = show(<ToolChips selection={NONE} dataClass="internal" />, client(server()));
    expect(screen.queryByText(/Websuche ist in diesem Gespräch aus/)).not.toBeInTheDocument();
    rerender(<></>);
    show(<ToolChips selection={NONE} dataClass="confidential" />, client(server({ default_on: false, new_off: true })));
    expect(screen.queryByText(/Websuche ist in diesem Gespräch aus/)).not.toBeInTheDocument();
  });
});

describe("a conversation started from the start page", () => {
  const draft = (queries: QueryClient) =>
    renderHook(() => useDraftTools(), {
      wrapper: ({ children }) => <QueryClientProvider client={queries}>{children}</QueryClientProvider>,
    }).result.current;

  it("starts with the search, and leaves the choice to work-bff until the list is there", () => {
    expect(draft(client(server()))).toMatchObject({ items: [{ server_id: "w", tools: null }], pending: false });
    vi.stubGlobal("fetch", () => new Promise(() => undefined));
    expect(draft(new QueryClient())).toMatchObject({ items: [], pending: true });
    vi.unstubAllGlobals();
  });
});

describe("the help", () => {
  it.each([
    ["de", "Websuche", /gehen an externe Suchmaschinen.*nichts ein, was höher/],
    ["en", "Web search", /go to external search engines.*type nothing that belongs to a higher class/],
  ] as const)("explains the web search where it is offered (%s)", (locale, title, text) => {
    show(<HelpPage />, client(server()), locale);
    expect(screen.getByRole("heading", { name: title })).toBeInTheDocument();
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it("says nothing about it without one", () => {
    show(<HelpPage />, client(server({ web_search: false })));
    expect(screen.queryByRole("heading", { name: "Websuche" })).not.toBeInTheDocument();
  });
});
