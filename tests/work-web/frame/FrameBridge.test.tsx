import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router";
import type { Mock } from "vitest";

import { keys } from "@/api/queries";
import type { Me } from "@/api/types";
import type { ShellState } from "@/frame/bridge";
import { FrameBridge, useFrameTitle } from "@/frame/FrameBridge";
import { I18nProvider, useI18n } from "@/i18n";

import { CATALOG, FRAME } from "./fixture";

// The frame as work-bff writes it around the start page (a part of it).
const DOCUMENT = `
  <aside id="pk-sidebar">
    <nav data-pk-zone="nav"><a href="/">Übersicht</a><a href="/analyses">Analysen</a></nav>
    <section data-pk-zone="panel"><div data-pk-panel-body>
      <ul><li class="pk-panel-row"><a href="/c/k3w9">Bericht</a>
        <details class="pk-menu" open><summary>…</summary>
          <ul><li><a class="pk-menu-item" href="/c/k3w9/rename">Umbenennen</a></li></ul>
        </details></li></ul>
    </div></section>
    <div data-pk-zone="footer"><a href="/help">Hilfe</a></div>
  </aside>
  <header class="pk-page-header">
    <div class="pk-page-heading"><h1>Übersicht</h1></div>
    <div class="pk-actions"><span id="from-server">server</span></div>
  </header>`;

function Where() {
  const location = useLocation();
  const navigate = useNavigate();
  const { locale } = useI18n();
  return (
    <>
      <output data-testid="where">{location.pathname}</output>
      <output data-testid="locale">{locale}</output>
      <button type="button" onClick={() => void navigate("/c/k3w9")}>
        to conversation
      </button>
      <button type="button" onClick={() => void navigate("/analyses/7")}>
        to analysis
      </button>
      <button type="button" onClick={() => void navigate("/analyses?from=flow:run:r-17")}>
        from flow
      </button>
      <button type="button" onClick={() => void navigate("/analyses?from=flow:run:a%2Fb")}>
        from nowhere
      </button>
    </>
  );
}

function Titled({ title }: { title?: string }) {
  useFrameTitle(title);
  return null;
}

let update: Mock<(state: ShellState) => void>;
let closeDrawer: Mock<(options?: { focus?: boolean }) => boolean>;

function setup(path = "/", title?: string) {
  document.body.innerHTML = DOCUMENT;
  document.documentElement.lang = "de";
  update = vi.fn<(state: ShellState) => void>();
  closeDrawer = vi.fn<(options?: { focus?: boolean }) => boolean>(() => true);
  // The list of conversations stays on its way, so the panel keeps work-bff's rows.
  vi.stubGlobal("fetch", vi.fn(() => new Promise(() => undefined)));
  window.pkShell = { update, closeDrawer };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.frame("de"), { ...FRAME, catalog: CATALOG });
  client.setQueryData(keys.frame("en"), { ...FRAME, lang: "en" });
  client.setQueryData(keys.me, { csrf_token: "token-1" } as Me);
  const root = document.createElement("div");
  document.body.append(root);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <MemoryRouter initialEntries={[path]}>
          <FrameBridge>
            <Routes>
              <Route path="*" element={<Where />} />
            </Routes>
            <Titled title={title} />
          </FrameBridge>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
    { container: root },
  );
}

afterEach(() => {
  delete window.pkShell;
  vi.unstubAllGlobals();
});

