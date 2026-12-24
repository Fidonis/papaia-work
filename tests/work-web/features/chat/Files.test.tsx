import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";

import { DEFAULT_SETTINGS, keys } from "@/api/queries";
import type { Conversation, FilesInfo, Me, Message, ModelList } from "@/api/types";
import { Composer } from "@/features/chat/Composer";
import { ConversationView } from "@/features/chat/ConversationView";
import { TurnProvider } from "@/features/chat/turns";
import { I18nProvider, type Locale } from "@/i18n";

const LIMITS: FilesInfo = { max_bytes: 100, per_message: 2, extraction: true };

function file(name: string, content = "Inhalt", type = "text/plain"): File {
  return new File([content], name, { type });
}

interface ComposerSetup {
  limits?: FilesInfo;
  seesPictures?: boolean;
  locale?: Locale;
}

function composer({ limits = LIMITS, seesPictures, locale = "de" }: ComposerSetup = {}) {
  const onSend = vi.fn();
  render(
    <I18nProvider locale={locale}>
      <Composer
        partnerName="papaia"
        busy={false}
        onSend={onSend}
        onStop={() => undefined}
        files={limits}
        seesPictures={seesPictures}
      />
    </I18nProvider>,
  );
  return {
    onSend,
    box: screen.getByRole("textbox"),
    picker: screen.getByTestId("composer-files") as HTMLInputElement,
  };
}

const chips = () => screen.queryByRole("list", { name: "Angehängte Dateien" });
const names = (sent: unknown) => (sent as { file: File }[]).map((a) => a.file.name);

