import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router";
import type { Mock } from "vitest";

import { keys, withConversation, withoutConversation } from "@/api/queries";
import type { ConversationList, ConversationSummary, Me } from "@/api/types";
import { announced, type ShellState } from "@/frame/bridge";
import { ConversationPanel } from "@/frame/ConversationPanel";
import { FrameBridge } from "@/frame/FrameBridge";
import { ToastProvider } from "@/frame/toasts";
import { I18nProvider } from "@/i18n";

import { FRAME } from "./fixture";
import { fixture, shape, shapeOf } from "./markup";

interface PanelData {
  now: string;
  time_zone: string;
  current: string;
  conversations: { id: string; title: string; updated_at: string }[];
}

// The same conversations as tests/work-bff/test_frame_panel.py.
const DATA = JSON.parse(fixture("panel-conversations.json")) as PanelData;
const LIST: ConversationList = {
  items: DATA.conversations.map((c) => ({ ...c, model: null, created_at: c.updated_at })),
};

// The frame as work-bff writes it: the panel with one row of the server's, the status region.
const DOCUMENT = `
  <aside id="pk-sidebar">
    <section class="pk-panel" data-pk-zone="panel">
      <div class="pk-panel-head"><a class="pk-panel-more" href="/c">Alle</a></div>
      <div class="pk-panel-body" data-pk-panel-body><h3 id="pk-panel-g1" class="pk-nav-group">Heute</h3>
        <ul aria-labelledby="pk-panel-g1"><li class="pk-panel-row"><a href="/c/server">Vom Server</a></li></ul>
      </div>
    </section>
  </aside>
  <header class="pk-page-header"><h1>Gespräch</h1><div class="pk-actions"></div></header>
  <div id="pk-toasts"><div role="status"><span data-pk-announce></span></div><div role="alert"></div></div>`;

function body(): HTMLElement {
  return document.querySelector<HTMLElement>("[data-pk-panel-body]")!;
}

/** What the kit's shell.js said in the status region (the page's title). */
function status(): string {
  return document.querySelector("#pk-toasts [data-pk-announce]")?.textContent ?? "";
}

/** The toasts in the status region. */
function toasts(): string[] {
  return [...document.querySelectorAll('#pk-toasts [role="status"] .pk-toast')].map((toast) => toast.textContent ?? "");
}

function current(): string[] {
  return [...body().querySelectorAll(".pk-panel-row > a[aria-current]")].map((a) => a.getAttribute("href") ?? "");
}

/** What the kit's shell.js does on pkShell.update (the panel row, the title in the status). */
function kitUpdate(state: ShellState): void {
  if (typeof state.panelCurrent === "string" || state.panelCurrent === null) {
    for (const row of document.querySelectorAll("[data-pk-panel-body] .pk-panel-row > a")) {
      if (state.panelCurrent !== null && row.getAttribute("href") === state.panelCurrent) {
        row.setAttribute("aria-current", "page");
      } else {
        row.removeAttribute("aria-current");
      }
    }
  }
  const status = document.querySelector("#pk-toasts [data-pk-announce]");
  if (state.focus !== false && status && state.title) status.textContent = state.title;
}

function Go() {
  const navigate = useNavigate();
  return (
    <>
      <button type="button" onClick={() => void navigate("/c/z1c5")}>
        plain
      </button>
      <button type="button" onClick={() => void navigate("/c/m4x8", { state: announced("Umbenannt in „Plan“.") })}>
        own
      </button>
      <button type="button" onClick={() => void navigate("/c/m4x8/delete")}>
        dialog
      </button>
    </>
  );
}

let client: QueryClient;
let update: Mock<(state: ShellState) => void>;

function setup({ list = LIST as ConversationList | null, bridge = false } = {}) {
  document.body.innerHTML = DOCUMENT;
  document.documentElement.lang = "de";
  update = vi.fn<(state: ShellState) => void>(kitUpdate);
  window.pkShell = { update, closeDrawer: () => true };
  client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.frame("de"), { ...FRAME, time_zone: DATA.time_zone });
  client.setQueryData(keys.me, { csrf_token: "token-1" } as Me);
  if (list) client.setQueryData(keys.conversations, list);
  const root = document.createElement("div");
  document.body.append(root);
  const panel = bridge ? (
    <ToastProvider>
      <FrameBridge>
        <Routes>
          <Route path="*" element={<Go />} />
        </Routes>
      </FrameBridge>
    </ToastProvider>
  ) : (
    <ConversationPanel frame={{ ...FRAME, time_zone: DATA.time_zone }} />
  );
  render(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <MemoryRouter initialEntries={[DATA.current]}>{panel}</MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
    { container: root },
  );
}

function change(update: (list: ConversationList | undefined) => ConversationList | undefined) {
  act(() => {
    client.setQueryData<ConversationList>(keys.conversations, update);
  });
}

