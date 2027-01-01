// The notices of debug (TEL-16) and the switch for one's own conversations (TEL-19): a message
// names the notices that were on the page when it was sent, and nothing else.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Link, MemoryRouter } from "react-router";

import { DEFAULT_SETTINGS, keys, NOTICES_MS } from "@/api/queries";
import type { Conversation, DebugNotices as Notices, Me, OwnDebug, Readable } from "@/api/types";
import { ConversationView } from "@/features/chat/ConversationView";
import { TurnProvider } from "@/features/chat/turns";
import { DebugNotices } from "@/features/debug/DebugNotices";
import { AWAY_MS, LOOK_MS, NOTICE_HEADER, READ_MS, shownNotices } from "@/features/debug/shown";
import { I18nProvider, type Locale } from "@/i18n";

const DAY = 24 * 3600;
const BY_DEFAULT: Readable = { written: true, personal: false, files: false, projects_with_files: false, tables: false, mail: false };
const OWN: Readable = { ...BY_DEFAULT, personal: true };
const NONE: Notices = { central: null, own: null, own_readable: OWN, can_exclude: false, waiting: false };
const CENTRAL: NonNullable<Notices["central"]> = {
  id: "c-1",
  expires_at: "2027-01-08T14:00:00Z",
  seconds_left: 3 * DAY,
  max_class: "internal",
  readable: BY_DEFAULT,
  can_exclude: false,
};
const OFF: OwnDebug = {
  available: true,
  active: false,
  notice: null,
  expires_at: null,
  seconds_left: null,
  number: null,
  ended: null,
};
const ON: OwnDebug = {
  ...OFF,
  active: true,
  notice: "o-1",
  expires_at: "2027-01-02T14:00:00Z",
  seconds_left: DAY,
  number: "12345678",
};

let notices: Notices;
let own: OwnDebug;
let requests: { method: string; url: string; headers: Record<string, string> }[];
let down: number;

function answer(url: string, init?: RequestInit): Response {
  const json = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  const method = init?.method ?? "GET";
  requests.push({ method, url, headers: (init?.headers ?? {}) as Record<string, string> });
  if (url === "/api/v1/debug") return down ? json({}, down) : json(notices);
  if (url === "/api/v1/me/debug") {
    notices = {
      ...notices,
      own: method === "PUT" ? { id: "a-1", expires_at: ON.expires_at!, seconds_left: DAY } : null,
    };
    own = method === "PUT" ? { ...ON, notice: "a-1", number: null } : { ...OFF, ended: "off" };
    return json(own);
  }
  if (url.endsWith("/debug/exclusion")) {
    if (down) return json({}, down);
    own = { ...OFF, excluded: true };
    return json(own);
  }
  if (url.endsWith("/debug")) {
    if (method === "PUT") own = ON;
    if (method === "DELETE") own = { ...OFF, number: ON.number, ended: "off" };
    return json(own);
  }
  if (url.endsWith("/messages")) return new Response("", { headers: { "content-type": "text/event-stream" } });
  return json({ id: "k1", messages: [], title: "", items: [], models: [] });
}

interface Options {
  me?: Partial<Me>;
  locale?: Locale;
  conversation?: Partial<Conversation>;
  path?: string;
}

function show({ me, locale = "de", conversation, path = "/c/k1" }: Options = {}) {
  requests = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => Promise.resolve(answer(String(url), init))),
  );
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.me, {
    partner_name: "papaia",
    settings: DEFAULT_SETTINGS,
    mail: { enabled: false },
    mcp: null,
    debug: true,
    ...me,
  } as Me);
  client.setQueryData(keys.models, { models: [], default: null });
  client.setQueryData(keys.conversation("k1"), { id: "k1", title: "", messages: [], memory: true, ...conversation });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider locale={locale}>
        <MemoryRouter initialEntries={[path]}>
          <TurnProvider>
            <DebugNotices />
            <ConversationView conversationId="k1" />
            <Link to="/c/k2">Anderes Gespräch</Link>
          </TurnProvider>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

