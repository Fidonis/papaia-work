// Tool servers chosen automatically for each question (concept W2 §10.10).

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";

import { keys } from "@/api/queries";
import type { McpServer, Message, ModelList, Selection, ToolPick } from "@/api/types";
import { ConversationView } from "@/features/chat/ConversationView";
import { TurnProvider } from "@/features/chat/turns";
import { StartPage } from "@/features/start/StartPage";
import { connectServer } from "@/features/tools/connect";
import { ToolChips, ToolsMenu, type ToolSelection } from "@/features/tools/ToolsMenu";
import { I18nProvider } from "@/i18n";

vi.mock("@/features/tools/connect", () => ({ connectServer: vi.fn() }));

function server(id: string, title: string, overrides: Partial<McpServer> = {}): McpServer {
  return {
    id,
    title,
    description: "",
    external: false,
    mode: "exchange",
    max_class: "internal",
    state: "connected",
    detail: "",
    default_on: false,
    personal_default: null,
    key_scope: null,
    auto_pick: true,
    tools: [{ name: "search", title: "Suchen", access: "read" }],
    ...overrides,
  };
}

const CALC = server("builtin-calculation", "Rechnen", { auto_pick: false, default_on: true });
const CRM = server("s1", "CRM");
const FILES = server("s2", "Ablage", { default_on: true });

const MODELS: ModelList = {
  models: ["papaia-chat"],
  default: "papaia-chat",
  text_class: "internal",
  mail_class: "professional_secret",
};

function client(servers: McpServer[] = [CALC, CRM, FILES]): QueryClient {
  const queries = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  queries.setQueryData(keys.models, MODELS);
  queries.setQueryData(keys.mcpServers, { items: servers, max_tools: 80, warn_tools: 40 });
  return queries;
}

