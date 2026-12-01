import { parseEvents, readEvents } from "@/api/sse";

describe("parseEvents", () => {
  it("returns complete events and keeps the rest", () => {
    const input =
      'event: text.delta\ndata: {"delta":"Hal"}\n\n' +
      ": keep-alive\n\n" +
      'event: text.delta\ndata: {"delta":"lo"}\n\nevent: turn.fin';
    const { events, rest } = parseEvents(input);
    expect(events).toEqual([
      { event: "text.delta", data: { delta: "Hal" } },
      { event: "text.delta", data: { delta: "lo" } },
    ]);
    expect(rest).toBe("event: turn.fin");
  });

  it("accepts CRLF and skips malformed data", () => {
    const { events } = parseEvents('event: a\r\ndata: {"x":1}\r\n\r\nevent: b\ndata: {oops\n\n');
    expect(events).toEqual([{ event: "a", data: { x: 1 } }]);
  });
});

describe("readEvents", () => {
  it("reassembles events split across chunks", async () => {
    const encoder = new TextEncoder();
    const parts = ['event: text.delta\ndata: {"del', 'ta":"Grü', 'ße"}\n', "\nevent: turn.finished\ndata: {}"];
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const part of parts) controller.enqueue(encoder.encode(part));
        controller.close();
      },
    });
    const seen = [];
    for await (const event of readEvents(body)) seen.push(event);
    expect(seen).toEqual([
      { event: "text.delta", data: { delta: "Grüße" } },
      { event: "turn.finished", data: {} },
    ]);
  });
});
