import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";

import { keys } from "@/api/queries";
import type { Me, OwnPreset, OwnPresetDraft, OwnPresetList, PresetDetail } from "@/api/types";
import { TurnProvider } from "@/features/chat/turns";
import { OwnPresetEditPage } from "@/features/presets/OwnPresetEditPage";
import { OwnPresetsPage } from "@/features/presets/OwnPresetsPage";
import { PresetNote } from "@/features/presets/PresetNote";
import { PresetPage } from "@/features/presets/PresetPage";
import { ToastProvider } from "@/frame/toasts";
import { I18nProvider, type Locale } from "@/i18n";

import { FRAME } from "../../frame/fixture";

const LIST: OwnPresetList = {
  enabled: true,
  limit: 50,
  items: [{ id: "p1", title: "Mein Bericht", description: "Fasst die Woche zusammen" }],
};

const OPTIONS = { tools: [{ ref: "qdrant", title: "Vektorsuche" }], models: ["chat-small"] };

const PRESET: OwnPreset = {
  id: "p1",
  language: "de",
  title: "Mein Bericht",
  description: "",
  instructions: "Fasse zusammen.",
  tools: [
    { ref: "qdrant", title: "Vektorsuche" },
    { ref: "paperless", title: null },
  ],
  model: "chat-old",
  model_available: false,
  examples: ["Was war diese Woche?"],
  revision: "v1",
};

const DRAFT: OwnPresetDraft = {
  content: {
    language: "de",
    title: "Rechnungen prüfen",
    description: "",
    instructions: "Unsere Regeln.",
    tools: ["qdrant"],
    model: null,
    examples: [],
  },
  left_out: ["Paperless"],
  left_out_other: 0,
  model_left_out: null,
  whole_servers: true,
};

let requests: { method: string; url: string; body: unknown }[];
let list: OwnPresetList;

function answer(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(body === undefined ? null : JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

function Where() {
  const { pathname } = useLocation();
  return <p>Weiter zu {pathname}</p>;
}

function setup(
  path: string,
  pattern: string,
  element: React.ReactNode,
  { locale = "de" as Locale, seed = [] as [readonly unknown[], unknown][] } = {},
) {
  requests = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      const method = init.method ?? "GET";
      requests.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : undefined });
      if (method === "DELETE") {
        list = { ...list, items: [] };
        return answer(undefined, 204);
      }
      if (method !== "GET") return answer(PRESET);
      if (url === "/api/v1/own-presets") return answer(list);
      if (url === "/api/v1/own-presets/options") return answer(OPTIONS);
      if (url.startsWith("/api/v1/own-presets/draft?")) return answer(DRAFT);
      if (url === "/api/v1/own-presets/p1") return answer(PRESET);
      if (url === "/api/v1/presets") return answer({ items: [], own_enabled: list.enabled, own_count: 1 });
      return answer({});
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.frame(locale), FRAME);
  client.setQueryData(keys.me, { csrf_token: "token-1", admin: false, name: "Dev" } as Me);
  client.setQueryData(keys.models, { models: ["chat-small"], default: "chat-small" });
  for (const [key, data] of seed) client.setQueryData(key, data);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale={locale}>
        <ToastProvider>
          <TurnProvider>
            <MemoryRouter initialEntries={[path]}>
              <Routes>
                <Route path={pattern} element={element} />
                <Route path="*" element={<Where />} />
              </Routes>
            </MemoryRouter>
          </TurnProvider>
        </ToastProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  list = LIST;
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const sent = (method: string) => requests.filter((r) => r.method === method);

