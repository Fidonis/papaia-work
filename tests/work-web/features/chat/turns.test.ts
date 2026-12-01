import { QueryClient } from "@tanstack/react-query";

import { TurnStore } from "@/features/chat/turns";

function stream(events: [string, unknown][]): Response {
  const body = events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join("");
  return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
}

const line = {
  id: "t1",
  server_id: "s1",
  server: "Jira",
  tool: "create_issue",
  title: "Vorgang anlegen",
  access: "write",
  external: true,
  data_class: "internal",
  status: "pending",
  error: null,
  arguments: {},
  action_id: "a1",
};

describe("TurnStore with tools", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("keeps tool lines and the sign-in request of a step", async () => {
    const seen: unknown[] = [];
    const store = new TurnStore(new QueryClient());
    store.subscribe(() => seen.push(store.get("c1")));
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        stream([
          ["turn.started", { assistant_message_id: "m1", user_message: null, model: "x" }],
          ["tool.started", { ...line, id: "t0", access: "read", status: "running", action_id: null }],
          ["tool.finished", { id: "t0", status: "failed", error: "sign_in_required" }],
          ["connection.required", { server_id: "s1", server: "Jira" }],
          ["confirm.requested", line],
          ["turn.finished", { message: null }],
        ]),
      ),
    );
    // The step ends with a refetch of the stored conversation; keep the live copy for the check.
    const done = store.start({ conversationId: "c1", content: "Lege an", locale: "de" });
    await done;
    const last = seen.filter(Boolean).at(-1) as ReturnType<TurnStore["get"]>;
    expect(last?.tools.map((t) => [t.id, t.status])).toEqual([
      ["t0", "failed"],
      ["t1", "pending"],
    ]);
    expect(last?.connection).toEqual({ serverId: "s1", server: "Jira" });
  });

  it("marks a confirmed write in the stored answer", async () => {
    const client = new QueryClient();
    client.setQueryData(["conversation", "c1"], {
      id: "c1",
      title: "",
      model: null,
      created_at: "",
      updated_at: "",
      messages: [
        {
          id: "m1",
          role: "assistant",
          content: "",
          reasoning: null,
          status: "complete",
          error: null,
          model: null,
          created_at: "",
          tools: [line],
        },
      ],
    });
    const store = new TurnStore(client);
    let decidedUrl = "";
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        decidedUrl = url;
        return stream([
          ["turn.started", { assistant_message_id: "m2", user_message: null, model: "x" }],
          ["confirm.resolved", { id: "t1", status: "confirmed" }],
          ["turn.finished", { message: null }],
        ]);
      }),
    );
    const spy = vi.spyOn(client, "invalidateQueries").mockResolvedValue();
    await store.decide({ conversationId: "c1", actionId: "a1", decision: "confirm", locale: "de" });
    expect(decidedUrl).toBe("/api/v1/conversations/c1/actions/a1");
    const stored = client.getQueryData<{ messages: { tools: { status: string; action_id: string | null }[] }[] }>([
      "conversation",
      "c1",
    ]);
    expect(stored?.messages[0]?.tools[0]).toMatchObject({ status: "confirmed", action_id: null });
    spy.mockRestore();
  });
});
