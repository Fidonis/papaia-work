import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";

import { DEFAULT_SETTINGS, keys } from "@/api/queries";
import type { Conversation, Me, ModelList } from "@/api/types";
import { ChatPage } from "@/features/chat/ChatPage";
import { TurnProvider } from "@/features/chat/turns";
import { ToastProvider } from "@/frame/toasts";
import { I18nProvider } from "@/i18n";
import { htmlBlocks, isPage, latestPage } from "@/lib/htmlPages";

import frameScript from "../../../../src/work-bff/work_bff/api/preview_frame.js?raw";
import { FRAME } from "../../frame/fixture";

const PAGE = "<!DOCTYPE html>\n<html><body><h1>Angebot</h1></body></html>";
const answerWith = (block: string) => `Hier ist die Seite:\n\n\`\`\`html\n${block}\n\`\`\`\n`;

describe("the pages of an answer", () => {
  it("are the closed blocks of the language html", () => {
    const text = `\`\`\`js\nx\n\`\`\`\n~~~~HTML\n<p>a</p>\n~~~~\n\`\`\`\`html\n\`\`\`\n<b>\n\`\`\`\`\n\`\`\`html\n<p>open`;

    expect(htmlBlocks(text)).toEqual(["<p>a</p>", "```\n<b>"]);
  });

  it("are whole documents, not snippets", () => {
    expect(isPage(PAGE)).toBe(true);
    expect(isPage("<body><p>x</p></body>")).toBe(true);
    expect(isPage("<p>x</p>")).toBe(false);
    expect(isPage("<header>x</header>")).toBe(false);
  });

  it("are taken from the newest answer that has one", () => {
    const messages = [
      { id: "1", role: "assistant", content: answerWith(PAGE) },
      { id: "2", role: "user", content: answerWith("<html>mine</html>") },
      { id: "3", role: "assistant", content: answerWith("<em>snippet</em>") },
    ];

    expect(latestPage(messages)).toEqual({ messageId: "1", html: PAGE });
    expect(latestPage(messages.slice(2))).toBeNull();
  });
});

/** The frame's script on a document of its own, as the frame runs it. */
function frame() {
  const page = document.implementation.createHTMLDocument("frame");
  const parent = { postMessage: vi.fn() };
  let listener: (event: { source: unknown; data: unknown }) => void = () => undefined;
  const listen = (_type: string, added: typeof listener) => {
    listener = added;
  };
  new Function("addEventListener", "parent", "document", "DOMParser", frameScript)(listen, parent, page, DOMParser);
  return { page, parent, send: (html: string, source: unknown = parent) => listener({ source, data: { html } }) };
}

describe("the frame of the preview", () => {
  it("says that it is there, and shows what the page around it sends, once", () => {
    const { page, parent, send } = frame();
    expect(parent.postMessage).toHaveBeenCalledWith({ type: "papaia-preview-ready" }, "*");

    send("<p>von woanders</p>", {});
    expect(page.body.textContent).toBe("");
    send("<h1>Erstens</h1>");
    send("<h1>Zweitens</h1>");

    expect(page.body.textContent).toBe("Erstens");
  });

  it("keeps the style and takes out what runs, loads or points elsewhere", () => {
    const { page, send } = frame();

    send(`<!DOCTYPE html><html><head>
      <meta http-equiv="refresh" content="0;url=https://example.org/">
      <link rel="preconnect" href="https://secret.example.org"><link rel="dns-prefetch" href="//a.example.org">
      <base href="https://example.org/"><style>h1 { color: red }</style>
      <script>parent.alert(1)</script></head><body onload="x()">
      <h1 style="color: blue">Titel</h1>
      <a id="out" href="https://example.org/a" ping="https://example.org/p" target="_blank">raus</a>
      <a id="in" href="#unten">unten</a>
      <form action="https://example.org/f"><button formaction="https://example.org/g">x</button></form>
      <iframe src="https://example.org/"></iframe><object data="x"></object><embed src="x">
      <template><link rel="preconnect" href="https://t.example.org"></template>
      <svg><a href="https://example.org/s"><set attributeName="href" to="https://example.org/t"/>
      <animate attributeName=" xlink:href " values="https://example.org/u"/><text>s</text></a></svg>
      <math href="https://example.org/m"><mrow id="row" xlink:href="https://example.org/n"><mi>x</mi></mrow></math>
      <img alt="x" src="nothing" onerror="y()">
      </body></html>`);

    const written = page.documentElement.outerHTML;
    expect(written).not.toMatch(/example\.org|<script|onload|onerror|preconnect|refresh/);
    expect(page.querySelector("style")?.textContent).toContain("color: red");
    expect(page.querySelector("h1")?.getAttribute("style")).toBe("color: blue");
    expect(page.querySelector("#in")?.getAttribute("href")).toBe("#unten");
    expect(page.querySelector("#out")?.hasAttribute("href")).toBe(false);
    expect(page.querySelectorAll("iframe, object, embed, template, base, link, set, animate")).toHaveLength(0);
  });
});