function show(children: ReactNode, queries: QueryClient) {
  return render(
    <QueryClientProvider client={queries}>
      <I18nProvider locale="de">
        <MemoryRouter>{children}</MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

const on = (...ids: string[]) => ids.map((server_id) => ({ server_id, tools: null }));

async function menu(selection: ToolSelection, servers?: McpServer[]) {
  show(<ToolsMenu selection={selection} model={null} />, client(servers));
  await userEvent.click(screen.getByText("Werkzeuge"));
}

describe("the tool menu with automatic choice", () => {
  it("switches the choice on and off", async () => {
    const save = vi.fn(async () => undefined);
    await menu({ items: on("s2"), auto: true, save });
    const automatic = await screen.findByRole("switch", { name: "Automatisch wählen" });
    expect(automatic).toBeChecked();
    await userEvent.click(automatic);
    expect(save).toHaveBeenCalledWith(on("s2"), false);
  });

  it("ends it when the person switches a server, not for the calculation tools", async () => {
    const save = vi.fn(async () => undefined);
    await menu({ items: on("builtin-calculation", "s2"), auto: true, save });
    await userEvent.click(await screen.findByRole("switch", { name: "CRM" }));
    expect(save).toHaveBeenLastCalledWith(on("builtin-calculation", "s2", "s1"), false);
    await userEvent.click(screen.getByRole("switch", { name: "Rechnen" }));
    expect(save).toHaveBeenLastCalledWith(on("s2"), true);
  });

  it("does not offer it where there is nothing to choose", async () => {
    await menu({ items: [], auto: true, save: async () => undefined }, [CALC]);
    expect(await screen.findByRole("switch", { name: "Rechnen" })).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Automatisch wählen" })).not.toBeInTheDocument();
  });

  it("says so above the input", () => {
    show(<ToolChips selection={{ items: [], auto: true, save: async () => undefined }} />, client());
    expect(screen.getByRole("list", { name: /./ })).toHaveTextContent("Automatisch");
  });
});

const picked = (overrides: Partial<ToolPick> = {}): ToolPick => ({
  server_id: "s1",
  title: "CRM",
  sign_in: false,
  ask: false,
  ...overrides,
});

const answer = (tool_picks: ToolPick[]): Message => ({
  id: "m2",
  role: "assistant",
  content: "Zwei Angebote sind offen.",
  reasoning: null,
  status: "complete",
  error: null,
  model: "papaia-chat",
  created_at: "2026-12-24T10:00:00Z",
  tool_picks,
});

function conversation(picks: ToolPick[], servers: McpServer[] = [CRM, FILES]) {
  const queries = client(servers);
  queries.setQueryData(keys.me, {
    partner_name: "papaia",
    mcp: {},
    mail: { enabled: false },
    settings: { send_on_enter: true, show_reasoning: false, auto_tools: true },
  });
  queries.setQueryData<Selection>(keys.selection("c1"), { items: on("s2"), auto: true });
  queries.setQueryData(keys.conversation("c1"), {
    id: "c1",
    title: "Angebote",
    model: "papaia-chat",
    messages: [{ ...answer([]), id: "m1", role: "user", content: "Was ist offen?" }, answer(picks)],
    data_class: "internal",
  });
  show(
    <TurnProvider>
      <ConversationView conversationId="c1" tools />
    </TurnProvider>,
    queries,
  );
  return queries;
}

describe("a conversation with automatic choice", () => {
  const signIn = server("s1", "CRM", { mode: "oauth", state: "sign_in", tools: [] });

  it("names what was chosen and shows it with what is switched on", () => {
    conversation([picked()]);
    expect(screen.getByText("Automatisch gewählt: CRM")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /CRM ausschalten/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Ablage ausschalten/ })).toBeInTheDocument();
  });

  it("asks for a sign-in once, with the card", () => {
    conversation([picked({ sign_in: true, ask: true })], [signIn, FILES]);
    expect(screen.getByText("Automatisch gewählt: CRM (Anmeldung nötig)")).toBeInTheDocument();
    expect(screen.getByText(/Nach der Anmeldung wird die Antwort neu erzeugt/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /CRM ausschalten/ })).not.toBeInTheDocument();
  });

  it("does not ask again for the next question", () => {
    conversation([picked({ sign_in: true, ask: false })], [signIn, FILES]);
    expect(screen.queryByText(/Nach der Anmeldung/)).not.toBeInTheDocument();
  });

  it("makes the answer again after the sign-in", async () => {
    vi.mocked(connectServer).mockResolvedValue({ result: "connected" } as Awaited<ReturnType<typeof connectServer>>);
    const fetched = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
      String(input).endsWith("/regenerate")
        ? new Response("", { status: 200 })
        : Response.json({ items: [CRM, FILES], max_tools: 80, warn_tools: 40 }),
    );
    conversation([picked({ sign_in: true, ask: true })], [signIn, FILES]);
    const card = screen.getByText(/Nach der Anmeldung/).closest<HTMLElement>(".tool-connect");
    await userEvent.click(within(card as HTMLElement).getByRole("button", { name: "Verbinden" }));
    await waitFor(() =>
      expect(fetched.mock.calls.map(([url]) => String(url))).toContain("/api/v1/conversations/c1/regenerate"),
    );
    fetched.mockRestore();
  });

  it.each(["the person went on without the server", "another answer is the last one"])(
    "does not make an answer again after a late sign-in once %s",
    async (meanwhile) => {
      let signedIn: () => void = () => undefined;
      vi.mocked(connectServer).mockReturnValue(
        new Promise((resolve) => {
          signedIn = () => resolve({ result: "connected" } as Awaited<ReturnType<typeof connectServer>>);
        }),
      );
      const fetched = vi
        .spyOn(globalThis, "fetch")
        .mockImplementation(async () => Response.json({ items: [CRM, FILES], max_tools: 80, warn_tools: 40 }));
      const queries = conversation([picked({ sign_in: true, ask: true })], [signIn, FILES]);
      await userEvent.click(screen.getByRole("button", { name: "Verbinden" }));
      if (meanwhile.startsWith("the person")) {
        await userEvent.click(screen.getByRole("button", { name: "Ohne diesen Server fortfahren" }));
      } else {
        const shown = queries.getQueryData<{ messages: Message[] }>(keys.conversation("c1"));
        const later = [{ ...answer([]), id: "m3", role: "user" as const }, { ...answer([]), id: "m4" }];
        act(() => {
          queries.setQueryData(keys.conversation("c1"), { ...shown, messages: [...(shown?.messages ?? []), ...later] });
        });
      }
      await waitFor(() => expect(screen.queryByRole("button", { name: "Verbinden" })).not.toBeInTheDocument());
      await act(async () => {
        signedIn();
        await new Promise((resolve) => setTimeout(resolve, 20));
      });
      const asked = fetched.mock.calls.map(([url]) => String(url));
      expect(asked).toContain("/api/v1/mcp/servers");
      expect(asked).not.toContain("/api/v1/conversations/c1/regenerate");
      fetched.mockRestore();
    },
  );
});

// Requests of the page, answered as work-bff would; returns the bodies sent to a path.
function requests(replies: Record<string, unknown>) {
  const fetched = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path in replies) return Response.json(replies[path]);
    return Response.json(init?.method === "PUT" ? JSON.parse(String(init.body)) : {});
  });
  return (path: string) =>
    fetched.mock.calls.filter(([url, init]) => String(url) === path && init?.body).map(([, init]) => JSON.parse(String(init?.body)));
}