// jsdom has no layout: every element has one row in view, with nothing over it, unless a test says
// otherwise. The point that is asked for belongs to the element whose rows were read last.
const ROW = { left: 10, top: 10, width: 100, height: 20 };
function layout({
  rows = [ROW],
  over = null,
  covers = () => true,
}: {
  rows?: (typeof ROW)[];
  over?: Element | null;
  /** What `over` lies on; everything unless said. */
  covers?: (element: Element) => boolean;
} = {}): () => void {
  let asked: Element | null = null;
  const boxes = rows.map((row) => ({ ...row, right: row.left + row.width, bottom: row.top + row.height }));
  const ask = (element: Element) => void (asked = element);
  HTMLElement.prototype.getClientRects = function (this: HTMLElement) {
    ask(this);
    return boxes as unknown as DOMRectList;
  };
  document.elementFromPoint = () => (over && asked && covers(asked) ? over : asked);
  return () => void layout();
}
const clientRects = HTMLElement.prototype.getClientRects;
/** Until the notices on the page count. */
const read = (ids: string[]) => waitFor(() => expect(shownNotices().sort()).toEqual(ids), { timeout: READ_MS + 1500 });

const central = () => document.querySelector<HTMLElement>('[data-debug-case="c-1"]');
const notice = () => screen.findByRole("region", { name: "Debug" });
const unfold = async () => userEvent.click(await screen.findByRole("button", { name: "Einzelheiten" }));
const write = async (text: string) => {
  await userEvent.type(screen.getByRole("textbox"), text);
  await userEvent.click(screen.getByRole("button", { name: "Senden" }));
};
const named = () => requests.filter((r) => r.url.endsWith("/messages")).map((r) => r.headers[NOTICE_HEADER]);

beforeEach(() => {
  notices = NONE;
  own = OFF;
  down = 0;
  layout();
});

