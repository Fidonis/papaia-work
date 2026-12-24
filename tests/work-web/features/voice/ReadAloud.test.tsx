import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { MessageView, type ViewMessage } from "@/features/chat/MessageView";
import { I18nProvider } from "@/i18n";

const request = vi.fn();
const played: HTMLMediaElement[] = [];
const play = vi.fn(function (this: HTMLMediaElement) {
  played.push(this);
  return Promise.resolve();
});
const pause = vi.fn();
let made = 0;

beforeEach(() => {
  played.length = 0;
  made = 0;
  play.mockClear();
  pause.mockClear();
  request.mockReset().mockImplementation(() => Promise.resolve(audio(2)));
  vi.stubGlobal("fetch", request);
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(play);
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(pause);
  URL.createObjectURL = vi.fn(() => `blob:${++made}`);
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function audio(parts: number): Response {
  return new Response("mp3", { status: 200, headers: { "X-Speech-Parts": String(parts) } });
}

function answer(id: string): ViewMessage {
  return { id, role: "assistant", content: "Antwort", reasoning: null, status: "complete", error: null, model: null };
}

function view(readAloud = true, ids = ["m1"]) {
  return render(
    <I18nProvider locale="de">
      {ids.map((id) => (
        <MessageView
          key={id}
          message={answer(id)}
          partnerName="papaia"
          isLast={false}
          busy={false}
          conversationId="c1"
          readAloud={readAloud}
        />
      ))}
    </I18nProvider>,
  );
}

const button = (name: string) => screen.getByRole("button", { name });
const asked = () => request.mock.calls.map(([url, init]) => [url, JSON.parse(String((init as RequestInit).body))]);
const ended = () => act(async () => void (played.at(-1) as HTMLAudioElement).onended?.(new Event("ended")));

describe("reading an answer aloud", () => {
  it("offers no button without the speech route", () => {
    view(false);
    expect(screen.queryByRole("button", { name: "Vorlesen" })).not.toBeInTheDocument();
  });

  it("reads part by part, pauses, resumes and stops, all by keyboard", async () => {
    view();
    button("Vorlesen").focus();
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(button("Pause")).toHaveFocus());
    expect(screen.getByRole("status")).toHaveTextContent("Die Antwort wird vorgelesen.");
    const url = "/api/v1/conversations/c1/messages/m1/speech";
    // The next part is asked for while the first one plays.
    expect(asked()).toEqual([
      [url, { part: 0, locale: "de" }],
      [url, { part: 1, locale: "de" }],
    ]);

    await userEvent.keyboard("{Enter}");
    expect(pause).toHaveBeenCalled();
    expect(button("Weiter")).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    expect(button("Pause")).toHaveFocus();

    await ended();
    expect(request).toHaveBeenCalledTimes(2);
    await ended();
    await waitFor(() => expect(button("Vorlesen")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Stopp" })).not.toBeInTheDocument();
    // Nothing of the audio is kept.
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(made);

    await userEvent.click(button("Vorlesen"));
    pause.mockClear();
    await userEvent.click(await screen.findByRole("button", { name: "Stopp" }));
    expect(pause).toHaveBeenCalled();
    expect(button("Vorlesen")).toHaveFocus();
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(made);
  });

  it("reads one answer at a time and stops with the conversation", async () => {
    const shown = view(true, ["m1", "m2"]);
    const [first, second] = screen.getAllByRole("button", { name: "Vorlesen" });
    await userEvent.click(first!);
    await screen.findByRole("button", { name: "Pause" });
    await userEvent.click(second!);
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Pause" })).toHaveLength(1));
    expect(screen.getAllByRole("button", { name: "Vorlesen" })).toHaveLength(1);

    const signal = (request.mock.calls.at(-1)![1] as RequestInit).signal!;
    pause.mockClear();
    shown.unmount();
    expect(pause).toHaveBeenCalled();
    expect(signal.aborted).toBe(true);
  });

  it("offers to resume where the browser does not start the sound by itself", async () => {
    play
      .mockImplementationOnce(() => Promise.resolve())
      .mockImplementationOnce(() => Promise.reject(new DOMException("-", "NotAllowedError")));
    view();
    await userEvent.click(button("Vorlesen"));
    await userEvent.click(await screen.findByRole("button", { name: "Weiter" }));
    expect(button("Pause")).toBeInTheDocument();
  });

  it("says so where the audio cannot be played", async () => {
    play
      .mockImplementationOnce(() => Promise.resolve())
      .mockImplementationOnce(() => Promise.reject(new DOMException("-", "NotSupportedError")));
    view();
    await userEvent.click(button("Vorlesen"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Vorlesen ist gerade nicht möglich.");
    expect(button("Vorlesen")).toBeInTheDocument();
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(made);
  });

  it("says so where the audio breaks off while it plays", async () => {
    view();
    await userEvent.click(button("Vorlesen"));
    await screen.findByRole("button", { name: "Pause" });
    await act(async () => void (played.at(-1) as HTMLAudioElement).onerror?.(new Event("error")));
    expect(screen.getByRole("alert")).toHaveTextContent("Vorlesen ist gerade nicht möglich.");
    expect(button("Vorlesen")).toBeInTheDocument();
  });

  it("says once that it reads, not again for every part", async () => {
    let answered: (response: Response) => void = () => undefined;
    request
      .mockImplementationOnce(() => Promise.resolve(audio(2)))
      .mockImplementationOnce(() => new Promise<Response>((resolve) => (answered = resolve)));
    view();
    await userEvent.click(button("Vorlesen"));
    await screen.findByRole("button", { name: "Pause" });
    await ended();
    // The next part is not there yet.
    expect(button("Wird vorbereitet …")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Die Antwort wird vorgelesen.");
    await act(async () => answered(audio(2)));
    expect(button("Pause")).toBeInTheDocument();
  });

  it("says that there is nothing to read", async () => {
    request.mockResolvedValue(new Response(null, { status: 204, headers: { "X-Speech-Parts": "0" } }));
    view();
    await userEvent.click(button("Vorlesen"));
    expect(await screen.findByRole("alert")).toHaveTextContent("In dieser Antwort gibt es nichts vorzulesen.");
    expect(button("Vorlesen")).toBeInTheDocument();
  });

  it("says that the service failed and keeps the answer", async () => {
    request.mockResolvedValue(new Response("-", { status: 502 }));
    view();
    await userEvent.click(button("Vorlesen"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Vorlesen ist gerade nicht möglich.");
    expect(screen.getByText("Antwort")).toBeInTheDocument();
    expect(button("Vorlesen")).toBeInTheDocument();
  });
});
