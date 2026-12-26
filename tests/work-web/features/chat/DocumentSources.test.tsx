import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";

import type { DocumentSource, ToolLine, WebSource } from "@/api/types";
import { MessageView, type ViewMessage } from "@/features/chat/MessageView";
import { answerSources, sourcesBefore } from "@/features/chat/Sources";
import { I18nProvider } from "@/i18n";

function manual(overrides: Partial<DocumentSource> = {}): DocumentSource {
  return {
    kind: "document",
    ref: "#source-1a2b3c4d5e",
    title: "handbuch.pdf",
    url: null,
    collection: "handbooks",
    personal: false,
    pages: [[3, 5]],
    chunks: [4],
    ...overrides,
  };
}

const PAGE: WebSource = { title: "Ministerium", url: "https://www.bund.de/haushalt" };

function line(sources: ToolLine["sources"], id = "t1"): ToolLine {
  return {
    id,
    server_id: "k",
    server: "Wissen",
    tool: "search_collection_by_text",
    title: "Mit Text suchen",
    access: "read",
    external: false,
    data_class: "internal",
    status: "done",
    error: null,
    arguments: { query: "Urlaub", collection: "handbooks" },
    action_id: null,
    sources,
  };
}

function show(content: string, tools: ToolLine[], locale: "de" | "en" = "de") {
  const message: ViewMessage = {
    id: "m1",
    role: "assistant",
    content,
    reasoning: null,
    status: "complete",
    error: null,
    model: null,
    tools,
  };
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <I18nProvider locale={locale}>
        <MessageView conversationId="c1" message={message} partnerName="papaia" isLast busy={false} />
      </I18nProvider>
    </QueryClientProvider>,
  );
}

describe("an answer that rests on documents", () => {
  it.each([
    ["de", "Quellen", "handbuch.pdf, Seite 3-5", "Sammlung handbooks"],
    ["en", "Sources", "handbuch.pdf, page 3-5", "Collection handbooks"],
  ] as const)("names file, pages and collection (%s)", (locale, heading, label, collection) => {
    show("Text ([1](#source-1a2b3c4d5e)).", [line([manual()])], locale);
    const list = screen.getByRole("region", { name: heading });
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
    expect(within(list).getByText(label)).toBeInTheDocument();
    expect(within(list).getByText(collection)).toBeInTheDocument();
    // Without an address of the document there is nothing to open.
    expect(within(list).queryByRole("link")).not.toBeInTheDocument();
  });

  it("numbers documents and web pages in one list and the statements that cite them", () => {
    const text =
      `Urlaub steht im [Handbuch](#source-1a2b3c4d5e), der Haushalt [hier](${PAGE.url}). ` +
      "Genauer ([Quelle](#source-1a2b3c4d5e)). Erfunden: [Quelle](#source-0000000000).";
    const { container } = show(text, [line([PAGE], "t0"), line([manual()])]);
    const paragraph = container.querySelector(".md p");
    expect(paragraph?.textContent).toBe(
      "Urlaub steht im Handbuch[1], der Haushalt hier[2]. Genauer ([1]). Erfunden: Quelle.",
    );
    // A reference is no address of the page.
    expect(container.querySelectorAll('.md a[href^="#"]')).toHaveLength(0);
  });

  it("links a document only at a web address and shows its name as text", () => {
    const { container } = show("Text.", [
      line([
        manual({ url: "https://files.example.org/h.pdf", pages: [[1, 1], [4, 6]] }),
        manual({ ref: "#source-2", title: "<img src=x onerror=alert(1)>", url: "javascript:alert(1)", pages: [] }),
        manual({ ref: "#source-3", title: "Notiz", personal: true, collection: null, pages: [] }),
      ]),
    ]);
    const links = screen.getAllByRole("link");
    expect(links.map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
      ["handbuch.pdf, Seiten 1, 4-6", "https://files.example.org/h.pdf"],
    ]);
    expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("Ihre persönlichen Dokumente")).toBeInTheDocument();
  });

  it("lists a document of several searches once, with the pages of all", () => {
    const tools = [line([manual()]), line([manual({ pages: [[6, 7], [1, 1]], chunks: [9, 4] })], "t2")];
    const [source, ...rest] = answerSources({ tools, content: "" }, []).searched;
    expect(rest).toEqual([]);
    expect(source).toMatchObject({ pages: [[1, 1], [3, 7]], chunks: [4, 9] });
  });

  it("lists a document of an earlier answer again where the answer cites it", () => {
    const [, before = []] = sourcesBefore([{ tools: [line([manual()])] }, { tools: [] }]);
    expect(answerSources({ tools: [], content: "Wie gesagt ([1](#source-1a2b3c4d5e))." }, before).cited).toEqual([manual()]);
    expect(answerSources({ tools: [], content: "Wie gesagt (#source-1a2b3c4d5eff)." }, before).cited).toEqual([]);
  });
});
