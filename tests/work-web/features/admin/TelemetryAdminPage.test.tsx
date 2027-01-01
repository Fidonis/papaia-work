import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";

import { keys } from "@/api/queries";
import type { CentralDebug, Me, Telemetry } from "@/api/types";
import { TelemetryAdminPage } from "@/features/admin/TelemetryAdminPage";
import { ToolsAdminPage } from "@/features/admin/ToolsAdminPage";
import { ToastProvider } from "@/frame/toasts";
import { I18nProvider } from "@/i18n";

import { FRAME } from "../../frame/fixture";

let requests: { method: string; url: string; body: unknown }[];
let status: number;
let stored: Telemetry = { mode: "quality" };
let debug: CentralDebug;
const NONE: CentralDebug = { available: true, four_eyes: true, may_request: true, may_approve: false, latest: null, readable: { written: true, personal: false, files: false, projects_with_files: false, tables: false, mail: false } };
const OPEN: NonNullable<CentralDebug["latest"]> = {
  id: "r-1",
  state: "open",
  reason: "Antworten brechen ab",
  requested_by: "Erika",
  requested_at: "2027-01-02T08:00:00Z",
  approved_by: null,
  approved_at: null,
  self_approved: false,
  expires_at: null,
  ended_at: null,
  ended: null,
};

function setup(element: React.ReactNode, { telemetry = true, admin = true, locale = "de" as "de" | "en" } = {}) {
  requests = [];
  status = 200;
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      const body = init.body ? (JSON.parse(String(init.body)) as Telemetry) : undefined;
      requests.push({ method: init.method ?? "GET", url, body });
      if (url.startsWith("/api/v1/admin/telemetry/debug")) {
        return Promise.resolve(
          new Response(JSON.stringify(debug), { status: 200, headers: { "Content-Type": "application/json" } }),
        );
      }
      const answer = url === "/api/v1/admin/telemetry" ? (body ?? stored) : { items: [], credentials: true };
      return Promise.resolve(
        new Response(JSON.stringify(status === 200 ? answer : {}), {
          status,
          headers: { "Content-Type": "application/json" },
        }),
      );
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.frame(locale), FRAME);
  client.setQueryData(keys.me, { csrf_token: "token-1", admin, telemetry, name: "Dev" } as Me);
  client.setQueryData(keys.adminRequests, []);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale={locale}>
        <ToastProvider>
          <MemoryRouter>{element}</MemoryRouter>
        </ToastProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

const written = () => requests.filter((r) => r.method !== "GET");

afterEach(() => {
  stored = { mode: "quality" };
  vi.unstubAllGlobals();
});