describe("the list of the own presets", () => {
  const open = (options?: Parameters<typeof setup>[3]) => setup("/presets", "/presets", <OwnPresetsPage />, options);

  it("names each action with its preset", async () => {
    open();
    expect(await screen.findByRole("link", { name: "Verwenden: Mein Bericht" })).toHaveAttribute("href", "/presets/p1");
    expect(screen.getByRole("link", { name: "Bearbeiten: Mein Bericht" })).toHaveAttribute("href", "/presets/p1/edit");
    expect(screen.getByRole("link", { name: "Kopieren: Mein Bericht" })).toHaveAttribute(
      "href",
      "/presets/new?copy=p1",
    );
    expect(screen.getByRole("link", { name: "Neue Vorlage" })).toHaveAttribute("href", "/presets/new");
  });

  it("deletes by keyboard after saying what follows, and keeps the focus", async () => {
    open();
    (await screen.findByRole("button", { name: "Löschen: Mein Bericht" })).focus();
    await userEvent.keyboard("{Enter}");
    const dialog = screen.getByRole("dialog", { name: "„Mein Bericht“ löschen?" });
    expect(dialog).toHaveAccessibleDescription(/laufen aber ohne ihre Anweisungen weiter/);
    // The safe button has the focus; the next one deletes.
    expect(within(dialog).getByRole("button", { name: "Abbrechen" })).toHaveFocus();
    await userEvent.tab();
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(screen.getByText("Sie haben noch keine eigenen Vorlagen.")).toBeInTheDocument());
    expect(sent("DELETE").map((r) => r.url)).toEqual(["/api/v1/own-presets/p1"]);
    expect(screen.getByText(/Vorlagen, die Sie für sich anlegen/)).toHaveFocus();
  });

  it("only lists and deletes while own presets are switched off", async () => {
    list = { ...LIST, enabled: false };
    open();
    expect(await screen.findByRole("button", { name: "Löschen: Mein Bericht" })).toBeInTheDocument();
    expect(screen.getByText(/in dieser Installation ausgeschaltet/)).toBeInTheDocument();
    for (const name of [/^Verwenden/, /^Bearbeiten/, /^Kopieren/, /^Neue Vorlage/]) {
      expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
    }
  });

  it("offers no new one at the limit", async () => {
    list = { ...LIST, limit: 1 };
    open();
    expect(await screen.findByText(/Höchstzahl von 1 Vorlagen/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Neue Vorlage" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /^Kopieren/ })).not.toBeInTheDocument();
  });

  it("speaks English", async () => {
    open({ locale: "en" });
    expect(await screen.findByRole("link", { name: "Use: Mein Bericht" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New template" })).toBeInTheDocument();
    expect(screen.getByText(/the administration sees only how many there are/)).toBeInTheDocument();
  });
});

describe("the editor of an own preset", () => {
  it("creates an empty one by keyboard and goes on to its page", async () => {
    setup("/presets/new", "/presets/new", <OwnPresetEditPage />);
    const title = await screen.findByRole("textbox", { name: /^Titel/ });
    const save = screen.getByRole("button", { name: "Speichern" });
    expect(save).toBeDisabled();
    await userEvent.type(title, "Mein Bericht");
    await userEvent.type(screen.getByRole("textbox", { name: /^Anweisungen/ }), "Fasse zusammen.");
    screen.getByRole("checkbox", { name: "Vektorsuche" }).focus();
    await userEvent.keyboard(" ");
    await userEvent.type(screen.getByRole("textbox", { name: "Beispielfragen" }), "Eins{Enter}{Enter}Zwei");
    save.focus();
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(screen.getByText("Weiter zu /presets/p1")).toBeInTheDocument());
    expect(sent("POST")[0]?.body).toEqual({
      language: "de",
      title: "Mein Bericht",
      description: "",
      instructions: "Fasse zusammen.",
      tools: ["qdrant"],
      model: null,
      examples: ["Eins", "Zwei"],
    });
  });

  it("says when there are too many or too long example questions, and cuts nothing off", async () => {
    setup("/presets/new", "/presets/new", <OwnPresetEditPage />);
    await userEvent.type(await screen.findByRole("textbox", { name: /^Titel/ }), "Bericht");
    await userEvent.type(screen.getByRole("textbox", { name: /^Anweisungen/ }), "Kurz.");
    const examples = screen.getByRole("textbox", { name: "Beispielfragen" });
    const save = screen.getByRole("button", { name: "Speichern" });
    await userEvent.type(examples, "1{Enter}2{Enter}3{Enter}4{Enter}5{Enter}6{Enter}7");
    expect(examples).toHaveAccessibleDescription(/höchstens 6 Fragen möglich/);
    expect(save).toBeDisabled();
    await userEvent.clear(examples);
    await userEvent.click(examples);
    await userEvent.paste("x".repeat(201));
    expect(examples).toHaveAccessibleDescription(/mehr als 200 Zeichen/);
    expect(save).toBeDisabled();
    await userEvent.clear(examples);
    expect(save).toBeEnabled();
  });

  it("changes one, keeping what is not available until it is taken out", async () => {
    setup("/presets/p1/edit", "/presets/:id/edit", <OwnPresetEditPage />);
    const gone = await screen.findByRole("checkbox", { name: "paperless (zurzeit nicht verfügbar)" });
    expect(gone).toBeChecked();
    expect(screen.getByRole("combobox", { name: "Modell" })).toHaveDisplayValue("chat-old (zurzeit nicht verfügbar)");
    await userEvent.click(gone);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Modell" }), "");
    await userEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(sent("PUT")).toHaveLength(1));
    expect(sent("PUT")[0]?.url).toBe("/api/v1/own-presets/p1");
    expect(sent("PUT")[0]?.body).toMatchObject({ tools: ["qdrant"], model: null, revision: "v1" });
  });

  it("starts from a copy and says what was left out", async () => {
    setup("/presets/new?copy=paperless.invoice-check", "/presets/new", <OwnPresetEditPage />);
    expect(await screen.findByRole("textbox", { name: /^Titel/ })).toHaveValue("Rechnungen prüfen");
    expect(screen.getByText(/Nicht verfügbar für Sie: Paperless\./)).toBeInTheDocument();
    expect(screen.getByText(/schaltet ganze Werkzeugserver ein/)).toBeInTheDocument();
    expect(requests.map((r) => r.url)).toContain(
      "/api/v1/own-presets/draft?copy=paperless.invoice-check&language=de",
    );
    // Nothing is stored until it is saved.
    expect(sent("POST")).toEqual([]);
  });

  it("starts from a conversation", async () => {
    setup("/presets/new?conversation=c1", "/presets/new", <OwnPresetEditPage />);
    await screen.findByRole("textbox", { name: /^Titel/ });
    expect(requests.map((r) => r.url)).toContain("/api/v1/own-presets/draft?conversation=c1&language=de");
  });

  it("offers no form for a new one at the limit", async () => {
    list = { ...LIST, limit: 1 };
    setup("/presets/new?conversation=c1", "/presets/new", <OwnPresetEditPage />);
    expect(await screen.findByText(/Höchstzahl von 1 Vorlagen/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("writes nothing while own presets are switched off", async () => {
    list = { ...LIST, enabled: false };
    setup("/presets/new", "/presets/new", <OwnPresetEditPage />);
    expect(await screen.findByText(/in dieser Installation ausgeschaltet/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });
});

describe("an own preset where presets are used", () => {
  const detail: PresetDetail = {
    id: "p1",
    title: { de: "Mein Bericht" },
    description: {},
    own: true,
    examples: {},
    offered: true,
    tools: [],
    left_out: ["Paperless"],
    left_out_other: 0,
    model: null,
    model_left_out: null,
  };
  const page = (value: PresetDetail) =>
    setup(`/presets/${value.id}`, "/presets/:id", <PresetPage />, {
      seed: [
        [keys.preset(value.id), value],
        [keys.presets, { items: [], own_enabled: true, own_count: 1 }],
      ],
    });

  it("is marked as such and leads to its editor", () => {
    page(detail);
    expect(screen.getByText("Eigene Vorlage")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Bearbeiten" })).toHaveAttribute("href", "/presets/p1/edit");
    expect(screen.getByText(/Nicht verfügbar für Sie: Paperless\./)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Als eigene Vorlage kopieren" })).not.toBeInTheDocument();
  });

  it("can be made from an offered one", () => {
    page({ ...detail, id: "eins", own: false });
    expect(screen.getByRole("link", { name: "Als eigene Vorlage kopieren" })).toHaveAttribute(
      "href",
      "/presets/new?copy=eins",
    );
  });

  it("is not offered for copying where only an administrator sees the preset", () => {
    page({ ...detail, id: "neu", own: false, offered: false });
    expect(screen.queryByRole("link", { name: "Als eigene Vorlage kopieren" })).not.toBeInTheDocument();
  });

  it("is named in its conversation, also while switched off", () => {
    setup(
      "/",
      "/",
      <PresetNote
        preset={{
          id: "p1",
          title: { de: "Mein Bericht" },
          version: "1",
          left_out: [],
          left_out_other: 0,
          model_left_out: null,
          own: true,
          off: true,
        }}
      />,
    );
    expect(screen.getByText("Eigene Vorlage: Mein Bericht")).toBeInTheDocument();
    expect(screen.getByText(/ohne die Anweisungen der Vorlage weiter/)).toBeInTheDocument();
  });
});
