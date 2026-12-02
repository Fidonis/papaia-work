import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";

import { keys } from "@/api/queries";
import type { Conversation, ConversationList, ConversationSummary, Me } from "@/api/types";
import { announcementOf } from "@/frame/bridge";
import { DeletePage, RenamePage } from "@/features/chat/ConversationPages";
import { TurnProvider } from "@/features/chat/turns";
import { I18nProvider } from "@/i18n";

import { FRAME } from "../../frame/fixture";
import { fixture, shape, shapeOf } from "../../frame/markup";

const TOKEN = "fixture-token-0001";

function summary(id: string, title: string, updated_at: string): ConversationSummary {
  return { id, title, model: null, created_at: "2026-02-01T08:00:00Z", updated_at };
}

const PROTOCOL = summary("z1c5", "Protokoll Teamrunde", "2026-02-01T08:00:00Z");
const OFFER = summary("k3w9", "Angebot Musterfirma", "2026-03-07T23:10:00Z");

function Where() {
  const location = useLocation();
  return (
    <>
      <output data-testid="where">{location.pathname}</output>
      <output data-testid="said">{announcementOf(location.state) ?? ""}</output>
    </>
  );
}

let client: QueryClient;
let requests: { method: string; url: string; body: unknown }[];

function setup(path: string, answer: (method: string) => Response) {
  requests = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      const method = init.method ?? "GET";
      requests.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : undefined });
      return Promise.resolve(answer(method));
    }),
  );
  client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.frame("de"), FRAME);
  client.setQueryData(keys.me, { csrf_token: TOKEN } as Me);
  client.setQueryData<ConversationList>(keys.conversations, { items: [OFFER, PROTOCOL] });
  client.setQueryData<Conversation>(keys.conversation("z1c5"), { ...PROTOCOL, messages: [] });
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale="de">
        <TurnProvider>
          <MemoryRouter initialEntries={[path]}>
            <Routes>
              <Route path="/c/:id/rename" element={<RenamePage />} />
              <Route path="/c/:id/delete" element={<DeletePage />} />
              <Route path="*" element={<Where />} />
            </Routes>
          </MemoryRouter>
        </TurnProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the dialog of a deletion", () => {
  it("is the kit's pattern 5, with the focus on Abbrechen", () => {
    setup("/c/z1c5/delete", () => new Response(null, { status: 204 }));
    const dialog = document.querySelector("dialog")!;
    // React focuses the button itself instead of writing the attribute autofocus.
    const kit = shapeOf(fixture("delete-dialog.de.html"), ["autofocus"]);
    expect(shape(dialog.parentElement!)).toEqual(kit);
    expect(screen.getByRole("button", { name: "Abbrechen" })).toHaveFocus();
  });

  it("deletes without a new document and says so on the next page", async () => {
    setup("/c/z1c5/delete", () => new Response(null, { status: 204 }));
    await userEvent.click(screen.getByRole("button", { name: "Löschen" }));
    await waitFor(() => expect(screen.getByTestId("where")).toHaveTextContent(/^\/$/));
    expect(requests).toEqual([{ method: "DELETE", url: "/api/v1/conversations/z1c5", body: undefined }]);
    expect(screen.getByTestId("said")).toHaveTextContent("„Protokoll Teamrunde“ wurde gelöscht.");
    expect(client.getQueryData<ConversationList>(keys.conversations)?.items.map((c) => c.id)).toEqual(["k3w9"]);
  });

  it("goes back to the conversation on Abbrechen", async () => {
    setup("/c/z1c5/delete", () => new Response(null, { status: 204 }));
    await userEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    expect(screen.getByTestId("where")).toHaveTextContent("/c/z1c5");
    expect(screen.getByTestId("said")).toBeEmptyDOMElement();
    expect(requests).toEqual([]);
  });
});

describe("renaming a conversation", () => {
  it("saves without a new document, moves the row up and says so", async () => {
    const renamed = summary("z1c5", "Protokoll Juni", "2026-03-08T09:00:00Z");
    setup("/c/z1c5/rename", () => Response.json(renamed));
    // Pattern 2: the label names the field and marks it as required.
    const field = screen.getByRole("textbox", { name: "Neuer Titel (Pflicht)" });
    expect(field).toHaveAttribute("aria-required", "true");
    await userEvent.clear(field);
    await userEvent.type(field, "Protokoll Juni");
    await userEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(screen.getByTestId("where")).toHaveTextContent("/c/z1c5"));
    expect(requests).toEqual([
      { method: "PATCH", url: "/api/v1/conversations/z1c5", body: { title: "Protokoll Juni" } },
    ]);
    expect(screen.getByTestId("said")).toHaveTextContent("Umbenannt in „Protokoll Juni“.");
    expect(client.getQueryData<ConversationList>(keys.conversations)?.items).toEqual([renamed, OFFER]);
    expect(client.getQueryData<Conversation>(keys.conversation("z1c5"))?.title).toBe("Protokoll Juni");
  });
});