describe("attaching files", () => {
  it("attaches by button, removes by keyboard and sends the files with the text", async () => {
    const { onSend, box, picker } = composer();
    expect(screen.getByRole("button", { name: "Datei anhängen" })).toBeInTheDocument();
    await userEvent.upload(picker, [file("a.txt"), file("b.txt")]);
    expect(within(chips()!).getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByText("Schreiben Sie dazu, was Sie zu den Dateien wissen möchten.")).toBeInTheDocument();

    screen.getByRole("button", { name: "a.txt entfernen" }).focus();
    await userEvent.keyboard("{Enter}");
    expect(box).toHaveFocus();
    await userEvent.type(box, "Was steht darin?{Enter}");

    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend.mock.calls[0]![0]).toBe("Was steht darin?");
    expect(names(onSend.mock.calls[0]![1])).toEqual(["b.txt"]);
    expect(chips()).not.toBeInTheDocument();
  });

  it("does not send a file that is too large or empty", async () => {
    const { onSend, box, picker } = composer();
    await userEvent.upload(picker, [file("gross.txt", "x".repeat(101)), file("leer.txt", "")]);
    // The limit in force is named.
    expect(screen.getByText("Die Datei ist zu groß. Höchstens 1 KB je Datei.")).toBeInTheDocument();
    expect(screen.getByText("Die Datei ist leer.")).toBeInTheDocument();
    await userEvent.type(box, "Frage{Enter}");
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Senden" })).toBeDisabled();
  });

  it("takes no more files than a message carries", async () => {
    const { picker } = composer();
    await userEvent.upload(picker, [file("a.txt"), file("b.txt"), file("c.txt")]);
    expect(within(chips()!).getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByRole("alert")).toHaveTextContent("Höchstens 2 Dateien je Nachricht.");
  });

  it("takes dropped files", () => {
    const { box } = composer();
    fireEvent.drop(box.closest("form")!, { dataTransfer: { types: ["Files"], files: [file("gezogen.txt")] } });
    expect(within(chips()!).getByText("gezogen.txt")).toBeInTheDocument();
  });

  it("takes a pasted picture, but copied text stays text", () => {
    const { box } = composer();
    const picture = file("bild.png", "png", "image/png");
    fireEvent.paste(box, { clipboardData: { types: ["text/plain", "Files"], files: [picture] } });
    expect(chips()).not.toBeInTheDocument();
    fireEvent.paste(box, { clipboardData: { types: ["Files"], files: [picture] } });
    expect(within(chips()!).getByText("bild.png")).toBeInTheDocument();
  });

  it("says what is missing without the text extraction", async () => {
    const { picker } = composer({ limits: { ...LIMITS, extraction: false }, locale: "en" });
    await userEvent.upload(picker, file("a.txt"));
    expect(screen.getByText(/Text files only: the platform's text extraction/)).toBeInTheDocument();
  });

  it("says before sending that the model does not see pictures", async () => {
    const { picker } = composer({ seesPictures: false });
    await userEvent.upload(picker, file("bild.png", "png", "image/png"));
    expect(screen.getByText(/Das gewählte Modell sieht keine Bilder/)).toBeInTheDocument();
  });

  it("shows a name without characters that turn it round", async () => {
    const { picker } = composer();
    await userEvent.upload(picker, file("rech\u202egnp.txt"));
    expect(within(chips()!).getByText("rechgnp.txt")).toBeInTheDocument();
  });
});

const STORED = { id: "f1", name: "vertrag.pdf", media_type: "application/pdf", size: 6, chars: 10 };

function message(id: string, role: "user" | "assistant", more: Partial<Message> = {}): Message {
  return {
    id,
    role,
    content: role === "user" ? "Frage" : "Antwort",
    reasoning: null,
    status: "complete",
    error: null,
    model: null,
    created_at: "2026-02-01T08:00:00Z",
    ...more,
  };
}

function stream(events: [string, unknown][]): Response {
  const body = events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join("");
  return new Response(`: reading\n\n${body}`, { status: 200, headers: { "content-type": "text/event-stream" } });
}

let posts: { url: string; body: unknown; name?: string }[];

function view(messages: Message[], upload: (signal: AbortSignal) => Response) {
  posts = [];
  const conversation: Conversation = {
    id: "c1",
    title: "",
    model: null,
    created_at: "2026-02-01T08:00:00Z",
    updated_at: "2026-02-01T08:00:00Z",
    messages,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      if ((init.method ?? "GET") === "GET") return Response.json(conversation);
      if (url.endsWith("/files")) {
        posts.push({ url, body: init.body, name: (init.headers as Record<string, string>)["X-File-Name"] });
        return upload(init.signal!);
      }
      posts.push({ url, body: JSON.parse(String(init.body)) });
      return stream([
        ["turn.started", { assistant_message_id: "a", user_message: null, model: "m" }],
        ["turn.finished", { message: null }],
      ]);
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.me, {
    csrf_token: "t",
    partner_name: "papaia",
    settings: DEFAULT_SETTINGS,
    files: { max_bytes: 1000, per_message: 5, extraction: true },
  } as Me);
  client.setQueryData<ModelList>(keys.models, { models: ["m"], default: "m", file_class: "professional_secret" });
  client.setQueryData<Conversation>(keys.conversation("c1"), conversation);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale="de">
        <TurnProvider>
          <MemoryRouter>
            <ConversationView conversationId="c1" />
          </MemoryRouter>
        </TurnProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

const box = () => screen.getByRole("textbox", { name: "Nachricht an papaia …" });

async function attachAndSend(name: string) {
  await userEvent.upload(screen.getByTestId("composer-files"), file(name));
  await userEvent.type(box(), "Welche Frist?{Enter}");
}

describe("files in a conversation", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("uploads the files and then sends the message that carries them", async () => {
    view([], () => stream([["file.stored", STORED]]));
    await attachAndSend("Kündigung Meier.pdf");
    await waitFor(() => expect(posts).toHaveLength(2));
    // The name stays out of the address, which access logs keep.
    expect(posts[0]!.url).toBe("/api/v1/conversations/c1/files");
    expect(posts[0]!.name).toBe("K%C3%BCndigung%20Meier.pdf");
    expect(posts[1]).toMatchObject({
      url: "/api/v1/conversations/c1/messages",
      body: { content: "Welche Frist?", files: ["f1"] },
    });
  });

  it("sends nothing when a file is refused, says why and gives the draft back", async () => {
    view([], () =>
      stream([
        [
          "file.refused",
          {
            type: "https://schemas.papaia.dev/errors/invalid_input",
            title: "-",
            status: 422,
            code: "PK-INPUT-001",
            class: "invalid_input",
            message: "-",
            hint: "-",
            correlation_id: "work-test-0001",
            retryable: false,
            contract_code: "encrypted",
          },
        ],
      ]),
    );
    await attachAndSend("geheim.pdf");
    expect(await screen.findByText(/wurde nicht gesendet/)).toBeInTheDocument();
    expect(box()).toHaveValue("Welche Frist?");
    const chip = within(screen.getByRole("list", { name: "Angehängte Dateien" })).getByRole("listitem");
    expect(chip).toHaveTextContent("geheim.pdf");
    expect(chip).toHaveTextContent("Die Datei ist mit einem Kennwort geschützt.");
    expect(chip).toHaveTextContent("work-test-0001");
    expect(posts).toHaveLength(1);
  });

  it("deletes an uploaded file that was not sent when the person removes it", async () => {
    let uploads = 0;
    view([], () =>
      stream(++uploads === 1 ? [["file.stored", STORED]] : [["file.refused", { code: "PK-INPUT-001" }]]),
    );
    await userEvent.upload(screen.getByTestId("composer-files"), [file("a.txt"), file("b.txt")]);
    await userEvent.type(box(), "Welche Frist?{Enter}");
    await screen.findByText(/wurde nicht gesendet/);
    const calls = vi.mocked(fetch).mock.calls;
    const deleted = () => calls.filter(([, init]) => init?.method === "DELETE").map(([url]) => url);

    // The refused one was never stored.
    await userEvent.click(screen.getByRole("button", { name: "b.txt entfernen" }));
    expect(deleted()).toEqual([]);
    screen.getByRole("button", { name: "a.txt entfernen" }).focus();
    await userEvent.keyboard("{Enter}");
    expect(deleted()).toEqual(["/api/v1/conversations/c1/files/f1"]);
    expect(box()).toHaveFocus();
  });

  it("keeps a file that could not be deleted and says why", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("offline");
      }),
    );
    render(
      <I18nProvider locale="de">
        <Composer
          partnerName="papaia"
          busy={false}
          onSend={() => undefined}
          onStop={() => undefined}
          files={LIMITS}
          restore={{
            nonce: 1,
            text: "Frage",
            files: [{ key: "k", file: file("a.txt"), uploaded: STORED, conversationId: "c1" }],
          }}
        />
      </I18nProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "a.txt entfernen" }));
    const chip = await screen.findByRole("listitem");
    expect(chip).toHaveTextContent("a.txt");
    expect(chip).toHaveClass("refused");
  });

  it("sends nothing when the upload is stopped, and gives the draft back", async () => {
    view([], (signal) => {
      // work-bff is still reading the file when the person stops it.
      const reading = new ReadableStream({
        start: (controller) =>
          signal.addEventListener("abort", () => controller.error(new DOMException("stopped", "AbortError"))),
      });
      return new Response(reading, { status: 200, headers: { "content-type": "text/event-stream" } });
    });
    await attachAndSend("scan.pdf");
    expect(await screen.findByText("scan.pdf wird gelesen … (1 von 1)")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Anhalten" }));
    await waitFor(() => expect(box()).toHaveValue("Welche Frist?"));
    expect(within(screen.getByRole("list", { name: "Angehängte Dateien" })).getByText("scan.pdf")).toBeInTheDocument();
    expect(screen.queryByText("scan.pdf wird gelesen … (1 von 1)")).not.toBeInTheDocument();
    expect(posts).toHaveLength(1);
  });

  it("links the files of a message and says what the answer got only in part", () => {
    view(
      [
        message("u", "user", { files: [STORED] }),
        message("a", "assistant", {
          file_notes: [{ id: "f1", name: "vertrag.pdf", state: "part", sent: 1000, total: 5000 }],
        }),
      ],
      () => stream([]),
    );
    const link = screen.getByRole("link", { name: "vertrag.pdf" });
    expect(link).toHaveAttribute("href", "/api/v1/conversations/c1/files/f1");
    expect(link).toHaveAttribute("download", "vertrag.pdf");
    expect(screen.getByRole("list", { name: "Hinweise zu den Dateien" })).toHaveTextContent(
      "vertrag.pdf: Nur zum Teil gelesen: 1.000 von 5.000 Zeichen gingen an das Modell.",
    );
  });
});
