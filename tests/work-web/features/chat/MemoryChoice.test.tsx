// The memory of the platform in the workplace: the choice per conversation, before the first
// message and in it, and the way to papaia Me; nothing of it without a memory.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";

import { DEFAULT_SETTINGS, keys } from "@/api/queries";
import type { Conversation, Me } from "@/api/types";
import { ConversationMemory } from "@/features/chat/MemoryChoice";
import { TurnProvider } from "@/features/chat/turns";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { StartPage } from "@/features/start/StartPage";
import { I18nProvider, type Locale } from "@/i18n";

const URL = "https://me.example.org/memory";

function setup(memory: Me["memory"], locale: Locale = "de", conversation?: Partial<Conversation>) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.me, {
    name: "Anna Albrecht",
    partner_name: "papaia",
    settings: DEFAULT_SETTINGS,
    mail: { enabled: false },
    mcp: null,
    memory,
  } as Me);
  if (conversation) client.setQueryData(keys.conversation("c1"), { id: "c1", messages: [], ...conversation });
  const show = (page: React.ReactNode) =>
    render(
      <QueryClientProvider client={client}>
        <I18nProvider locale={locale}>
          <MemoryRouter>
            <TurnProvider>{page}</TurnProvider>
          </MemoryRouter>
        </I18nProvider>
      </QueryClientProvider>,
    );
  return { client, show };
}

function answering(status = 200, body: unknown = { id: "c1", title: "", model: null }) {
  const fetched = vi.fn((_url: RequestInfo | globalThis.URL, _init?: RequestInit) =>
    Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } })),
  );
  vi.stubGlobal("fetch", fetched);
  return fetched;
}

afterEach(() => vi.unstubAllGlobals());

describe("the memory in a conversation", () => {
  it("is on, links to papaia Me and can be switched off", async () => {
    const fetched = answering();
    const { client, show } = setup({ url: URL }, "de", { memory: true });
    show(<ConversationMemory conversationId="c1" />);
    const choice = screen.getByRole("switch", { name: "Gedächtnis in diesem Gespräch verwenden" });
    expect(choice).toBeChecked();
    expect(screen.getByRole("link", { name: "Gedächtnis ansehen" })).toHaveAttribute("href", URL);

    choice.focus();
    await userEvent.keyboard(" ");
    await waitFor(() => expect(choice).not.toBeChecked());
    const [url, init] = fetched.mock.calls[0]!;
    expect(String(url)).toBe("/api/v1/conversations/c1");
    expect(init?.method).toBe("PATCH");
    expect(JSON.parse(String(init?.body))).toEqual({ memory: false });
    expect(client.getQueryData<Conversation>(keys.conversation("c1"))?.memory).toBe(false);
  });

  it("stays as it was and says so when the choice is not stored", async () => {
    answering(500, {});
    const { show } = setup({ url: null }, "en", { memory: true });
    show(<ConversationMemory conversationId="c1" />);
    const choice = screen.getByRole("switch", { name: "Use the memory in this conversation" });
    await userEvent.click(choice);
    expect(await screen.findByRole("alert")).toHaveTextContent("The choice for the memory was not saved.");
    expect(choice).toBeChecked();
    // Without papaia Me there is no page to link.
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("is not mentioned where the installation has none", () => {
    const { show } = setup(null, "de", { memory: true });
    show(<ConversationMemory conversationId="c1" />);
    expect(document.body).not.toHaveTextContent(/Gedächtnis/);
  });
});

describe("the start page", () => {
  it("starts a conversation without the memory when it is switched off before", async () => {
    const fetched = answering();
    const { show } = setup({ url: URL });
    show(<StartPage />);
    await userEvent.click(screen.getByRole("switch", { name: "Gedächtnis in diesem Gespräch verwenden" }));
    await userEvent.type(screen.getAllByRole("textbox")[0]!, "Hallo{Enter}");
    await waitFor(() => {
      const created = fetched.mock.calls.find(([url, init]) => String(url) === "/api/v1/conversations" && init?.method === "POST");
      expect(JSON.parse(String(created?.[1]?.body))).toEqual({ memory: false });
    });
  });
});

describe("the settings", () => {
  it.each([
    ["de", /Diese Hinweise schreiben Sie selbst/, "Gedächtnis ansehen"],
    ["en", /You write these notes yourself/, "View the memory"],
  ] as const)("tell the notes from the memory (%s)", (locale, sentence, link) => {
    answering();
    const { show } = setup({ url: URL }, locale);
    show(<SettingsPage />);
    expect(screen.getByText(sentence)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: link })).toHaveAttribute("href", URL);
  });

  it("say nothing of a memory without one", () => {
    answering();
    setup(null).show(<SettingsPage />);
    expect(document.body).not.toHaveTextContent(/Gedächtnis/);
  });
});
