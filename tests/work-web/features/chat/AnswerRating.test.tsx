// Thumbs on answers: only where work-bff offers them, set, changed and taken back by keyboard,
// with a short thank you that promises nothing.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { keys, useConversation } from "@/api/queries";
import type { Conversation, Message } from "@/api/types";
import { MessageView } from "@/features/chat/MessageView";
import { THANKS_MS } from "@/features/rating/Thumbs";
import { I18nProvider, type Locale } from "@/i18n";

function answer(id: string, more: Partial<Message> = {}): Message {
  return {
    id,
    role: "assistant",
    content: `Antwort ${id}`,
    reasoning: null,
    status: "complete",
    error: null,
    model: null,
    created_at: "2027-01-04T08:00:00Z",
    rateable: true,
    rating: null,
    ...more,
  };
}

function Answers() {
  const conversation = useConversation("c1");
  return conversation.data?.messages.map((message) => (
    <MessageView
      key={message.id}
      message={message}
      partnerName="papaia"
      isLast={false}
      busy={false}
      conversationId="c1"
    />
  ));
}

function show(messages: Message[], locale: Locale = "de") {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.conversation("c1"), { id: "c1", messages } as unknown as Conversation);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale={locale}>
        <Answers />
      </I18nProvider>
    </QueryClientProvider>,
  );
  return client;
}

const fetched = vi.fn();

function answering(status = 200) {
  fetched.mockReset().mockImplementation((_url: string, init?: RequestInit) =>
    Promise.resolve(
      new Response(status === 200 ? String(init?.body ?? "{}") : "{}", {
        status,
        headers: { "content-type": "application/json" },
      }),
    ),
  );
  vi.stubGlobal("fetch", fetched);
}

const sent = () =>
  fetched.mock.calls.map(([url, init]) => [
    String(url),
    (init as RequestInit).method,
    JSON.parse(String((init as RequestInit).body)),
  ]);

beforeEach(() => answering());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("TEL-11: the thumbs of an answer", () => {
  it("are there only where the answer can be rated", () => {
    show([answer("m1", { rateable: false }), answer("m2", { rateable: undefined })]);
    expect(screen.queryByRole("group")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /hilfreich/i })).not.toBeInTheDocument();
  });

  it("are set, changed and taken back by keyboard, each at its own answer", async () => {
    show([answer("m1"), answer("m2")]);
    const [first, second] = screen.getAllByRole("group", { name: "Antwort bewerten" }) as [HTMLElement, HTMLElement];
    const up = within(second).getByRole("button", { name: "Hilfreich" });
    const down = within(second).getByRole("button", { name: "Nicht hilfreich" });
    expect(up).toHaveAttribute("aria-pressed", "false");

    act(() => up.focus());
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(up).toHaveAttribute("aria-pressed", "true"));
    expect(up).toHaveFocus();
    expect(screen.getByText("Danke für Ihre Rückmeldung.")).toHaveAttribute("role", "status");
    expect(document.body).not.toHaveTextContent(/gespeichert/i);

    await userEvent.tab();
    expect(down).toHaveFocus();
    await userEvent.keyboard(" ");
    await waitFor(() => expect(down).toHaveAttribute("aria-pressed", "true"));
    expect(up).toHaveAttribute("aria-pressed", "false");

    await userEvent.keyboard(" ");
    await waitFor(() => expect(down).toHaveAttribute("aria-pressed", "false"));
    expect(screen.queryByText("Danke für Ihre Rückmeldung.")).not.toBeInTheDocument();

    const path = "/api/v1/conversations/c1/messages/m2/rating";
    expect(sent()).toEqual([
      [path, "PUT", { rating: "up" }],
      [path, "PUT", { rating: "down" }],
      [path, "PUT", { rating: "withdrawn" }],
    ]);
    for (const button of within(first).getAllByRole("button")) {
      expect(button).toHaveAttribute("aria-pressed", "false");
    }
  });

  it("show an earlier rating and thank only for a moment, in English too", async () => {
    vi.useFakeTimers();
    show([answer("m1", { rating: "down" })], "en");
    const group = screen.getByRole("group", { name: "Rate the answer" });
    expect(within(group).getByRole("button", { name: "Not helpful" })).toHaveAttribute("aria-pressed", "true");
    await act(async () => {
      fireEvent.click(within(group).getByRole("button", { name: "Helpful" }));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByText("Thank you for your feedback.")).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(THANKS_MS));
    expect(screen.queryByText("Thank you for your feedback.")).not.toBeInTheDocument();
  });

  it("stay as they were and say so when the rating is refused", async () => {
    answering(500);
    show([answer("m1")]);
    const up = screen.getByRole("button", { name: "Hilfreich" });
    await userEvent.click(up);
    expect(await screen.findByRole("alert")).toHaveTextContent("Die Bewertung wurde nicht angenommen.");
    expect(up).toHaveAttribute("aria-pressed", "false");
  });

  it("go away when the answer can no longer be rated", async () => {
    fetched.mockReset().mockImplementation((_url: string, init?: RequestInit) =>
      Promise.resolve(
        init?.method === "PUT"
          ? new Response("{}", { status: 404 })
          : new Response(JSON.stringify({ id: "c1", messages: [answer("m1", { rateable: false })] }), {
              headers: { "content-type": "application/json" },
            }),
      ),
    );
    show([answer("m1")]);
    await userEvent.click(screen.getByRole("button", { name: "Hilfreich" }));
    await waitFor(() => expect(screen.queryByRole("group")).not.toBeInTheDocument());
  });
});
