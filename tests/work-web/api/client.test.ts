import { isValidCorrelationId } from "@papaia/kit";

import { ApiError, CORRELATION_HEADER, api, codeForStatus, errorFrom, setLanguage } from "@/api/client";

const CID = "work-test-0001";

/** An answer as work-bff sends it: the kit's envelope as application/problem+json. */
function envelope(overrides: Record<string, unknown> = {}): Response {
  const body = {
    type: "https://schemas.papaia.dev/errors/conflict",
    title: "Inzwischen geändert",
    status: 409,
    code: "WORK-CHAT-004",
    class: "conflict",
    message: "In diesem Gespräch entsteht gerade schon eine Antwort. Es wurde nichts gesendet.",
    hint: "Warten Sie, bis die Antwort fertig ist, und senden Sie dann erneut.",
    correlation_id: CID,
    retryable: false,
    ...overrides,
  };
  return new Response(JSON.stringify(body), {
    status: Number(body.status),
    headers: { "content-type": "application/problem+json", [CORRELATION_HEADER]: CID },
  });
}

describe("errorFrom", () => {
  it("reads code, class and correlation id from the envelope", async () => {
    const error = await errorFrom(envelope(), "sent-id");
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(409);
    expect(error.code).toBe("WORK-CHAT-004");
    expect(error.envelope.errorClass).toBe("conflict");
    expect(error.envelope.correlationId).toBe(CID);
  });

  it("answers without an envelope get the kit code of their status", async () => {
    const page = new Response("<html>Bad Gateway</html>", { status: 502, headers: { "content-type": "text/html" } });
    const error = await errorFrom(page, "work-sent-0001");
    expect(error.status).toBe(502);
    expect(error.code).toBe("PK-UPSTREAM-001");
    expect(error.envelope.errorClass).toBe("upstream_unavailable");
    // The proxy's page carries no id: the one the request carried is the reference.
    expect(error.envelope.correlationId).toBe("work-sent-0001");
  });

  it("refuses an envelope that breaks the contract", async () => {
    // The class does not belong to the code: treated like an answer without an envelope.
    const error = await errorFrom(envelope({ class: "invalid_input", status: 422 }), "work-sent-0001");
    expect(error.code).toBe("PK-INPUT-001");
    expect(error.envelope.correlationId).toBe(CID);
    const old = new Response(JSON.stringify({ detail: "turn_running" }), { status: 409 });
    expect((await errorFrom(old, "work-sent-0001")).code).toBe("PK-CONFLICT-001");
  });

  it("maps statuses to kit codes", () => {
    expect([401, 403, 404, 405, 409, 422, 429, 500, 503].map(codeForStatus)).toEqual([
      "PK-AUTH-001",
      "PK-ACCESS-001",
      "PK-ACCESS-001",
      "PK-INPUT-001",
      "PK-CONFLICT-001",
      "PK-INPUT-001",
      "PK-RATE-001",
      "PK-INTERNAL-001",
      "PK-UPSTREAM-001",
    ]);
  });
});

describe("api", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    setLanguage("de");
  });

  it("sends a correlation id and the person's language", async () => {
    const fetchMock = vi.fn(async (_path: string, _init: RequestInit) => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    setLanguage("en");
    await api("/api/v1/me");
    const sent = fetchMock.mock.calls[0]![1].headers as Record<string, string>;
    expect(isValidCorrelationId(sent[CORRELATION_HEADER])).toBe(true);
    expect(sent["Accept-Language"]).toBe("en");
  });

  it("throws the envelope of a failed answer", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => envelope()),
    );
    await expect(api("/api/v1/conversations/c1/messages", { method: "POST", body: {} })).rejects.toMatchObject({
      status: 409,
      code: "WORK-CHAT-004",
    });
  });
});
