// /c: the list loaded page by page and the search over the own conversations; the message a
// result leads to (ConversationView.tsx).

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router";

import { DEFAULT_SETTINGS, keys } from "@/api/queries";
import type { Conversation, ConversationSummary, Me, ModelList, SearchHit } from "@/api/types";
import { ChatPage } from "@/features/chat/ChatPage";
import { ConversationsPage, DeletePage } from "@/features/chat/ConversationPages";
import { TurnProvider } from "@/features/chat/turns";
import { I18nProvider, type Locale } from "@/i18n";

import { FRAME } from "../../frame/fixture";

const AT = "2026-02-01T08:00:00Z";
// Markup a person or a model wrote stays text.
const MARKUP = '<img src="x" onerror="alert(1)"> **fett** ';

function summary(id: string, title: string): ConversationSummary {
  return { id, title, model: null, created_at: AT, updated_at: AT };
}

function hit(id: string, title: string, message_id: string | null = null, snippet: SearchHit["snippet"] = []): SearchHit {
  return { ...summary(id, title), message_id, role: message_id ? "assistant" : null, snippet };
}

const FOUND = hit("c1", "Konzert", "m2", [
  { text: MARKUP, match: false },
  { text: "Zauberflöte", match: true },
  { text: " …", match: false },
]);

interface Request {
  method: string;
  url: string;
  body: { query?: string; page_token?: string | null } | undefined;
}

let requests: Request[];
let client: QueryClient;

/** The observers of the end of a list; `reach` scrolls it into view. */
let observed: ((entries: { isIntersecting: boolean }[]) => void)[];

function reach() {
  act(() => {
    for (const callback of [...observed]) callback([{ isIntersecting: true }]);
  });
}

class Observer {
  constructor(private readonly callback: (entries: { isIntersecting: boolean }[]) => void) {}
  observe() {
    observed.push(this.callback);
  }
  disconnect() {
    observed = observed.filter((callback) => callback !== this.callback);
  }
}

function Where() {
  const { pathname, search, hash } = useLocation();
  return <div data-testid="where">{`${pathname}${search}${hash}`}</div>;
}

interface Setup {
  /** What /c/:id shows; the conversation itself where not said. */
  chat?: ReactNode;
  path?: string;
  locale?: Locale;
  answer: (request: Request) => Response | Promise<Response>;
}

function setup({ path = "/c", locale = "de", answer, chat = <Link to="/c">Zurück</Link> }: Setup) {
  requests = [];
  observed = [];
  vi.stubGlobal("IntersectionObserver", Observer);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      const request: Request = {
        method: init.method ?? "GET",
        url,
        body: init.body ? (JSON.parse(String(init.body)) as Request["body"]) : undefined,
      };
      requests.push(request);
      return answer(request);
    }),
  );
  client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.frame(locale), FRAME);
  client.setQueryData(keys.me, { csrf_token: "t", partner_name: "papaia", settings: DEFAULT_SETTINGS } as Me);
  client.setQueryData<ModelList>(keys.models, { models: ["m"], default: "m" });
  const view = (
    <QueryClientProvider client={client}>
      <I18nProvider locale={locale}>
        <TurnProvider>
          <MemoryRouter initialEntries={[path]}>
            <Routes>
              <Route path="/c" element={<ConversationsPage />} />
              <Route path="/c/:id" element={chat} />
              <Route path="/c/:id/delete" element={<DeletePage />} />
              <Route path="*" element={null} />
            </Routes>
            <Where />
          </MemoryRouter>
        </TurnProvider>
      </I18nProvider>
    </QueryClientProvider>
  );
  return render(view);
}

