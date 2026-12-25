import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";

import { keys } from "@/api/queries";
import type { AdminPreset, Me, PresetDetail, PresetOptions } from "@/api/types";
import { PresetAdminPage } from "@/features/admin/PresetAdminPage";
import { TurnProvider } from "@/features/chat/turns";
import { PresetChoice } from "@/features/presets/PresetChoice";
import { PresetNote } from "@/features/presets/PresetNote";
import { PresetPage } from "@/features/presets/PresetPage";
import { ToastProvider } from "@/frame/toasts";
import { I18nProvider } from "@/i18n";

import { FRAME } from "../../frame/fixture";

const DETAIL: PresetDetail = {
  id: "paperless.invoice-check",
  title: { de: "Rechnungen prüfen", en: "Check invoices" },
  description: { de: "Prüft Rechnungen" },
  own: false,
  examples: { de: ["Ist die letzte Rechnung richtig?"] },
  offered: true,
  tools: ["Vektorsuche"],
  left_out: ["Paperless"],
  left_out_other: 1,
  model: "chat-small",
  model_left_out: null,
};

const OPTIONS: PresetOptions = {
  tools: [{ ref: "qdrant", title: "Vektorsuche", state: "approved" }],
  models: ["chat-large", "chat-small"],
};

const CONTENT = {
  title: { de: "Rechnungen prüfen" },
  description: {},
  instructions: { de: "Unsere Regeln." },
  tools: ["qdrant"],
  model: null,
  examples: {},
};

const CHANGED: AdminPreset = {
  id: DETAIL.id,
  title: CONTENT.title,
  source_type: "addon",
  source_name: "papaia-paperless",
  state: "enabled",
  removed: false,
  changed: true,
  update_available: true,
  roles: ["legal"],
  content: CONTENT,
  version: "local-2",
  source_version: "2",
  base_version: "1",
  offer: { ...CONTENT, instructions: { de: "Neue Regeln." } },
  revision: "v-own",
  offer_revision: "v-new",
};

let requests: { method: string; url: string; body: unknown }[];
// What the administration answers with.
let decided: AdminPreset;

function answer(body: unknown) {
  return Promise.resolve(
    new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } }),
  );
}

function setup(path: string, pattern: string, element: React.ReactNode, seed: [readonly unknown[], unknown][] = []) {
  requests = [];
  decided = CHANGED;
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      const method = init.method ?? "GET";
      requests.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : undefined });
      if (url === "/api/v1/conversations") return answer({ id: "c1", title: "", model: "chat-small" });
      if (url === "/api/v1/conversations/c1") return answer({ id: "c1", model: "chat-small", messages: [] });
      if (url.startsWith("/api/v1/admin/presets")) return answer(decided);
      return answer({});
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.frame("de"), FRAME);
  client.setQueryData(keys.me, { csrf_token: "token-1", admin: true, name: "Dev" } as Me);
  client.setQueryData(keys.models, { models: ["chat-large", "chat-small"], default: "chat-large" });
  for (const [key, data] of seed) client.setQueryData(key, data);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale="de">
        <ToastProvider>
          <TurnProvider>
            <MemoryRouter initialEntries={[path]}>
              <Routes>
                <Route path={pattern} element={element} />
                <Route path="*" element={<p>Gespräch geöffnet</p>} />
              </Routes>
            </MemoryRouter>
          </TurnProvider>
        </ToastProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the page of a preset", () => {
  const open = (detail: PresetDetail = DETAIL) =>
    setup(`/presets/${detail.id}`, "/presets/:id", <PresetPage />, [[keys.preset(detail.id), detail]]);

  it("says what the conversation gets and what is left out", () => {
    open();
    expect(screen.getByRole("region", { name: "Rechnungen prüfen" })).toBeInTheDocument();
    expect(screen.getByText("Prüft Rechnungen")).toBeInTheDocument();
    expect(screen.getByText("Werkzeuge: Vektorsuche")).toBeInTheDocument();
    expect(screen.getByText(/Nicht verfügbar für Sie: Paperless\./)).toBeInTheDocument();
    expect(screen.getByText(/Weitere Werkzeuge, die nicht verfügbar sind: 1\./)).toBeInTheDocument();
    expect(screen.queryByText(/noch nicht freigegeben/)).not.toBeInTheDocument();
  });

  it("starts the conversation with the preset alone, from an example question and the keyboard", async () => {
    open();
    await userEvent.click(screen.getByRole("button", { name: "Ist die letzte Rechnung richtig?" }));
    const box = screen.getByRole("textbox");
    expect(box).toHaveValue("Ist die letzte Rechnung richtig?");
    await userEvent.type(box, "{Enter}");
    await waitFor(() => expect(screen.getByText("Gespräch geöffnet")).toBeInTheDocument());
    const created = requests.find((r) => r.method === "POST" && r.url === "/api/v1/conversations");
    // Neither a model nor tool servers of the person's defaults replace what the preset says.
    expect(created?.body).toEqual({ preset: DETAIL.id });
  });

  it("says when only an administrator sees it", () => {
    open({ ...DETAIL, offered: false });
    expect(screen.getByText(/noch nicht freigegeben/)).toBeInTheDocument();
  });
});

