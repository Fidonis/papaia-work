import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";

import { keys } from "@/api/queries";
import type { Me, Telemetry } from "@/api/types";
import { TelemetryAdminPage } from "@/features/admin/TelemetryAdminPage";
import { ToolsAdminPage } from "@/features/admin/ToolsAdminPage";
import { ToastProvider } from "@/frame/toasts";
import { I18nProvider } from "@/i18n";

import { FRAME } from "../../frame/fixture";

let requests: { method: string; url: string; body: unknown }[];
let status: number;
let stored: Telemetry = { mode: "quality" };

function setup(element: React.ReactNode, { telemetry = true, locale = "de" as "de" | "en" } = {}) {
  requests = [];
  status = 200;
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      const body = init.body ? (JSON.parse(String(init.body)) as Telemetry) : undefined;
      requests.push({ method: init.method ?? "GET", url, body });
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
  client.setQueryData(keys.me, { csrf_token: "token-1", admin: true, telemetry, name: "Dev" } as Me);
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

  it("is explained on request only", async () => {
    setup(<TelemetryAdminPage />, { locale: "en" });
    const text = await screen.findByText(/^Quality: for each answer/);
    expect(text).not.toBeVisible();
    await userEvent.click(screen.getByText("What is recorded?"));
    expect(text).toBeVisible();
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