const AT = "2026-02-01T08:00:00Z";

function open(content: string) {
  const message = { reasoning: null, status: "complete", error: null, model: null, created_at: AT } as const;
  const conversation: Conversation = {
    id: "c1",
    title: "Seite",
    model: null,
    created_at: AT,
    updated_at: AT,
    messages: [
      { ...message, id: "m1", role: "user", content: "Eine Seite, bitte." },
      { ...message, id: "m2", role: "assistant", content },
    ],
  };
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(conversation)));
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.frame("de"), FRAME);
  client.setQueryData(keys.me, { csrf_token: "t", partner_name: "papaia", settings: DEFAULT_SETTINGS } as Me);
  client.setQueryData<ModelList>(keys.models, { models: ["m"], default: "m" });
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider locale="de">
        <ToastProvider>
          <TurnProvider>
            <MemoryRouter initialEntries={["/c/c1"]}>
              <Routes>
                <Route path="/c/:id" element={<ChatPage />} />
              </Routes>
            </MemoryRouter>
          </TurnProvider>
        </ToastProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("the preview beside a conversation", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("shows the page in a frame without an origin and sends it when the frame is there", async () => {
    open(answerWith(PAGE));

    const shown = (await screen.findByTitle("Vorschau")) as HTMLIFrameElement;
    expect(shown).toHaveAttribute("sandbox", "allow-scripts");
    expect(shown).toHaveAttribute("src", "/api/v1/preview/frame");
    const sent = vi.spyOn(shown.contentWindow!, "postMessage");
    const ready = { type: "papaia-preview-ready" };

    window.dispatchEvent(new MessageEvent("message", { data: ready, source: window }));
    expect(sent).not.toHaveBeenCalled();
    window.dispatchEvent(new MessageEvent("message", { data: ready, source: shown.contentWindow }));

    expect(sent).toHaveBeenCalledWith({ html: PAGE }, "*");
  });

  it("copies and saves the source", async () => {
    open(answerWith(PAGE));
    const user = userEvent.setup();
    const saved: { name: string; blob: Blob }[] = [];
    let blob = new Blob();
    URL.createObjectURL = vi.fn((given: Blob) => {
      blob = given;
      return "blob:page";
    });
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      saved.push({ name: this.download, blob });
    });

    await user.click(await screen.findByRole("button", { name: "Quelltext kopieren" }));
    expect(await navigator.clipboard.readText()).toBe(PAGE);
    await user.click(screen.getByRole("button", { name: "Herunterladen" }));

    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]!.name).toBe("seite.html");
    expect(await saved[0]!.blob.text()).toBe(PAGE);
  });

  it("is not there for a conversation without a page", async () => {
    open(answerWith("<em>nur ein Schnipsel</em>"));

    await screen.findByText("Eine Seite, bitte.");
    expect(screen.queryByTitle("Vorschau")).not.toBeInTheDocument();
  });
});
