import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";

import { keys } from "@/api/queries";
import type { Analysis, AnalysisList, Me } from "@/api/types";
import { AnalysisDeletePage, AnalysisRenamePage } from "@/features/analysis/AnalysisPages";
import { announcementOf } from "@/frame/bridge";
import { I18nProvider } from "@/i18n";

const SALES = { id: "a1", title: "Umsatz" } as Analysis;
const COSTS = { id: "a2", title: "Kosten" } as Analysis;

function Where() {
  const location = useLocation();
  return (
    <>
      <output data-testid="where">{location.pathname}</output>
      <output data-testid="said">{announcementOf(location.state) ?? ""}</output>
    </>
  );
}

let client: QueryClient;
let requests: { method: string; url: string; body: unknown }[];

function setup(path: string, answer: (method: string) => Response) {
  requests = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      const method = init.method ?? "GET";
      requests.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : undefined });
      return Promise.resolve(answer(method));
    }),
  );
  client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.me, { csrf_token: "token" } as Me);
  client.setQueryData(keys.analysis("a1"), SALES);
  client.setQueryData<AnalysisList>(keys.analyses, { items: [SALES, COSTS] } as AnalysisList);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale="de">
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/analyses/:id/rename" element={<AnalysisRenamePage />} />
            <Route path="/analyses/:id/delete" element={<AnalysisDeletePage />} />
            <Route path="*" element={<Where />} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("the pages behind the actions of an analysis", () => {
  it("rename it and say so on the analysis", async () => {
    setup("/analyses/a1/rename", () => Response.json({ ...SALES, title: "Umsatz 2026" }));
    const field = screen.getByRole("textbox", { name: "Neuer Titel (Pflicht)" });
    await userEvent.clear(field);
    await userEvent.type(field, "Umsatz 2026");
    await userEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(screen.getByTestId("where")).toHaveTextContent("/analyses/a1"));
    expect(requests).toEqual([{ method: "PATCH", url: "/api/v1/analyses/a1", body: { title: "Umsatz 2026" } }]);
    expect(screen.getByTestId("said")).toHaveTextContent("Umbenannt in „Umsatz 2026“.");
    expect(client.getQueryData<AnalysisList>(keys.analyses)?.items.map((a) => a.title)).toEqual(["Umsatz 2026", "Kosten"]);
  });

  it("delete it after the kit's question, with the focus on Abbrechen", async () => {
    setup("/analyses/a1/delete", () => new Response(null, { status: 204 }));
    expect(screen.getByRole("dialog", { name: "„Umsatz“ löschen?" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Abbrechen" })).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "Löschen" }));
    await waitFor(() => expect(screen.getByTestId("where")).toHaveTextContent(/^\/analyses$/));
    expect(requests).toEqual([{ method: "DELETE", url: "/api/v1/analyses/a1", body: undefined }]);
    expect(screen.getByTestId("said")).toHaveTextContent("„Umsatz“ wurde gelöscht.");
    expect(client.getQueryData<AnalysisList>(keys.analyses)?.items.map((a) => a.id)).toEqual(["a2"]);
  });

  it("go back to the analysis on Abbrechen when opened directly", async () => {
    setup("/analyses/a1/delete", () => new Response(null, { status: 204 }));
    await userEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    expect(screen.getByTestId("where")).toHaveTextContent("/analyses/a1");
    expect(requests).toEqual([]);
  });
});
