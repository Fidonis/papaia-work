import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";

import { DEFAULT_SETTINGS, keys } from "@/api/queries";
import type { Conversation, Me, Message, ModelList, ToolLine } from "@/api/types";
import { ConversationView } from "@/features/chat/ConversationView";
import { editLosses, needsNotice } from "@/features/chat/editLosses";
import { TurnProvider } from "@/features/chat/turns";
import { I18nProvider, type Locale } from "@/i18n";

function write(id: string, status: ToolLine["status"], more: Partial<ToolLine> = {}): ToolLine {
  return {
    id,
    server_id: "s1",
    server: "Jira",
    tool: id,
    title: `Vorgang ${id}`,
    access: "write",
    external: false,
    data_class: "internal",
    status,
    error: null,
    arguments: {},
    action_id: null,
    ...more,
  };
}

function message(id: string, role: "user" | "assistant", content: string, tools: ToolLine[] = []): Message {
  return {
    id,
    role,
    content,
    reasoning: null,
    status: "complete",
    error: null,
    model: null,
    created_at: "2026-02-01T08:00:00Z",
    tools,
  };
}

const TWO_TURNS = [
  message("u1", "user", "Erste Frage"),
  message("a1", "assistant", "Erste Antwort"),
  message("u2", "user", "Zweite Frage"),
  message("a2", "assistant", "Zweite Antwort"),
];

function stream(events: [string, unknown][]): Response {
  const body = events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join("");
  return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
}

/** The step of an edit as work-bff answers it. */
function edited(id: string, content: string): Response {
  return stream([
    ["turn.started", { assistant_message_id: "new", user_message: message(id, "user", content), model: "m" }],
    ["text.delta", { delta: "Neue Antwort" }],
    ["turn.finished", { message: null }],
  ]);
}

let posts: { url: string; body: unknown }[];

interface Setup {
  messages?: Message[];
  /** The answer to the edit; the default is a finished step. */
  answer?: (url: string, body: { content: string }) => Response | Promise<Response>;
  /** What the conversation holds when it is read again. */
  stored?: () => Message[];
  locale?: Locale;
  /** The personal setting; false: Ctrl+Enter sends. */
  sendOnEnter?: boolean;
}