describe("FrameBridge", () => {
  it("leaves the frame of the first page as work-bff wrote it", () => {
    setup("/");
    expect(update).not.toHaveBeenCalled();
    expect(document.getElementById("from-server")).not.toBeNull();
  });

  it("updates the frame on every change of route, with the focus on the title", async () => {
    setup("/");
    await userEvent.click(screen.getByRole("button", { name: "to analysis" }));
    expect(update).toHaveBeenLastCalledWith({
      title: "Analyse",
      navCurrent: "/analyses",
      panelCurrent: null,
      focus: true,
    });
    await userEvent.click(screen.getByRole("button", { name: "to conversation" }));
    expect(update).toHaveBeenLastCalledWith({
      title: "Gespräch",
      navCurrent: "/c/k3w9",
      panelCurrent: "/c/k3w9",
      focus: true,
    });
  });

  it("sets a title from the data without moving the focus", () => {
    setup("/c/k3w9", "Quartalszahlen");
    expect(update).toHaveBeenCalledTimes(1);
    expect(update).toHaveBeenLastCalledWith({ title: "Quartalszahlen", focus: false });
  });

  it("opens the links of the navigation and the panel in the router", () => {
    setup("/");
    const link = screen.getByText("Analysen");
    const plain = fireEvent.click(link);
    expect(plain).toBe(false); // the browser does not load a document
    expect(screen.getByTestId("where")).toHaveTextContent("/analyses");
    expect(closeDrawer).toHaveBeenCalledWith({ focus: false });

    fireEvent.click(screen.getByText("Umbenennen"));
    expect(screen.getByTestId("where")).toHaveTextContent("/c/k3w9/rename");
    expect(document.querySelector("details.pk-menu")?.hasAttribute("open")).toBe(false);
  });

  it("leaves modified clicks and the footer to the browser", () => {
    setup("/");
    expect(fireEvent.click(screen.getByText("Analysen"), { ctrlKey: true })).toBe(true);
    expect(fireEvent.click(screen.getByText("Hilfe"))).toBe(true);
    expect(screen.getByTestId("where")).toHaveTextContent("/");
  });

  it("renders the header actions of a page the router opened, with the kit's markup", async () => {
    setup("/");
    await userEvent.click(screen.getByRole("button", { name: "to conversation" }));
    const actions = document.querySelector(".pk-actions");
    expect(actions?.querySelector("#from-server")).toBeNull();
    const primary = actions?.querySelector('a.pk-btn[data-pk-variant="primary"]');
    expect(primary).toHaveAttribute("href", "/");
    expect(primary).toHaveTextContent("Neues Gespräch");
    const summary = actions?.querySelector("details.pk-menu > summary.pk-btn");
    expect(summary).toHaveAttribute("aria-label", "Weitere Aktionen");
    const items = [...(actions?.querySelectorAll("a.pk-menu-item") ?? [])];
    expect(items.map((a) => a.getAttribute("href"))).toEqual([
      "/c/k3w9/rename",
      "/api/v1/conversations/k3w9/export",
      "/c/k3w9/delete",
    ]);
    expect(items[2]).toHaveAttribute("data-pk-destructive", "");

    await userEvent.click(screen.getByRole("button", { name: "to analysis" }));
    expect(document.querySelector(".pk-actions a.pk-btn")).toBeNull();
  });

  it("shows the way back of a page the router opened with ?from=", async () => {
    setup("/");
    const crumbs = () => [...document.querySelectorAll(".pk-page-heading nav.pk-breadcrumb a")];
    await userEvent.click(screen.getByRole("button", { name: "from flow" }));
    expect(crumbs().map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
      ["Zurück zu Flow", "https://flow.example.org/runs/r-17"],
    ]);
    expect(document.querySelector(".pk-page-heading > nav + h1")).not.toBeNull();
    // Another page, or a value the kit does not resolve: no breadcrumb.
    await userEvent.click(screen.getByRole("button", { name: "to analysis" }));
    expect(document.querySelector(".pk-breadcrumb")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "from nowhere" }));
    expect(document.querySelector(".pk-breadcrumb")).toBeNull();
  });

  it("leaves the breadcrumb of the first page as work-bff wrote it", () => {
    setup("/analyses?from=flow:run:r-17");
    expect(document.querySelector(".pk-breadcrumb")).toBeNull();
  });

  it("follows a language changed in another module", () => {
    setup("/");
    act(() => {
      window.dispatchEvent(new CustomEvent("pk:preferences", { detail: { appearance: "dark", locale: "en" } }));
    });
    expect(screen.getByTestId("locale")).toHaveTextContent("en");
    expect(document.documentElement.lang).toBe("en");
  });
});