afterEach(() => {
  HTMLElement.prototype.getClientRects = clientRects;
  Reflect.deleteProperty(document, "elementFromPoint");
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("TEL-16: the notice of debug of all conversations", () => {
  it("is there before the first message, says what, until when and what is possible, and cannot be closed", async () => {
    notices = { ...NONE, central: CENTRAL };
    show();
    const area = await notice();
    // What is in view without a click: what it means, whom it concerns and until when.
    expect(screen.getByText("Was Sie schreiben, wird aufgezeichnet und ist für Zuständige lesbar.")).toBeVisible();
    expect(central()).toHaveTextContent("alle Nutzer bis 08.01.2027, 15:00");
    const details = within(area).getByText(/^Lesbar sind: was Sie schreiben \(auch Persönliches\)\./);
    expect(details).not.toBeVisible();
    expect(within(area).getAllByRole("button").map((b) => b.textContent)).toEqual(["Einzelheiten"]);
    await unfold();
    expect(details).toBeVisible();
    expect(screen.getByText("Einzelne Gespräche lassen sich derzeit nicht ausnehmen.")).toBeVisible();
    await read(["c-1"]);
    await write("Hallo");
    await waitFor(() => expect(named()).toEqual(["c-1"]));
  });

  describe("counts for a message only what could be read", () => {
    beforeEach(() => void vi.useFakeTimers({ shouldAdvanceTime: true }));
    const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    const shown = async () => {
      notices = { ...NONE, central: CENTRAL };
      show();
      await waitFor(() => expect(central()).toBeInTheDocument());
    };

    it("after two seconds, not before, and the person sends at once all the same", async () => {
      await shown();
      await pass(READ_MS - 600);
      expect(shownNotices()).toEqual([]);
      await write("Hallo");
      await waitFor(() => expect(named()).toEqual([undefined]));
      await pass(READ_MS);
      expect(shownNotices()).toEqual(["c-1"]);
    });

    it.each<[string, () => () => void]>([
      ["something lies over it", () => layout({ over: document.createElement("dialog") })],
      [
        "only the sentence above it is covered",
        () => layout({ over: document.createElement("div"), covers: (element) => element.tagName === "P" }),
      ],
      [
        "only its own words are covered",
        () => layout({ over: document.createElement("div"), covers: (element) => element.hasAttribute("data-debug-case") }),
      ],
      ["a part of it is cut off", () => layout({ rows: [ROW, { ...ROW, top: window.innerHeight - 5 }] })],
      [
        "the keyboard of a phone takes its place",
        () => {
          vi.stubGlobal("visualViewport", { offsetLeft: 0, offsetTop: 200, width: 320, height: 300 });
          return () => vi.stubGlobal("visualViewport", undefined);
        },
      ],
      [
        "the tab is not shown",
        () => {
          const state = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
          return () => state.mockRestore();
        },
      ],
    ])("not while %s, and the time begins anew", async (_, disturb) => {
      await shown();
      await pass(READ_MS - 600);
      const end = disturb();
      await pass(2 * READ_MS);
      expect(shownNotices()).toEqual([]);
      end();
      await pass(READ_MS - 600);
      expect(shownNotices()).toEqual([]);
      await pass(600 + LOOK_MS);
      expect(shownNotices()).toEqual(["c-1"]);
      // Read once, it may go behind the keyboard while the person writes.
      const endAgain = disturb();
      await pass(10 * READ_MS);
      expect(shownNotices()).toEqual(["c-1"]);
      endAgain();
    });

    it.each<[string, () => void]>([
      [
        "another case comes up",
        () => void (own = ON),
      ],
      [
        "what the person writes can be read now",
        () => void (notices = { ...NONE, central: { ...CENTRAL, readable: { ...BY_DEFAULT, written: true } } }),
      ],
    ])("anew when %s", async (_, change) => {
      notices = { ...NONE, central: { ...CENTRAL, readable: { ...BY_DEFAULT, written: false } } };
      show();
      await waitFor(() => expect(central()).toBeInTheDocument());
      await pass(READ_MS + LOOK_MS);
      expect(shownNotices()).toEqual(["c-1"]);
      const before = document.querySelector(".debug-on")!.textContent;
      change();
      await pass(NOTICES_MS - READ_MS);
      await waitFor(() => expect(document.querySelector(".debug-on")!.textContent).not.toBe(before));
      expect(shownNotices()).toEqual([]);
      await pass(READ_MS + LOOK_MS);
      expect(shownNotices()).toContain("c-1");
    });

    it("no longer once it was taken off the page", async () => {
      await shown();
      await pass(READ_MS + LOOK_MS);
      expect(shownNotices()).toEqual(["c-1"]);
      central()!.remove();
      expect(shownNotices()).toEqual([]);
    });

    it("by the clock: a device that slept for half an hour begins anew", async () => {
      await shown();
      await pass(READ_MS + LOOK_MS);
      // No timer ran and the page's own time stood still.
      vi.setSystemTime(Date.now() + AWAY_MS);
      expect(shownNotices()).toEqual([]);
    });

    it("anew where the notice says something else", async () => {
      await shown();
      await pass(READ_MS + LOOK_MS);
      expect(shownNotices()).toEqual(["c-1"]);
      notices = { ...NONE, central: { ...CENTRAL, readable: { ...BY_DEFAULT, files: true } } };
      await pass(NOTICES_MS - READ_MS);
      await waitFor(() => expect(screen.getByText(/^Lesbar sind: was Sie schreiben \(auch Persönliches\), Texte aus Dateien\./)).toBeInTheDocument());
      expect(shownNotices()).toEqual([]);
      await pass(READ_MS + LOOK_MS);
      expect(shownNotices()).toEqual(["c-1"]);
    });

    it("anew after half an hour in the background, not after a short while", async () => {
      await shown();
      await pass(READ_MS + LOOK_MS);
      const state = vi.spyOn(document, "visibilityState", "get");
      state.mockReturnValue("hidden");
      await pass(AWAY_MS - 60_000);
      state.mockReturnValue("visible");
      expect(shownNotices()).toEqual(["c-1"]);
      state.mockReturnValue("hidden");
      await pass(AWAY_MS + 1000);
      state.mockReturnValue("visible");
      expect(shownNotices()).toEqual([]);
      state.mockRestore();
    });

    it("anew beside another conversation", async () => {
      await shown();
      await pass(READ_MS + LOOK_MS);
      expect(shownNotices()).toEqual(["c-1"]);
      await userEvent.click(screen.getByRole("link", { name: "Anderes Gespräch" }));
      expect(shownNotices()).toEqual([]);
      await pass(READ_MS + LOOK_MS);
      expect(shownNotices()).toEqual(["c-1"]);
    });

    it("anew for another release", async () => {
      await shown();
      await pass(READ_MS + LOOK_MS);
      notices = { ...NONE, central: { ...CENTRAL, id: "c-2" } };
      await pass(NOTICES_MS - READ_MS);
      await waitFor(() => expect(document.querySelector('[data-debug-case="c-2"]')).toBeInTheDocument());
      expect(shownNotices()).toEqual([]);
      await pass(READ_MS + LOOK_MS);
      expect(shownNotices()).toEqual(["c-2"]);
    });
  });

  it("is one notice for all cases that apply", async () => {
    notices = { ...NONE, central: CENTRAL, own: { id: "a-1", expires_at: ON.expires_at!, seconds_left: DAY } };
    own = ON;
    show();
    const area = await notice();
    await waitFor(() => expect(area).toHaveTextContent("Debug: alle Nutzer bis 08.01.2027, 15:00, dieses Gespräch."));
    expect(screen.getAllByRole("region")).toEqual([area]);
    await read(["c-1", "o-1"]);
  });

  it("comes up in a page that is open, and only then a message names it", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    show();
    await waitFor(() => expect(requests.some((r) => r.url === "/api/v1/debug")).toBe(true));
    notices = { ...NONE, central: CENTRAL };
    expect(central()).not.toBeInTheDocument();
    expect(shownNotices()).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(NOTICES_MS + 100));
    expect(central()).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(READ_MS + LOOK_MS));
    expect(shownNotices()).toEqual(["c-1"]);
    // Ended by hand: gone with the next look.
    notices = NONE;
    await act(() => vi.advanceTimersByTimeAsync(NOTICES_MS + 100));
    expect(central()).not.toBeInTheDocument();
    expect(shownNotices()).toEqual([]);
  });

  it("names nothing in a message from a page without the notice", async () => {
    show();
    await screen.findByText("Problem melden: Debug einschalten", { selector: "summary" });
    await write("Hallo");
    await waitFor(() => expect(named()).toEqual([undefined]));
  });

  it("goes with the end to the second, also while nobody answers", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    notices = { ...NONE, central: { ...CENTRAL, seconds_left: 10 } };
    show();
    await waitFor(() => expect(central()).toBeInTheDocument());
    down = 503;
    await act(() => vi.advanceTimersByTimeAsync(8_000));
    expect(central()).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(2_500));
    expect(central()).not.toBeInTheDocument();
    expect(shownNotices()).toEqual([]);
  });

  it("stays while work-bff cannot be asked, and an ended session takes nobody away", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    notices = { ...NONE, central: CENTRAL };
    show();
    await waitFor(() => expect(central()).toBeInTheDocument());
    down = 401;
    const before = window.location.href;
    await act(() => vi.advanceTimersByTimeAsync(2 * NOTICES_MS));
    expect(central()).toBeInTheDocument();
    expect(window.location.href).toBe(before);
  });

  it("is not asked for where there can be no debug", async () => {
    show({ me: { debug: false } });
    await screen.findByRole("textbox");
    expect(requests.filter((r) => r.url.includes("debug"))).toEqual([]);
    expect(document.querySelector(".debug-notices")).not.toBeInTheDocument();
    expect(screen.queryByText("Problem melden: Debug einschalten", { selector: "summary" })).not.toBeInTheDocument();
  });

  it("is there in English and says what taking out is possible", async () => {
    notices = { ...NONE, central: { ...CENTRAL, can_exclude: true } };
    show({ locale: "en" });
    expect(await screen.findByText("What you write is recorded and can be read by those in charge.")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(screen.getByText("You can leave out single conversations.")).toBeVisible();
    expect(screen.getByText(/^Can be read: what you write \(personal things too\)\./)).toBeVisible();
  });
});

