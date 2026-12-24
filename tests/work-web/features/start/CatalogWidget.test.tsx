import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { keys } from "@/api/queries";
import type { CatalogWidgetData, CatalogWidgetInfo, WidgetOf } from "@/api/types";
import { catalogWidget } from "@/features/start/catalog";
import { WidgetCatalog } from "@/features/start/WidgetCatalog";
import { CatalogWidget } from "@/features/start/widgets/CatalogWidget";
import { I18nProvider } from "@/i18n";

const widget: WidgetOf<"catalog"> = {
  id: "c",
  type: "catalog",
  title: "",
  x: 0,
  y: 0,
  w: 4,
  h: 4,
  entry: "archive.documents",
  widget_id: "inbox",
};

const INFO: CatalogWidgetInfo = {
  entry: "archive.documents",
  widget_id: "inbox",
  title: { de: "Neu im Posteingang", en: "New in the inbox" },
  content_type: "list",
  refresh: 300,
  link: { href: "https://docs.example.org/documents", new_tab: false },
};

const LIST: CatalogWidgetData = {
  state: "ok",
  count: null,
  items: [
    {
      title: '<img src="x"> [Invoice](https://evil.example.org)',
      time: "2026-12-20T08:30:00Z",
      link: { href: "https://docs.example.org/documents/12", new_tab: true },
    },
    { title: "Contract", time: null, link: null },
  ],
};

/** Answers of work-bff by path; a number is that status without a body. */
function stub(answers: Record<string, unknown>) {
  const asked: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) => {
      asked.push(url);
      const answer = answers[url] ?? 404;
      return Promise.resolve(
        typeof answer === "number"
          ? new Response(null, { status: answer })
          : new Response(JSON.stringify(answer), { status: 200, headers: { "Content-Type": "application/json" } }),
      );
    }),
  );
  return asked;
}

const PATH = "/api/v1/me/widgets";
const DATA = `${PATH}/archive.documents/inbox`;

function setup(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale="de">
        <CatalogWidget widget={widget} titleId="w-c" editing={false} tools={null} onChange={vi.fn()} />
      </I18nProvider>
    </QueryClientProvider>,
  );
  return client;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CatalogWidget", () => {
  it("shows the module's entries as plain text with the catalogue's links", async () => {
    stub({ [PATH]: { items: [INFO] }, [DATA]: LIST });
    setup();
    const first = await screen.findByRole("link", { name: /<img src="x">/ });
    expect(first).toHaveAttribute("href", "https://docs.example.org/documents/12");
    expect(first).toHaveAttribute("target", "_blank");
    expect(first).toHaveAttribute("rel", "noopener noreferrer");
    expect(first).toHaveTextContent('<img src="x"> [Invoice](https://evil.example.org) (öffnet in neuem Tab)');
    expect(document.querySelector("img")).toBeNull();
    expect(screen.getByText("Contract").closest("a")).toBeNull();
    expect(screen.getByRole("heading", { name: "Neu im Posteingang" })).toBeInTheDocument();
    const open = screen.getByRole("link", { name: "Öffnen" });
    expect(open).toHaveAttribute("href", "https://docs.example.org/documents");
    expect(open).not.toHaveAttribute("target");
  });

  it("shows a count as one number", async () => {
    stub({ [PATH]: { items: [{ ...INFO, content_type: "count", link: null }] }, [DATA]: { state: "ok", count: 1234, items: [] } });
    setup();
    expect(await screen.findByText("1.234")).toBeInTheDocument();
  });

  it("says when the module does not answer", async () => {
    stub({ [PATH]: { items: [INFO] }, [DATA]: { state: "error", count: null, items: [] } });
    setup();
    expect(await screen.findByText("Gerade nicht erreichbar.")).toBeInTheDocument();
  });

  it("shows nothing of a widget the person no longer has and reads no data for it", async () => {
    const asked = stub({ [PATH]: { items: [] } });
    setup();
    expect(await screen.findByText("Nicht mehr verfügbar.")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
    expect(asked).toEqual([PATH]);
  });

  it("drops the data it had once work-bff refuses it", async () => {
    stub({ [PATH]: { items: [INFO] }, [DATA]: LIST });
    const client = setup();
    expect(await screen.findByText("Contract")).toBeInTheDocument();
    stub({ [PATH]: { items: [INFO] }, [DATA]: 404 });
    await client.refetchQueries({ queryKey: keys.catalogWidget("archive.documents", "inbox") });
    expect(await screen.findByText("Nicht mehr verfügbar.")).toBeInTheDocument();
    expect(screen.queryByText("Contract")).toBeNull();
  });

  it("drops the data within a minute once the list no longer names the widget", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      stub({ [PATH]: { items: [INFO] }, [DATA]: LIST });
      setup();
      expect(await screen.findByText("Contract")).toBeInTheDocument();
      // Paused or blocked: the list loses the widget long before its `refresh` of 300 s.
      stub({ [PATH]: { items: [] } });
      await vi.advanceTimersByTimeAsync(60_000);
      expect(await screen.findByText("Nicht mehr verfügbar.")).toBeInTheDocument();
      expect(screen.queryByText("Contract")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("is found in the person's list by its entry and name only", () => {
    expect(catalogWidget({ items: [INFO] }, widget)).toBe(INFO);
    expect(catalogWidget({ items: [INFO] }, { ...widget, widget_id: "other" })).toBeUndefined();
    expect(catalogWidget(undefined, widget)).toBeUndefined();
  });
});

describe("the widget picker", () => {
  it("offers the person's catalogue widgets one by one", async () => {
    const onAddOffered = vi.fn();
    render(
      <I18nProvider locale="de">
        <WidgetCatalog mail={false} full={false} offered={[INFO]} onAdd={vi.fn()} onAddOffered={onAddOffered} onClose={vi.fn()} />
      </I18nProvider>,
    );
    expect(screen.queryByRole("button", { name: "Hinzufügen: Aus einem Modul" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Hinzufügen: Neu im Posteingang" }));
    expect(onAddOffered).toHaveBeenCalledWith(INFO);
  });
});
