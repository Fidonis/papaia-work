import { classForCode } from "@papaia/kit";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { Composer } from "@/features/chat/Composer";
import { I18nProvider, type Locale } from "@/i18n";

class FakeRecorder {
  static isTypeSupported = (type: string) => type.startsWith("audio/webm");
  static last: FakeRecorder | null = null;
  state = "inactive";
  mimeType: string;
  ondataavailable: ((event: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(
    readonly stream: MediaStream,
    options: { mimeType?: string },
  ) {
    this.mimeType = options.mimeType ?? "";
    FakeRecorder.last = this;
  }
  start() {
    this.state = "recording";
  }
  stop() {
    this.state = "inactive";
    this.ondataavailable?.({ data: new Blob(["audio"], { type: this.mimeType }) });
    this.onstop?.();
  }
}

const track = { stop: vi.fn() };
const getUserMedia = vi.fn();
const request = vi.fn();

beforeEach(() => {
  track.stop.mockReset();
  getUserMedia.mockReset().mockResolvedValue({ getTracks: () => [track] });
  request.mockReset().mockResolvedValue(Response.json({ text: "Guten Morgen." }));
  vi.stubGlobal("MediaRecorder", FakeRecorder);
  vi.stubGlobal("fetch", request);
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia } });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  Reflect.deleteProperty(navigator, "mediaDevices");
});

function composer({ locale = "de" as Locale, dictation = true, maxSeconds = 120 } = {}) {
  const onSend = vi.fn();
  const view = render(
    <I18nProvider locale={locale}>
      <Composer
        partnerName="papaia"
        busy={false}
        onSend={onSend}
        onStop={() => undefined}
        dictation={dictation ? { maxSeconds, conversationId: "c1" } : undefined}
      />
    </I18nProvider>,
  );
  return { onSend, view, box: screen.getByRole<HTMLTextAreaElement>("textbox") };
}

const button = (name: string) => screen.getByRole("button", { name });

describe("dictation", () => {
  it("offers no button without the speech route", () => {
    composer({ dictation: false });
    expect(screen.queryByRole("button", { name: "Diktieren" })).not.toBeInTheDocument();
    expect(getUserMedia).not.toHaveBeenCalled();
  });

  it("asks for the microphone on the button only, and puts the text into the field unsent", async () => {
    const { onSend, box } = composer();
    await userEvent.type(box, "Hallo.");
    expect(getUserMedia).not.toHaveBeenCalled();

    // By keyboard: the button keeps the focus while it changes its name.
    button("Diktieren").focus();
    await userEvent.keyboard("{Enter}");
    expect(getUserMedia).toHaveBeenCalledWith({ audio: true });
    expect(button("Aufnahme beenden")).toHaveFocus();
    expect(screen.getByRole("status")).toHaveTextContent("Aufnahme läuft, höchstens 120 Sekunden.");
    await userEvent.keyboard("{Enter}");

    await waitFor(() => expect(box).toHaveValue("Hallo. Guten Morgen."));
    expect(box).toHaveFocus();
    expect(screen.getByRole("status")).toHaveTextContent("Text eingefügt.");
    expect(onSend).not.toHaveBeenCalled();
    expect(track.stop).toHaveBeenCalled();
    const [url, init] = request.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/dictation?conversation_id=c1");
    expect(init.method).toBe("POST");
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe("audio/webm;codecs=opus");
    expect(init.body).toBeInstanceOf(Blob);
  });

  it("inserts the text where the caret is", async () => {
    const { box } = composer({ locale: "en" });
    await userEvent.type(box, "Before after");
    box.setSelectionRange(6, 6);
    await userEvent.click(button("Dictate"));
    await userEvent.click(button("Stop recording"));
    await waitFor(() => expect(box).toHaveValue("Before Guten Morgen. after"));
  });

  it("drops a recording the person discards", async () => {
    const { box } = composer();
    await userEvent.click(button("Diktieren"));
    await userEvent.click(button("Verwerfen"));
    expect(button("Diktieren")).toHaveFocus();
    expect(track.stop).toHaveBeenCalled();
    expect(request).not.toHaveBeenCalled();
    expect(box).toHaveValue("");
  });

  it("stops the microphone when the composer goes", async () => {
    const { view } = composer();
    await userEvent.click(button("Diktieren"));
    view.unmount();
    expect(track.stop).toHaveBeenCalled();
    expect(FakeRecorder.last?.state).toBe("inactive");
    expect(request).not.toHaveBeenCalled();
  });

  it("ends the recording at the longest time", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { box } = composer({ maxSeconds: 5 });
    await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(button("Diktieren"));
    await act(() => vi.advanceTimersByTimeAsync(5000));
    await waitFor(() => expect(box).toHaveValue("Guten Morgen."));
  });

  it.each([
    ["NotAllowedError", "Der Zugriff auf das Mikrofon wurde abgelehnt."],
    ["NotFoundError", "Es wurde kein Mikrofon gefunden."],
    ["NotReadableError", "Das Mikrofon konnte nicht verwendet werden."],
  ])("says why there is no recording (%s), and typing goes on", async (name, text) => {
    getUserMedia.mockRejectedValue(new DOMException("-", name));
    const { onSend, box } = composer();
    await userEvent.click(button("Diktieren"));
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    await userEvent.type(box, "Getippt{Enter}");
    expect(onSend).toHaveBeenCalledWith("Getippt");
  });

  it("says so where the browser gives no microphone", async () => {
    Reflect.deleteProperty(navigator, "mediaDevices");
    composer();
    await userEvent.click(button("Diktieren"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Dieser Browser kann nicht aufnehmen.");
  });

  it.each([
    [502, "WORK-CHAT-003", "Diktieren ist gerade nicht möglich."],
    [403, "PK-CLASS-001", "Diktieren ist für die Daten dieses Gesprächs nicht freigegeben."],
  ])("says that the service failed (%i), and typing goes on", async (status, code, text) => {
    request.mockResolvedValue(
      Response.json(
        {
          type: `https://schemas.papaia.dev/errors/${classForCode(code)}`,
          title: "-",
          status,
          code,
          class: classForCode(code),
          message: "-",
          hint: "-",
          correlation_id: "work-test-0001",
          retryable: false,
        },
        { status },
      ),
    );
    const { onSend, box } = composer();
    await userEvent.click(button("Diktieren"));
    await userEvent.click(button("Aufnahme beenden"));
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(button("Diktieren")).toBeInTheDocument();
    await userEvent.type(box, "Getippt{Enter}");
    expect(onSend).toHaveBeenCalledWith("Getippt");
  });
});