describe("what was chosen is for its answer only", () => {
  afterEach(() => vi.restoreAllMocks());

  it("is not switched on by changing the calculation tools", async () => {
    const sent = requests({});
    const queries = conversation([picked()], [CALC, CRM, FILES]);
    queries.setQueryData<Selection>(keys.selection("c1"), { items: on("builtin-calculation", "s2"), auto: true });
    await userEvent.click(await screen.findByRole("button", { name: "Rechnen ausschalten" }));
    expect(sent("/api/v1/conversations/c1/servers")).toEqual([{ items: on("s2"), auto: true }]);
  });

  it("is switched on when the person takes the choice over", async () => {
    const sent = requests({});
    conversation([picked()]);
    await userEvent.click(screen.getByRole("button", { name: "Ablage ausschalten" }));
    expect(sent("/api/v1/conversations/c1/servers")).toEqual([{ items: on("s1"), auto: false }]);
  });

  it("ends with the choice where it does not fit beside what is switched on", async () => {
    const puts: Selection[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      if (init?.method !== "PUT") return Response.json({ items: [CRM, FILES], max_tools: 80, warn_tools: 40 });
      const body = JSON.parse(String(init.body)) as Selection;
      puts.push(body);
      if (body.items.length < 2) return Response.json(body);
      const refusal = {
        type: "https://schemas.papaia.dev/errors/invalid_input",
        title: "-",
        status: 422,
        code: "WORK-MCP-002",
        class: "invalid_input",
        message: "-",
        hint: "-",
        correlation_id: "work-test-0001",
        retryable: false,
      };
      return new Response(JSON.stringify(refusal), {
        status: 422,
        headers: { "content-type": "application/problem+json" },
      });
    });
    conversation([picked()]);
    await userEvent.click(screen.getByText("Werkzeuge"));
    const automatic = await screen.findByRole("switch", { name: "Automatisch wählen" });
    await userEvent.click(automatic);
    await waitFor(() =>
      expect(puts).toEqual([
        { items: on("s2", "s1"), auto: false },
        { items: on("s2"), auto: false },
      ]),
    );
    expect(automatic).not.toBeChecked();
    expect(screen.queryByText("Die Auswahl konnte nicht gespeichert werden.")).not.toBeInTheDocument();
  });

  it("does not save a server without a switch as off", async () => {
    const waiting = server("s2", "Ablage", { default_on: true, mode: "oauth", state: "sign_in", tools: [] });
    const servers = [CRM, waiting];
    const sent = requests({
      "/api/v1/me/settings": { auto_tools: true },
      "/api/v1/mcp/servers": { items: servers, max_tools: 80, warn_tools: 40 },
    });
    await menu({ items: on("s1"), auto: true, save: async () => undefined }, servers);
    await userEvent.click(await screen.findByRole("button", { name: "Als Standard für neue Gespräche speichern" }));
    await waitFor(() => expect(sent("/api/v1/me/mcp-defaults")).toEqual([{ items: { s1: true } }]));
  });

  it("leaves the person's default of the choice alone where no switch is shown", async () => {
    const fetched = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async () => Response.json({ items: [CALC], max_tools: 80, warn_tools: 40 }));
    await menu({ items: on("builtin-calculation"), auto: false, save: async () => undefined }, [CALC]);
    await userEvent.click(await screen.findByRole("button", { name: "Als Standard für neue Gespräche speichern" }));
    // The list is read again once everything is saved.
    await waitFor(() => expect(fetched.mock.calls.map(([url]) => String(url))).toContain("/api/v1/mcp/servers"));
    expect(fetched.mock.calls.map(([url]) => String(url))).not.toContain("/api/v1/me/settings");
  });

  it("is not saved as the person's default, nor is what is merely off", async () => {
    const WIKI = server("s3", "Wiki");
    const servers = [CALC, CRM, FILES, WIKI];
    const sent = requests({
      "/api/v1/me/settings": { auto_tools: true },
      "/api/v1/mcp/servers": { items: servers, max_tools: 80, warn_tools: 40 },
    });
    await menu({ items: on("s1"), auto: true, picked: ["s1"], save: async () => undefined }, servers);
    await userEvent.click(await screen.findByRole("button", { name: "Als Standard für neue Gespräche speichern" }));
    await waitFor(() => expect(sent("/api/v1/me/settings")).toEqual([{ auto_tools: true }]));
    // "Ablage" is on by default: switched off here, new conversations start without it.
    expect(sent("/api/v1/me/mcp-defaults")).toEqual([{ items: { "builtin-calculation": false, s2: false } }]);
  });
});

describe("a conversation started from the start page", () => {
  afterEach(() => vi.restoreAllMocks());

  async function start(before: () => Promise<void> = async () => undefined) {
    const sent = requests({ "/api/v1/conversations": { id: "c9", title: "", model: "papaia-chat" } });
    const queries = client();
    queries.setQueryData(keys.me, {
      name: "Anna Beispiel",
      partner_name: "papaia",
      mcp: {},
      mail: { enabled: false },
      settings: { send_on_enter: true, default_model: null, auto_tools: true },
    });
    show(
      <TurnProvider>
        <StartPage />
      </TurnProvider>,
      queries,
    );
    await before();
    await userEvent.type(screen.getByRole("textbox"), "Was ist offen?{Enter}");
    await waitFor(() => expect(sent("/api/v1/conversations")).toHaveLength(1));
    return sent("/api/v1/conversations")[0] as Record<string, unknown>;
  }

  it("names no servers while the person chose none, so the choice applies", async () => {
    expect(await start()).toEqual({});
  });

  it("names what the person chose", async () => {
    const body = await start(async () => {
      await userEvent.click(screen.getByText("Werkzeuge"));
      await userEvent.click(await screen.findByRole("switch", { name: "CRM" }));
    });
    expect(body).toEqual({ servers: on("builtin-calculation", "s2", "s1"), auto_tools: false });
  });
});