function labels(): string[][] {
  return [...body().querySelectorAll("h3")].map((h3) => [
    h3.textContent ?? "",
    ...[...(h3.nextElementSibling?.querySelectorAll(".pk-panel-row > a") ?? [])].map((a) => a.textContent ?? ""),
  ]);
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(DATA.now));
  // A list that is still on its way: the panel keeps work-bff's rows.
  vi.stubGlobal("fetch", vi.fn(() => new Promise(() => undefined)));
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  delete window.pkShell;
});

describe("ConversationPanel", () => {
  it("renders the markup work-bff writes for the same conversations", () => {
    setup();
    expect(shape(body())).toEqual(shapeOf(fixture("panel-body.de.html")));
  });

  it("keeps work-bff's rows until the first list arrives, then only its own", async () => {
    setup({ list: null });
    expect(body().querySelector('a[href="/c/server"]')).not.toBeNull();
    change(() => LIST);
    await waitFor(() => expect(body().querySelector('a[href="/c/server"]')).toBeNull());
    expect(body().querySelectorAll("h3")).toHaveLength(4);
    expect(body().querySelectorAll(".pk-panel-row")).toHaveLength(4);
  });

  it("follows a new conversation, a new title, a deletion and a new answer", async () => {
    setup();
    const created: ConversationSummary = {
      id: "n1",
      title: "",
      model: null,
      created_at: DATA.now,
      updated_at: DATA.now,
    };
    change((list) => withConversation(list, created, true));
    await waitFor(() => expect(labels()[0]).toEqual(["Heute", "Unbenanntes Gespräch", "Angebot Musterfirma"]));

    change((list) => ({ items: list!.items.map((c) => (c.id === "z1c5" ? { ...c, title: "Protokoll Juni" } : c)) }));
    await waitFor(() => expect(labels().at(-1)).toEqual(["Älter", "Protokoll Juni"]));
    expect(body().querySelector('a[href="/c/z1c5"]')?.closest("li")?.querySelector("summary")).toHaveAttribute(
      "aria-label",
      "Weitere Aktionen für Protokoll Juni",
    );

    change((list) => withoutConversation(list, "p7q2"));
    await waitFor(() => expect(body().querySelector('a[href="/c/p7q2"]')).toBeNull());
    expect(labels().map((group) => group[0])).toEqual(["Heute", "Letzte 7 Tage", "Älter"]);
    expect([...body().querySelectorAll("h3")].map((h3) => h3.id)).toEqual(["pk-panel-g1", "pk-panel-g2", "pk-panel-g3"]);

    // A new answer: the conversation moves to "Heute".
    change((list) => {
      const found = list!.items.find((c) => c.id === "m4x8")!;
      return withConversation(list, { ...found, updated_at: new Date().toISOString() });
    });
    await waitFor(() =>
      expect(labels()[0]).toEqual(["Heute", "Unbenanntes Gespräch", "Unbenanntes Gespräch", "Angebot Musterfirma"]),
    );
    expect(labels().map((group) => group[0])).toEqual(["Heute", "Älter"]);
  });

  it("marks one current row, the same as pkShell.update", async () => {
    setup({ bridge: true });
    expect(current()).toEqual(["/c/k3w9"]);
    await userEvent.click(screen.getByRole("button", { name: "plain" }));
    expect(update).toHaveBeenLastCalledWith(expect.objectContaining({ panelCurrent: "/c/z1c5", focus: true }));
    expect(current()).toEqual(["/c/z1c5"]);
    // A new list after the change of route keeps the one mark.
    change((list) => withConversation(list, { ...list!.items[3]!, updated_at: DATA.now }));
    await waitFor(() => expect(labels()[0]?.[1]).toBe("Protokoll Teamrunde"));
    expect(current()).toEqual(["/c/z1c5"]);
  });

  it("announces a change only when the person made it", async () => {
    setup({ bridge: true });
    // A title the partner gives: the panel follows, the status region stays silent.
    change((list) => ({ items: list!.items.map((c) => (c.id === "m4x8" ? { ...c, title: "Plan" } : c)) }));
    await waitFor(() => expect(body().textContent).toContain("Plan"));
    expect(status()).toBe("");
    // A change of route says the page's title only.
    await userEvent.click(screen.getByRole("button", { name: "plain" }));
    expect(status()).toBe("Gespräch");
    expect(toasts()).toEqual([]);
    // The person's own change is a success toast in the same region, after the page's title.
    await userEvent.click(screen.getByRole("button", { name: "own" }));
    expect(status()).toBe("Gespräch");
    expect(toasts()).toEqual(["Umbenannt in „Plan“."]);
  });

  it("leaves the focus to the dialog of a deletion", async () => {
    setup({ bridge: true });
    await userEvent.click(screen.getByRole("button", { name: "dialog" }));
    expect(update).toHaveBeenLastCalledWith({
      title: "Gespräch löschen",
      navCurrent: "/c/m4x8/delete",
      panelCurrent: "/c/m4x8",
      focus: false,
    });
  });
});