describe("the mode of the traces", () => {
  it("is changed with the button, and only then", async () => {
    const toasts = document.createElement("div");
    toasts.id = "pk-toasts";
    toasts.innerHTML = '<div role="status"></div>';
    document.body.append(toasts);
    setup(<TelemetryAdminPage />);
    const mode = await screen.findByRole("combobox", { name: "Modus" });
    const save = screen.getByRole("button", { name: "Speichern" });
    expect(mode).toHaveValue("quality");
    expect(save).toBeDisabled();
    await userEvent.selectOptions(mode, "Aus");
    expect(written()).toEqual([]);
    expect(screen.queryByText(/nichts gesendet/)).not.toBeInTheDocument();
    await userEvent.click(save);
    await waitFor(() => expect(screen.getByText("Gespeichert.")).toBeInTheDocument());
    expect(written()).toEqual([{ method: "PUT", url: "/api/v1/admin/telemetry", body: { mode: "off" } }]);
    expect(mode).toHaveValue("off");
    expect(save).toBeDisabled();
    toasts.remove();
  });

  it("says that a restored backup switched it off, until a mode is chosen", async () => {
    stored = { mode: "off", restored_at: "2027-01-02T08:00:00Z" };
    setup(<TelemetryAdminPage />);
    expect(await screen.findByText(/weil eine Sicherung des Arbeitsplatzes eingespielt wurde/)).toHaveTextContent(
      /2027.*jedes Debug beendet.*neu eingeschaltet werden/,
    );
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Modus" }), "Qualität");
    await userEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(screen.queryByText(/eine Sicherung des Arbeitsplatzes/)).not.toBeInTheDocument());
  });

  it("cannot be switched on while the earlier debug could not be ended", async () => {
    stored = { mode: "off", held: true, exclusion: true };
    setup(<TelemetryAdminPage />);
    expect(await screen.findByText(/noch nicht einschaltbar: Eine Sicherung/)).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Modus" })).toBeDisabled();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("keeps the choice and says so when it is refused", async () => {
    setup(<TelemetryAdminPage />);
    const mode = await screen.findByRole("combobox", { name: "Modus" });
    status = 503;
    await userEvent.selectOptions(mode, "Aus");
    await userEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(mode).toHaveValue("off");
    expect(screen.getByRole("button", { name: "Speichern" })).toBeEnabled();
  });

  it("says which file keeps the traces back, and only then", async () => {
    stored = { mode: "quality", resting: "secret_file" };
    setup(<TelemetryAdminPage />);
    expect(await screen.findByText(/^Es wird nichts gesendet: .*WORK_TRACES_SECRET_FILE/)).toBeVisible();
  });

  it("says that ratings are kept back, and only then", async () => {
    stored = { mode: "quality", ratings_resting: true };
    setup(<TelemetryAdminPage />);
    expect(await screen.findByText(/^Bewertungen .*WORK_RATINGS_SECRET_FILE/)).toBeVisible();
    expect(screen.queryByText(/WORK_TRACES_SECRET_FILE/)).not.toBeInTheDocument();
  });

  it("lets the administration decide whether conversations can be left out", async () => {
    stored = { mode: "quality", central_debug: "on", exclusion: true };
    setup(<TelemetryAdminPage />);
    const check = await screen.findByRole("checkbox", { name: /vom zentralen Debug ausnehmen/ });
    expect(check).toBeChecked();
    await userEvent.click(check);
    expect(written()).toEqual([
      { method: "PUT", url: "/api/v1/admin/telemetry/exclusion", body: { allowed: false } },
    ]);
  });

  it("says that nothing is deleted at the receiver, and how much waits", async () => {
    stored = { mode: "quality", deletions_resting: true, deletions_open: 3 };
    setup(<TelemetryAdminPage />);
    expect(await screen.findByText(/WORK_DELETIONS_SECRET_FILE/)).toBeVisible();
    expect(screen.getByText(/noch zu löschen sind: 3/)).toBeVisible();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("is explained on request only", async () => {
    setup(<TelemetryAdminPage />, { locale: "en" });
    const text = await screen.findByText(/^Quality: for each answer/);
    expect(text).not.toBeVisible();
    await userEvent.click(screen.getByText("What is recorded?"));
    expect(text).toBeVisible();
  });
});

describe("debug of all conversations", () => {
  it("is not there without the workplace saying so", async () => {
    setup(<TelemetryAdminPage />);
    await screen.findByRole("combobox", { name: "Modus" });
    expect(screen.queryByText("Zentrales Debug")).not.toBeInTheDocument();
    expect(requests.map((r) => r.url)).toEqual(["/api/v1/admin/telemetry"]);
  });

  it("is asked for with a reason", async () => {
    stored = { mode: "quality", central_debug: "on" };
    debug = NONE;
    setup(<TelemetryAdminPage />);
    const ask = await screen.findByRole("button", { name: "Freigabe beantragen" });
    expect(ask).toBeDisabled();
    await userEvent.type(screen.getByRole("textbox", { name: /Begründung/ }), " Antworten brechen ab ");
    debug = { ...NONE, latest: OPEN };
    await userEvent.click(ask);
    expect(await screen.findByText("Wartet auf die Freigabe.")).toBeInTheDocument();
    expect(written()).toEqual([
      { method: "POST", url: "/api/v1/admin/telemetry/debug", body: { reason: "Antworten brechen ab" } },
    ]);
    expect(screen.queryByRole("button", { name: "Freigeben" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Zurückziehen" })).toBeInTheDocument();
  });

  it("is released by the second person, who does not see the mode", async () => {
    debug = { ...NONE, may_request: false, may_approve: true, latest: OPEN };
    setup(<TelemetryAdminPage />, { admin: false });
    const release = await screen.findByRole("button", { name: "Freigeben" });
    expect(screen.queryByRole("combobox", { name: "Modus" })).not.toBeInTheDocument();
    expect(screen.getByText(/Antworten brechen ab/)).toBeInTheDocument();
    debug = {
      ...debug,
      may_approve: false,
      latest: { ...OPEN, state: "active", approved_by: "Max", approved_at: OPEN.requested_at, expires_at: "2027-01-09T08:00:00Z" },
    };
    await userEvent.click(release);
    expect(await screen.findByText(/^Läuft bis/)).toBeInTheDocument();
    expect(written().map((r) => r.url)).toEqual(["/api/v1/admin/telemetry/debug/r-1/approve"]);
    await userEvent.click(screen.getByRole("button", { name: "Beenden" }));
    await waitFor(() => expect(written().at(-1)?.method).toBe("DELETE"));
  });

  it("names the reason only while it is kept, and asks for no names in it", async () => {
    stored = { mode: "quality", central_debug: "on" };
    debug = { ...NONE, latest: { ...OPEN, state: "ended", reason: null, ended: "unreadable" } };
    setup(<TelemetryAdminPage />);
    expect(await screen.findByText(/^Beendet: Die Vier-Augen-Einstellung war nicht lesbar/)).toBeInTheDocument();
    expect(screen.queryByText(/^Begründung: /)).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: /Begründung/ })).toHaveAccessibleDescription("Bitte keine Namen nennen.");
  });

  it("explains on request why few answers can be read", async () => {
    stored = { mode: "quality", central_debug: "on" };
    debug = NONE;
    setup(<TelemetryAdminPage />);
    const text = await screen.findByText(/^Sind nur wenige Antworten lesbar, ist das kein Fehler/);
    expect(text).not.toBeVisible();
    await userEvent.click(screen.getByText("Was ist das?"));
    expect(text).toBeVisible();
  });

  it("says when the second person has no role of their own", async () => {
    stored = { mode: "quality", central_debug: "no_role" };
    setup(<TelemetryAdminPage />);
    expect(await screen.findByText(/WORK_CONFIRM_ROLE/)).toBeInTheDocument();
    expect(screen.queryByText("Zentrales Debug")).not.toBeInTheDocument();
  });

  it("says that one person is enough, and cannot be asked for in the mode off", async () => {
    stored = { mode: "off", central_debug: "on" };
    debug = { ...NONE, four_eyes: false, available: false };
    setup(<TelemetryAdminPage />, { locale: "en" });
    expect(await screen.findByText("There is no debug in the mode “Off”.")).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.getByText(/^One person is enough/)).not.toBeVisible();
  });
});

describe("the link to it", () => {
  it("is there only with a receiver", async () => {
    setup(<ToolsAdminPage />);
    expect(await screen.findByRole("link", { name: "Telemetrie" })).toHaveAttribute("href", "/admin/telemetry");
  });

  it("is missing without one", async () => {
    setup(<ToolsAdminPage />, { telemetry: false });
    expect(await screen.findByRole("link", { name: "Vorlagen verwalten" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Telemetrie" })).not.toBeInTheDocument();
  });
});