/** Two pages of the list, and one result for any query but "nichts". */
function server(request: Request): Response {
  if (request.method === "POST") {
    const items = request.body?.query === "nichts" ? [] : [FOUND];
    return Response.json({ items, next_page_token: null });
  }
  const second = request.url.includes("page_token=next");
  return Response.json(
    second
      ? { items: [summary("c2", "Protokoll")], next_page_token: null }
      : { items: [summary("c1", "Konzert")], next_page_token: "next" },
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const field = () => screen.getByRole("searchbox", { name: "Gespräche durchsuchen" });
const listed = () => requests.filter((r) => r.method === "GET" && r.url.startsWith("/api/v1/conversations?"));
const searched = () => requests.filter((r) => r.url === "/api/v1/conversations/search");

describe("the list of all conversations", () => {
  it("loads the next page when its end is scrolled into view", async () => {
    setup({ answer: server });
    await screen.findByRole("link", { name: "Konzert" });
    expect(listed().map((r) => r.url)).toEqual(["/api/v1/conversations?sort=updated&order=desc&limit=50"]);

    reach();

    await screen.findByRole("link", { name: "Protokoll" });
    expect(listed()[1]!.url).toBe("/api/v1/conversations?sort=updated&order=desc&limit=50&page_token=next");
    expect(screen.getByRole("link", { name: "Konzert" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Weitere laden" })).not.toBeInTheDocument();
  });

  it("loads the next page with the keyboard", async () => {
    setup({ answer: server });
    const more = await screen.findByRole("button", { name: "Weitere laden" });
    more.focus();
    await userEvent.keyboard("{Enter}");
    await screen.findByRole("link", { name: "Protokoll" });
  });

  it("asks the server for another order", async () => {
    setup({ answer: server });
    await screen.findByRole("link", { name: "Konzert" });
    await userEvent.click(screen.getByRole("button", { name: "Nach Gespräch sortieren" }));
    await waitFor(() =>
      expect(listed().at(-1)!.url).toBe("/api/v1/conversations?sort=title&order=asc&limit=50"),
    );
    // The table stays while the other order loads, with its header.
    const header = screen.getByRole("button", { name: "Nach Gespräch sortieren" }).closest("th");
    expect(header).toHaveAttribute("aria-sort", "ascending");
  });

  it("offers to start over after a page that failed, and does not ask again by itself", async () => {
    let broken = true;
    setup({
      answer: (request) =>
        request.url.includes("page_token=") && broken
          ? new Response(null, { status: 422 })
          : server(request),
    });
    await screen.findByRole("link", { name: "Konzert" });

    reach();
    const retry = await screen.findByRole("button", { name: "Erneut versuchen" });
    reach();
    expect(listed()).toHaveLength(2);

    broken = false;
    await userEvent.click(retry);
    await userEvent.click(await screen.findByRole("button", { name: "Weitere laden" }));
    await screen.findByRole("link", { name: "Protokoll" });
  });
});

describe("the search over the own conversations", () => {
  it("shows the place that matches as text and leads to it", async () => {
    setup({ answer: server });
    await screen.findByRole("link", { name: "Konzert" });

    await userEvent.type(field(), "zauberflöte");

    const results = await screen.findByRole("list", { name: "Suchergebnisse" });
    expect(results).toHaveTextContent(`papaia: ${MARKUP}Zauberflöte …`, { normalizeWhitespace: false });
    expect(results.querySelector("img")).toBeNull();
    expect(results.querySelector("mark")).toHaveTextContent("Zauberflöte");
    expect(within(results).getByRole("link", { name: "Konzert" })).toHaveAttribute("href", "/c/c1#m-m2");
    expect(screen.getByRole("status")).toHaveTextContent("Angezeigte Treffer: 1");
    // The table gives way to the results.
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("sends the terms in the body and keeps them out of every address", async () => {
    setup({ answer: server });
    await screen.findByRole("link", { name: "Konzert" });

    await userEvent.type(field(), "Zauberflöte{Enter}");
    await screen.findByRole("list", { name: "Suchergebnisse" });

    // Typed in one go: searched once, not once a character.
    expect(searched().map((r) => [r.method, r.body?.query])).toEqual([["POST", "Zauberflöte"]]);
    for (const request of requests) expect(decodeURIComponent(request.url)).not.toContain("Zauber");
    expect(screen.getByTestId("where")).toHaveTextContent(/^\/c$/);
    expect(field()).not.toHaveAttribute("name");
  });

  it("searches a single character only with Enter, and Escape clears it", async () => {
    setup({ answer: server });
    await screen.findByRole("link", { name: "Konzert" });

    await userEvent.type(field(), "q");
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(searched()).toHaveLength(0);

    await userEvent.keyboard("{Enter}");
    await screen.findByRole("list", { name: "Suchergebnisse" });
    expect(searched().map((r) => r.body?.query)).toEqual(["q"]);

    await userEvent.keyboard("{Escape}");
    expect(field()).toHaveValue("");
    expect(field()).toHaveFocus();
    await screen.findByRole("table");
  });

  it("says that nothing matches, in English", async () => {
    setup({ locale: "en", answer: server });
    await screen.findByRole("link", { name: "Konzert" });
    await userEvent.type(screen.getByRole("searchbox", { name: "Search conversations" }), "nichts");
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("No matches."));
    expect(screen.queryByRole("list", { name: "Search results" })).not.toBeInTheDocument();
  });

  it("shows a failed search with a way to try again", async () => {
    setup({
      answer: (request) => (request.method === "POST" ? new Response(null, { status: 500 }) : server(request)),
    });
    await screen.findByRole("link", { name: "Konzert" });
    await userEvent.type(field(), "Zauber{Enter}");
    await screen.findByRole("button", { name: "Erneut versuchen" });
    expect(screen.queryByText("Keine Treffer.")).not.toBeInTheDocument();
  });

  it("comes back with the query after a result was opened", async () => {
    setup({ answer: server });
    await screen.findByRole("link", { name: "Konzert" });
    await userEvent.type(field(), "q{Enter}");
    await screen.findByRole("list", { name: "Suchergebnisse" });

    await userEvent.click(screen.getByRole("link", { name: "Konzert" }));
    expect(screen.getByTestId("where")).toHaveTextContent("/c/c1#m-m2");
    await userEvent.click(screen.getByRole("link", { name: "Zurück" }));

    expect(field()).toHaveValue("q");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getByRole("list", { name: "Suchergebnisse" })).toBeInTheDocument();
  });

  it("keeps nothing of a deleted conversation in its pages and results", async () => {
    setup({
      path: "/c/c1/delete",
      answer: (request) =>
        request.method === "DELETE" ? new Response(null, { status: 204 }) : Response.json(summary("c1", "Konzert")),
    });
    client.setQueryData([...keys.conversationSearch, "konzert"], { pages: [{ items: [FOUND] }], pageParams: [null] });
    client.setQueryData([...keys.conversationPages, "updated", "desc"], { pages: [], pageParams: [] });

    await userEvent.click(await screen.findByRole("button", { name: "Löschen" }));

    await waitFor(() => expect(client.getQueriesData({ queryKey: keys.conversationSearch })).toEqual([]));
    expect(client.getQueriesData({ queryKey: keys.conversationPages })).toEqual([]);
  });
});

describe("the message a result leads to", () => {
  const conversation: Conversation = {
    ...summary("c1", "Konzert"),
    messages: ["m1", "m2", "m3"].map((id, index) => ({
      id,
      role: index % 2 === 0 ? "user" : "assistant",
      content: `Inhalt ${id}`,
      reasoning: null,
      status: "complete",
      error: null,
      model: null,
      created_at: AT,
    })),
  };

  function open(path: string) {
    const scrolled: Element[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled.push(this);
    };
    setup({ path, chat: <ChatPage />, answer: () => Response.json(conversation) });
    return scrolled;
  }

  afterEach(() => {
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });

  it("is scrolled to, marked and focused", async () => {
    const scrolled = open("/c/c1#m-m2");
    const message = (await screen.findByText("Inhalt m2")).closest<HTMLElement>("[data-message]")!;
    await waitFor(() => expect(message).toHaveFocus());
    expect(scrolled).toEqual([message]);
    expect(message).toHaveClass("found");
    expect(within(message).getByText(/Fundstelle der Suche/)).toBeInTheDocument();
    expect(screen.getByText("Inhalt m1").closest("[data-message]")).not.toHaveAttribute("tabindex");
  });

  it("is left aside when it is gone, and without one the composer keeps the focus", async () => {
    const scrolled = open("/c/c1#m-gone");
    await screen.findByText("Inhalt m3");
    expect(scrolled).toEqual([]);
    expect(screen.getByRole("textbox", { name: "Nachricht an papaia …" })).toHaveFocus();
  });
});
