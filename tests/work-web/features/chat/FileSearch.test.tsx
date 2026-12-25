import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, renderHook, screen } from "@testing-library/react";
import type { ReactNode } from "react";

import { keys } from "@/api/queries";
import type { FileNote, Message } from "@/api/types";
import { FileNotes, MessageFiles } from "@/features/chat/FileList";
import { REFRESH_MS, useIndexingRefresh } from "@/features/chat/useIndexingRefresh";
import { FILES_ID, serverTitle, toolTitle } from "@/features/tools/builtin";
import { I18nProvider } from "@/i18n";
import { de } from "@/i18n/de";

const PREPARING = { id: "f1", name: "gutachten.pdf", search: { state: "pending" as const, done: 16, total: 400 } };

function show(node: ReactNode) {
  render(<I18nProvider locale="de">{node}</I18nProvider>);
}

describe("the search in attached files", () => {
  it("says while the file search is on what is still being prepared", () => {
    show(<MessageFiles files={[PREPARING]} conversationId="c1" searching />);
    expect(screen.getByRole("status")).toHaveTextContent(
      "nach Wörtern durchsuchbar, Suche nach Bedeutung wird vorbereitet (16 von 400 Stellen)",
    );
  });

  it("says nothing of it where the search is off or the file is ready", () => {
    show(<MessageFiles files={[PREPARING]} conversationId="c1" />);
    show(
      <MessageFiles
        files={[{ ...PREPARING, search: { state: "ready", done: 400, total: 400 } }]}
        conversationId="c1"
        searching
      />,
    );
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("says how a long file is searched and why a model cannot", () => {
    const note: FileNote = { id: "f1", name: "a.pdf", state: "search", sent: 1000, total: 500000 };
    show(
      <FileNotes
        notes={[
          { ...note, meaning: "words" },
          { ...note, id: "f2", name: "b.pdf", state: "part", reason: "no_tools" },
        ]}
      />,
    );
    const [long, cut] = screen.getAllByRole("listitem");
    expect(long).toHaveTextContent(
      "a.pdf: Zu lang, um ganz mitzugehen (500.000 Zeichen). Das Modell sucht darin nach Wörtern.",
    );
    expect(cut).toHaveTextContent("Dieses Modell kann die Datei nicht durchsuchen.");
  });

  it("names the search and its tool in the language of the page", () => {
    const t = (key: keyof typeof de) => de[key];
    expect(serverTitle({ id: FILES_ID, title: "Dateisuche" }, t)).toBe("Dateisuche");
    expect(toolTitle(FILES_ID, { name: "search_files", title: "" }, t)).toBe("Dateien durchsuchen");
  });

  it("reads the conversation again while vectors are being made", () => {
    vi.useFakeTimers();
    const client = new QueryClient();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const messages = [{ files: [PREPARING] } as unknown as Message];
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { rerender } = renderHook(({ on }) => useIndexingRefresh("c1", on, messages), {
      wrapper,
      initialProps: { on: true },
    });
    vi.advanceTimersByTime(REFRESH_MS);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: keys.conversation("c1"), exact: true });
    rerender({ on: false });
    invalidate.mockClear();
    vi.advanceTimersByTime(REFRESH_MS * 2);
    expect(invalidate).not.toHaveBeenCalled();
    vi.useRealTimers();
  });
});