describe("TEL-16: what people are told is all there is", () => {
  const words: Record<Locale, RegExp[]> = {
    de: [
      /Kennwörter und Schlüssel werden entfernt, soweit sie erkennbar sind\..*gelingt das nicht immer/,
      /eigenen Angaben, Projektanweisungen, Tabellen sowie Texte aus Dateien und E-Mails/,
      /kann sie lesen/,
      /spätestens nach 14 Tagen gelöscht, in Sicherungen erst mit deren Ablauf/,
      /erst mit der Nummer erkennbar, außer es steht im Text/,
    ],
    en: [
      /Passwords and keys are removed where they can be recognised\..*does not always work/,
      /own details, project instructions, tables, and texts from files and emails/,
      /can read them/,
      /deleted after 14 days at the latest, in backups only when they expire/,
      /only with the number, unless a text says it/,
    ],
  };

  it.each(["de", "en"] as const)("in the notice and before switching on (%s)", async (locale) => {
    own = ON;
    const shown = show({ locale });
    const area = await notice();
    for (const text of words[locale]) expect(area).toHaveTextContent(text);
    shown.unmount();
    own = OFF;
    show({ locale });
    const offer = await screen.findByText(locale === "de" ? "Problem melden: Debug einschalten" : "Report a problem: switch debug on", {
      selector: "summary",
    });
    for (const text of words[locale]) expect(offer.closest("details")).toHaveTextContent(text);
  });

  // What is redacted follows from the classes of the installation; the page adds nothing.
  it.each([
    [
      BY_DEFAULT,
      "Lesbar sind: was Sie schreiben (auch Persönliches). Geschwärzt werden, bevor sie den Arbeitsplatz verlassen: persönliche Angaben, eigene Vorlagen und Projektanweisungen, Texte aus Dateien, Projekte mit Dateien, Tabellen aus Analysen, E-Mails.",
      "Can be read: what you write (personal things too). Redacted before they leave the workplace: personal details, own templates and project instructions, texts from files, projects with files, tables of analyses, emails.",
    ],
    [
      { ...BY_DEFAULT, files: true },
      "Lesbar sind: was Sie schreiben (auch Persönliches), Texte aus Dateien. Geschwärzt werden, bevor sie den Arbeitsplatz verlassen: persönliche Angaben, eigene Vorlagen und Projektanweisungen, Projekte mit Dateien, Tabellen aus Analysen, E-Mails.",
      "Can be read: what you write (personal things too), texts from files. Redacted before they leave the workplace: personal details, own templates and project instructions, projects with files, tables of analyses, emails.",
    ],
    [
      { written: true, personal: true, files: true, projects_with_files: true, tables: true, mail: true },
      "Lesbar sind: was Sie schreiben (auch Persönliches), persönliche Angaben, eigene Vorlagen und Projektanweisungen, Texte aus Dateien, Projekte mit Dateien, Tabellen aus Analysen, E-Mails.",
      "Can be read: what you write (personal things too), personal details, own templates and project instructions, texts from files, projects with files, tables of analyses, emails.",
    ],
  ])("names what work-bff redacts and nothing else (%#)", async (readable, german, english) => {
    notices = { ...NONE, central: { ...CENTRAL, readable } };
    const first = show();
    expect(await screen.findByText(german)).toBeInTheDocument();
    first.unmount();
    show({ locale: "en" });
    expect(await screen.findByText(english)).toBeInTheDocument();
  });

  it("does not say that what people write can be read where it is redacted", async () => {
    notices = { ...NONE, central: { ...CENTRAL, readable: { ...BY_DEFAULT, written: false } } };
    show();
    expect(await screen.findByText("Gespräche werden aufgezeichnet. Was Sie schreiben, wird dabei geschwärzt.")).toBeVisible();
    expect(screen.queryByText(/ist für Zuständige lesbar/)).not.toBeInTheDocument();
  });

  it("says that debug of all goes on where one's own has ended", async () => {
    notices = { ...NONE, central: CENTRAL };
    own = { ...OFF, ended: "off", number: "12345678" };
    show();
    expect(await screen.findByText(/läuft weiter, auch für dieses/)).toBeInTheDocument();
  });

  it("is said by a screen reader in a region that was there before, without the time left", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { container } = show();
    const region = container.querySelector<HTMLElement>('.debug-notices > [role="status"]')!;
    expect(region).toBeEmptyDOMElement();
    notices = { ...NONE, central: CENTRAL };
    own = ON;
    // Switched on in another window: this one finds it with the next look.
    await act(() => vi.advanceTimersByTimeAsync(NOTICES_MS + 100));
    expect(region).toBeInTheDocument();
    expect(region).toHaveTextContent("ist für Zuständige lesbar. alle Nutzer. dieses Gespräch.");
    for (const status of screen.getAllByRole("status")) expect(status).not.toHaveTextContent(/noch \d+/);
  });
});