describe("the presets of a new conversation", () => {
  it("are links to their own pages", () => {
    setup("/", "/", <PresetChoice />, [
      [
        keys.presets,
        {
          items: [
            { id: DETAIL.id, title: DETAIL.title, description: DETAIL.description, own: false },
            { id: "mine-1", title: { de: "Mein Bericht" }, description: {}, own: true },
          ],
          own_enabled: true,
          own_count: 1,
        },
      ],
    ]);
    // The organisation's and the person's own, each in a group of its own.
    const organisation = screen.getByRole("navigation", { name: "Mit Vorlage beginnen" });
    expect(within(organisation).getByRole("link", { name: "Rechnungen prüfen" })).toHaveAttribute(
      "href",
      `/presets/${DETAIL.id}`,
    );
    expect(within(organisation).queryByRole("link", { name: "Mein Bericht" })).not.toBeInTheDocument();
    const own = screen.getByRole("navigation", { name: "Eigene Vorlagen" });
    expect(within(own).getByRole("link", { name: "Mein Bericht" })).toHaveAttribute("href", "/presets/mine-1");
    expect(within(own).getByRole("link", { name: "Meine Vorlagen" })).toHaveAttribute("href", "/presets");
  });

  it("keep the way to the own list while they are switched off, and offer none without any", () => {
    const off = (own_count: number): [readonly unknown[], unknown][] => [
      [keys.presets, { items: [], own_enabled: false, own_count }],
      [keys.me, { csrf_token: "token-1", admin: false, name: "Dev" }],
    ];
    setup("/", "/", <PresetChoice />, off(2));
    expect(screen.getByRole("link", { name: "Meine Vorlagen" })).toBeInTheDocument();
    cleanup();
    setup("/", "/", <PresetChoice />, off(0));
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
  });

  it("are named at the top of the conversation", () => {
    setup(
      "/",
      "/",
      <PresetNote
        preset={{
          id: DETAIL.id,
          title: DETAIL.title,
          version: "1",
          left_out: [],
          left_out_other: 0,
          model_left_out: "x",
          own: false,
          off: false,
        }}
      />,
    );
    expect(screen.getByText("Vorlage: Rechnungen prüfen")).toBeInTheDocument();
    expect(screen.getByText(/Das Modell x steht nicht zur Verfügung/)).toBeInTheDocument();
  });
});

describe("a preset in the administration", () => {
  const seed: [readonly unknown[], unknown][] = [
    [keys.presetOptions, OPTIONS],
    [keys.adminPreset(DETAIL.id), CHANGED],
  ];
  const open = () => setup(`/admin/presets/${DETAIL.id}`, "/admin/presets/:id", <PresetAdminPage />, seed);

  it("shows what a new version would change and takes the decision", async () => {
    open();
    expect(screen.getByRole("heading", { name: "Neue Version verfügbar" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Anweisungen (Deutsch)" })).toBeInTheDocument();
    expect(screen.getByText("Neue Regeln.")).toBeInTheDocument();
    // Only what differs.
    expect(screen.queryByRole("heading", { name: "Titel (Deutsch)" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Neue Version übernehmen" }));
    await waitFor(() => expect(requests.some((r) => r.url.endsWith("/new-version"))).toBe(true));
    expect(requests.find((r) => r.url.endsWith("/new-version"))?.body).toEqual({ take: true, revision: "v-new" });
  });

  it("enables what is shown and keeps the focus once the comparison is gone", async () => {
    setup(`/admin/presets/${DETAIL.id}`, "/admin/presets/:id", <PresetAdminPage />, seed);
    await userEvent.click(screen.getByRole("button", { name: "Ausschalten" }));
    await waitFor(() => expect(requests.some((r) => r.url.endsWith("/enabled"))).toBe(true));
    expect(requests.find((r) => r.url.endsWith("/enabled"))?.body).toEqual({ enabled: false, revision: "v-own" });

    decided = { ...CHANGED, update_available: false, offer: null, offer_revision: null };
    await userEvent.click(screen.getByRole("button", { name: "Bisherige Fassung behalten" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Neue Version verfügbar" })).toBeNull());
    expect(document.activeElement).not.toBe(document.body);
    expect(document.activeElement).toContainElement(screen.getByRole("link", { name: "Alle Vorlagen" }));
  });

  it("saves content and roles", async () => {
    open();
    const roles = screen.getByRole("textbox", { name: "Rollen" });
    await userEvent.clear(roles);
    await userEvent.type(roles, "legal, finance");
    await userEvent.click(screen.getByRole("checkbox", { name: "Vektorsuche" }));
    await userEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(requests.some((r) => r.method === "PUT")).toBe(true));
    // The form is not built anew: the focus stays where the person left it.
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Rollen" })).toBe(roles));
    expect(requests.find((r) => r.method === "PUT")?.body).toEqual({
      content: { ...CONTENT, tools: [] },
      roles: ["legal", "finance"],
      revision: "v-own",
    });
  });

  it("needs a title and instructions before it can be created", async () => {
    setup("/admin/presets/new", "/admin/presets/:id", <PresetAdminPage />, [[keys.presetOptions, OPTIONS]]);
    const save = screen.getByRole("button", { name: "Speichern" });
    expect(save).toBeDisabled();
    await userEvent.type(screen.getByRole("textbox", { name: "Titel (Deutsch)" }), "Verträge");
    await userEvent.type(screen.getByRole("textbox", { name: "Anweisungen (Deutsch)" }), "Kurz antworten.");
    expect(save).toBeEnabled();
  });
});
