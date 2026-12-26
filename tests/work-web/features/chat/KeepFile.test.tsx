import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FileInfo } from "@/api/types";
import { MessageFiles } from "@/features/chat/FileList";
import { I18nProvider } from "@/i18n";

const FILE = { id: "f1", name: "vertrag.pdf", media_type: "application/pdf", size: 9, chars: 40 } as FileInfo;
const KEEP = "/api/v1/conversations/c1/files/f1/keep";

function show(file: Partial<FileInfo> = {}, keep = true) {
  render(
    <I18nProvider locale="de">
      <MessageFiles files={[{ ...FILE, ...file }]} conversationId="c1" keep={keep} />
    </I18nProvider>,
  );
}

function stream(event: string, data: unknown): Response {
  return new Response(`: storing\n\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`, {
    headers: { "Content-Type": "text/event-stream" },
  });
}

const button = () => screen.queryByRole("button", { name: "In Meine Dokumente ablegen: vertrag.pdf" });

describe("keeping a file", () => {
  const fetched = vi.fn<typeof fetch>();
  beforeEach(() => {
    fetched.mockReset();
    vi.stubGlobal("fetch", fetched);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("keeps a file, says that it stays, and takes it out again", async () => {
    fetched.mockResolvedValueOnce(stream("file.kept", { id: "f1" }));
    show();
    await userEvent.click(button()!);
    expect(await screen.findByText(/Nur Sie können das Dokument finden/)).toBeInTheDocument();
    expect(fetched.mock.calls[0]![0]).toBe(KEEP);

    fetched.mockResolvedValueOnce(new Response(null, { status: 204 }));
    await userEvent.click(screen.getByRole("button", { name: "Wieder entfernen: vertrag.pdf" }));
    expect(await screen.findByRole("button", { name: /ablegen/ })).toBeInTheDocument();
    expect(fetched.mock.calls[1]![1]!.method).toBe("DELETE");
    expect(screen.queryByText(/Nur Sie können/)).not.toBeInTheDocument();
  });

  it("says why a file is not kept", async () => {
    fetched.mockResolvedValueOnce(
      stream("file.refused", {
        type: "https://schemas.papaia.dev/errors/class_exceeded",
        title: "x",
        status: 403,
        code: "PK-CLASS-001",
        class: "class_exceeded",
        message: "x",
        hint: "x",
        correlation_id: "0b5c4a1e-0000-4000-8000-000000000001",
        retryable: false,
        contract_code: "keep_class",
      }),
    );
    show();
    await userEvent.click(button()!);
    expect(await screen.findByRole("alert")).toHaveTextContent("nicht ausreichend geschützt");
    expect(button()).toBeInTheDocument();
  });

  it("offers the removal of a document that could not be taken back", async () => {
    fetched.mockResolvedValueOnce(
      stream("file.refused", {
        type: "https://schemas.papaia.dev/errors/upstream_unavailable",
        title: "x",
        status: 502,
        code: "PK-UPSTREAM-001",
        class: "upstream_unavailable",
        message: "x",
        hint: "x",
        correlation_id: "0b5c4a1e-0000-4000-8000-000000000001",
        retryable: true,
        contract_code: "keep_left",
      }),
    );
    show();
    await userEvent.click(button()!);
    expect(await screen.findByRole("alert")).toHaveTextContent("ließ sich nicht zurücknehmen");
    expect(screen.queryByText(/Nur Sie können/)).not.toBeInTheDocument();

    fetched.mockResolvedValueOnce(new Response(null, { status: 204 }));
    await userEvent.click(screen.getByRole("button", { name: "Wieder entfernen: vertrag.pdf" }));
    expect(await screen.findByRole("button", { name: /ablegen/ })).toBeInTheDocument();
    expect(fetched.mock.calls[1]![1]!.method).toBe("DELETE");
  });

  it("names a file that was read only in part", async () => {
    fetched.mockResolvedValueOnce(stream("file.kept", { id: "f1" }));
    show({ truncated: true });
    await userEvent.click(button()!);
    expect(await screen.findByText(/ihr Ende fehlt/)).toBeInTheDocument();
  });

  it("offers it only where it is possible", () => {
    show({}, false);
    show({ chars: 0 });
    show({ id: undefined });
    expect(button()).not.toBeInTheDocument();
  });
});