describe("TEL-15: the second person", () => {
  it("is led to the request that waits", async () => {
    notices = { ...NONE, waiting: true };
    show({ me: { telemetry: true } });
    expect(await screen.findByRole("region", { name: "Antrag auf Debug" })).toHaveTextContent(/wartet auf Ihre Freigabe/);
    expect(screen.getByRole("link", { name: "Antrag ansehen" })).toHaveAttribute("href", "/admin/telemetry");
  });

  it("is not led to the page that is open", async () => {
    notices = { ...NONE, central: CENTRAL, waiting: true };
    show({ me: { telemetry: true }, path: "/admin/telemetry" });
    await waitFor(() => expect(central()).toBeInTheDocument());
    expect(screen.queryByRole("region", { name: "Antrag auf Debug" })).not.toBeInTheDocument();
  });
});

describe("TEL-19: debug of one's own conversations", () => {
  const open = async () => userEvent.click(await screen.findByText("Problem melden: Debug einschalten", { selector: "summary" }));

  it("is switched on for this conversation unless the person chooses all, by keyboard", async () => {
    show();
    await open();
    expect(screen.getByRole("radio", { name: "Nur dieses Gespräch" })).toBeChecked();
    expect(screen.queryByText(/zusammenführen/)).not.toBeInTheDocument();
    act(() => screen.getByRole("button", { name: "Einschalten" }).focus());
    await userEvent.keyboard("{Enter}");
    // The details stand open now, for the number.
    const area = await notice();
    expect(within(area).getByText(/noch 24 Std/)).toBeVisible();
    expect(within(area).getByText("1234 5678")).toBeVisible();
    expect(requests.filter((r) => r.method === "PUT").map((r) => r.url)).toEqual(["/api/v1/conversations/k1/debug"]);
    await waitFor(() => expect(screen.getByRole("button", { name: "Einzelheiten" })).toHaveFocus());
    await read(["o-1"]);
    await write("Hallo");
    await waitFor(() => expect(named()).toEqual(["o-1"]));
  });

  it("warns at the choice of all, which shows above every page", async () => {
    show();
    await open();
    await userEvent.click(screen.getByRole("radio", { name: "Alle meine Gespräche" }));
    expect(screen.getByText(/unter Umständen zusammenführen/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Einschalten" }));
    const area = await notice();
    expect(requests.filter((r) => r.method === "PUT").map((r) => r.url)).toEqual(["/api/v1/me/debug"]);
    expect(await screen.findByText(/kommt mit der nächsten Antwort/)).toBeInTheDocument();
    await userEvent.click(within(area).getByRole("button", { name: "Für alle ausschalten" }));
    await waitFor(() => expect(area).not.toBeInTheDocument());
  });

  it("copies the number, and says why it ended with the way to begin again", async () => {
    own = ON;
    show();
    const copied = vi.fn(() => Promise.resolve());
    vi.stubGlobal("navigator", Object.assign(Object.create(navigator), { clipboard: { writeText: copied } }));
    await unfold();
    const here = await notice();
    within(here).getByRole("button", { name: "Nummer kopieren" }).click();
    await waitFor(() => expect(copied).toHaveBeenCalledWith("12345678"));
    await userEvent.click(within(here).getByRole("button", { name: "Für dieses Gespräch ausschalten" }));
    await userEvent.click(await screen.findByText(/ist ausgeschaltet/, { selector: "summary" }));
    expect(screen.getByText("1234 5678")).toBeVisible();
    expect(shownNotices()).toEqual([]);
    await userEvent.click(screen.getByRole("button", { name: "Einschalten" }));
    expect(await notice()).toHaveTextContent("dieses Gespräch");
  });

  it("explains that a conversation comes under all only once", async () => {
    notices = { ...NONE, own: { id: "a-1", expires_at: ON.expires_at!, seconds_left: DAY } };
    own = { ...OFF, ended: "expired", number: "12345678" };
    show();
    await unfold();
    expect(await screen.findByText(/ist abgelaufen/)).toBeVisible();
    expect(await screen.findByText(/gehört nur einmal dazu/)).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Einschalten" }));
    expect(requests.filter((r) => r.method === "PUT").map((r) => r.url)).toEqual(["/api/v1/conversations/k1/debug"]);
  });

  it("leads to the switch of the memory before the first answer, and to a new conversation after it", async () => {
    own = ON;
    const first = show({ me: { memory: { url: null } } });
    await unfold();
    await userEvent.click(await screen.findByRole("button", { name: "Zum Schalter für das Gedächtnis" }));
    expect(screen.getByRole("switch", { name: /Gedächtnis/ })).toHaveFocus();
    first.unmount();
    const message = { id: "m1", role: "assistant" as const, content: "x", reasoning: null, status: "complete" as const };
    show({
      me: { memory: { url: null } },
      conversation: { messages: [{ ...message, error: null, model: null, created_at: "2027-01-01T08:00:00Z" }] },
    });
    await unfold();
    expect(await screen.findByRole("link", { name: "Neues Gespräch ohne Gedächtnis beginnen" })).toHaveAttribute("href", "/");
  });

  it("cannot be switched on while nothing is recorded", async () => {
    own = { ...OFF, available: false, ended: "off", number: "12345678" };
    show();
    await userEvent.click(await screen.findByText(/ist ausgeschaltet/, { selector: "summary" }));
    expect(screen.queryByRole("button", { name: "Einschalten" })).not.toBeInTheDocument();
  });
});

describe("TEL-21: a conversation taken out of debug of all", () => {
  const button = () => screen.queryByRole("button", { name: "Dieses Gespräch ausnehmen" });

  it("is taken out after a question, by keyboard, and says so", async () => {
    notices = { ...NONE, central: { ...CENTRAL, can_exclude: true } };
    show();
    await unfold();
    expect(await screen.findByText(/Sie können einzelne Gespräche ausnehmen/)).toBeVisible();
    act(() => button()!.focus());
    await userEvent.keyboard("{Enter}");
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("wird gelöscht");
    expect(dialog).toHaveTextContent("lässt sich nicht zurücknehmen");
    expect(requests.some((r) => r.method === "POST")).toBe(false);
    await userEvent.click(within(dialog).getByRole("button", { name: "Ausnehmen" }));
    await waitFor(() => expect(document.getElementById("debug-excluded")).toHaveFocus());
    // The line on top no longer says that this conversation is recorded.
    expect(screen.queryByText(/wird aufgezeichnet und ist/)).not.toBeInTheDocument();
    expect(button()).not.toBeInTheDocument();
    expect(requests.filter((r) => r.method === "POST").map((r) => r.url)).toEqual([
      "/api/v1/conversations/k1/debug/exclusion",
    ]);
  });

  it("is not offered where the administration does not allow it, and the notice says so", async () => {
    notices = { ...NONE, central: CENTRAL };
    show();
    await unfold();
    expect(await screen.findByText(/lassen sich derzeit nicht ausnehmen/)).toBeVisible();
    await screen.findByText("Problem melden: Debug einschalten");
    expect(button()).not.toBeInTheDocument();
  });

  it("is not offered while there is no debug of all", async () => {
    show();
    await screen.findByText("Problem melden: Debug einschalten", { selector: "summary" });
    expect(button()).not.toBeInTheDocument();
  });

  it("can be recorded again only by itself, and the switch says that it was out", async () => {
    notices = {
      ...NONE,
      central: { ...CENTRAL, can_exclude: true },
      own: { id: "a-1", expires_at: ON.expires_at!, seconds_left: DAY },
    };
    own = { ...OFF, ended: "off", excluded: true };
    show();
    await unfold();
    await screen.findByText("Debug wieder einschalten");
    expect(screen.getByText(/war ausgenommen. Mit dem Einschalten wird es wieder aufgezeichnet/)).toBeVisible();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.queryByText(/gehört nur einmal dazu/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Einschalten" }));
    expect(requests.filter((r) => r.method === "PUT").map((r) => r.url)).toEqual(["/api/v1/conversations/k1/debug"]);
  });

  it("can be taken out again after the person switched debug on for it", async () => {
    notices = { ...NONE, central: { ...CENTRAL, can_exclude: true } };
    own = { ...ON, excluded: true };
    show();
    await unfold();
    expect(await screen.findByText(/wieder aufgezeichnet, weil Sie Debug dafür eingeschaltet haben/)).toBeVisible();
    await userEvent.click(button()!);
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Ausnehmen" }));
    expect(await screen.findByText("Dieses Gespräch ist vom Debug ausgenommen.", { selector: "#debug-excluded" })).toHaveFocus();
    await read(["c-1"]);
  });

  it.each([true, false])("offers to delete what was recorded since (debug of all on: %s)", async (on) => {
    notices = { ...NONE, can_exclude: true, central: on ? { ...CENTRAL, can_exclude: true } : null };
    own = { ...OFF, excluded: true, recorded_since: true, ended: "off", number: "12345678" };
    show();
    if (on) await unfold();
    else await userEvent.click(await screen.findByText(/ist ausgeschaltet/, { selector: "summary" }));
    expect(await screen.findByText(/davon aufgezeichnet hat, löschen Sie mit „Dieses Gespräch ausnehmen“/)).toBeVisible();
    await userEvent.click(button()!);
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Ausnehmen" }));
    await waitFor(() => expect(button()).not.toBeInTheDocument());
  });
});