function setup({ messages = TWO_TURNS, answer, stored, locale = "de", sendOnEnter = true }: Setup = {}) {
  posts = [];
  const conversation: Conversation = {
    id: "c1",
    title: "Erste Frage",
    model: null,
    created_at: "2026-02-01T08:00:00Z",
    updated_at: "2026-02-01T08:00:00Z",
    messages,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      if ((init.method ?? "GET") === "GET") {
        return Response.json({ ...conversation, messages: stored?.() ?? messages });
      }
      const body = JSON.parse(String(init.body)) as { content: string };
      posts.push({ url, body });
      if (answer) return answer(url, body);
      return edited(url.split("/").at(-2)!, body.content);
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  const settings = { ...DEFAULT_SETTINGS, send_on_enter: sendOnEnter };
  client.setQueryData(keys.me, { csrf_token: "t", partner_name: "papaia", settings } as Me);
  client.setQueryData<ModelList>(keys.models, { models: ["m"], default: "m" });
  client.setQueryData<Conversation>(keys.conversation("c1"), conversation);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale={locale}>
        <TurnProvider>
          <MemoryRouter>
            <ConversationView conversationId="c1" />
          </MemoryRouter>
        </TurnProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

/** The edit buttons, one below each of the person's messages. */
const editButtons = (name = "Nachricht bearbeiten") => screen.getAllByRole("button", { name });
const field = () => screen.getByRole("textbox", { name: "Ihre Nachricht" });
const composer = () => screen.getByRole("textbox", { name: "Nachricht an papaia …" });

describe("editing an own message", () => {
  it("opens with the keyboard, and Escape gives the focus back", async () => {
    setup();
    const [, last] = editButtons();
    last!.focus();
    await userEvent.keyboard("{Enter}");
    expect(field()).toHaveFocus();
    expect(field()).toHaveValue("Zweite Frage");
    await userEvent.keyboard(" und mehr{Escape}");
    expect(screen.queryByRole("textbox", { name: "Ihre Nachricht" })).not.toBeInTheDocument();
    expect(editButtons()[1]).toHaveFocus();
    expect(posts).toEqual([]);
  });

  it("sends with Ctrl+Enter where Enter adds a line", async () => {
    setup({ sendOnEnter: false });
    await userEvent.click(editButtons()[1]!);
    await userEvent.type(field(), "{Enter}und mehr");
    expect(field()).toHaveValue("Zweite Frage\nund mehr");
    expect(posts).toEqual([]);
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(posts).toHaveLength(1));
  });

  it("sends the last message at once and moves on to the composer", async () => {
    const after = [...TWO_TURNS.slice(0, 2), message("u2", "user", "Neu gefragt"), message("new", "assistant", "Neue Antwort")];
    setup({ stored: () => after });
    await userEvent.click(editButtons()[1]!);
    await userEvent.clear(field());
    await userEvent.type(field(), "Neu gefragt{Enter}");

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(composer()).toHaveFocus();
    await screen.findByText("Neue Antwort");
    expect(screen.queryByText("Zweite Antwort")).not.toBeInTheDocument();
    expect(screen.getByText("Erste Antwort")).toBeInTheDocument();
    expect(posts).toEqual([
      {
        url: "/api/v1/conversations/c1/messages/u2/edit",
        body: { content: "Neu gefragt", model: null, locale: "de", last_message_id: "a2" },
      },
    ]);
  });

  it("asks before more than one answer goes", async () => {
    setup();
    await userEvent.click(editButtons()[0]!);
    await userEvent.type(field(), ", genauer{Enter}");

    const dialog = screen.getByRole("dialog", { name: "Geänderte Nachricht senden?" });
    expect(dialog).toHaveTextContent("2 Antworten und alle späteren Nachrichten werden entfernt.");
    expect(within(dialog).getByRole("button", { name: "Abbrechen" })).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    // Cancelled: the text stays in the editor, nothing was sent.
    expect(field()).toHaveValue("Erste Frage, genauer");
    expect(posts).toEqual([]);

    await userEvent.type(field(), "{Enter}");
    await userEvent.click(screen.getByRole("button", { name: "Senden und entfernen" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]?.body).toMatchObject({ content: "Erste Frage, genauer", last_message_id: "a2" });
    expect(composer()).toHaveFocus();
  });

  it("names the writes that ran or may have run before their messages go", async () => {
    setup({
      messages: [
        message("u1", "user", "Lege an"),
        message("a1", "assistant", "", [
          write("1", "done"),
          write("2", "declined"),
          write("3", "failed", { error: "WORK-MCP-004" }),
          write("4", "failed", { error: "PK-HALT-001" }),
          { ...write("5", "done"), access: "read" },
        ]),
      ],
    });
    await userEvent.click(editButtons()[0]!);
    await userEvent.type(field(), "{Enter}");

    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Die bisherige Antwort wird entfernt.");
    expect(dialog).toHaveTextContent("Diese Aktionen wurden ausgeführt und bleiben bestehen:Jira · Vorgang 1");
    expect(dialog).toHaveTextContent("Diese Aktionen wurden möglicherweise ausgeführt:Jira · Vorgang 3");
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(2);
    expect(posts).toEqual([]);
  });

  it("is not possible while an answer is written", async () => {
    setup({ answer: () => new Promise<Response>(() => {}) });
    await userEvent.type(composer(), "Noch eine Frage{Enter}");
    for (const button of editButtons()) expect(button).toBeDisabled();
  });

  it("keeps every message when the edit is refused, and retries as an edit", async () => {
    setup({
      answer: () =>
        Response.json(
          {
            type: "https://schemas.papaia.dev/errors/conflict",
            title: "t",
            status: 409,
            code: "PK-CONFLICT-001",
            class: "conflict",
            message: "m",
            hint: "h",
            correlation_id: "work-test-0001",
            retryable: false,
          },
          { status: 409 },
        ),
    });
    await userEvent.click(editButtons()[1]!);
    await userEvent.type(field(), "!{Enter}");

    const retry = await screen.findByRole("button", { name: "Erneut versuchen" });
    expect(screen.getByText("Zweite Frage")).toBeInTheDocument();
    expect(screen.getByText("Zweite Antwort")).toBeInTheDocument();
    expect(screen.queryByText("Zweite Frage!")).not.toBeInTheDocument();
    await userEvent.click(retry);
    expect(field()).toHaveValue("Zweite Frage!");
    expect(posts.map((p) => p.url)).toEqual(["/api/v1/conversations/c1/messages/u2/edit"]);
  });

  it("speaks English", async () => {
    setup({ locale: "en" });
    await userEvent.click(editButtons("Edit message")[0]!);
    expect(screen.getByRole("textbox", { name: "Your message" })).toHaveAccessibleDescription(
      "Enter sends, Shift+Enter adds a line, Esc cancels.",
    );
    await userEvent.keyboard("{Enter}");
    const dialog = screen.getByRole("dialog", { name: "Send the changed message?" });
    expect(dialog).toHaveTextContent("2 answers and all later messages will be removed.");
    expect(within(dialog).getByRole("button", { name: "Send and remove" })).toBeInTheDocument();
  });
});

describe("what an edit removes", () => {
  const messages = (tools: ToolLine[]) => [message("u1", "user", "a"), message("a1", "assistant", "", tools)];

  it("counts a decided write and its answer as one", () => {
    const parts = [...messages([write("1", "declined")]), message("a2", "assistant", "Gut")];
    expect(editLosses(parts, "u1").answers).toBe(1);
    expect(needsNotice(editLosses(parts, "u1"))).toBe(false);
  });

  it.each([
    ["a confirmed write stopped on the way", write("1", "pending"), true],
    ["a write running now", write("1", "confirmed"), true],
    ["a stopped write", write("1", "stopped"), true],
    ["a write still waiting", write("1", "pending", { action_id: "x" }), false],
    ["an expired write", write("1", "expired"), false],
  ])("%s", (_case, line, expected) => {
    expect(editLosses(messages([line]), "u1").mayHaveRun.length > 0).toBe(expected);
  });
});
