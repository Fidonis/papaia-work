import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";

import { keys } from "@/api/queries";
import type { AdminServer, AdminTool, Me } from "@/api/types";
import { ServerAdminPage } from "@/features/admin/ServerAdminPage";
import { I18nProvider } from "@/i18n";

import { FRAME } from "../../frame/fixture";

function tool(name: string, access: "read" | "write", state: AdminTool["state"] = "new"): AdminTool {
  return {
    name,
    title: name,
    description: "",
    input_schema: { type: "object" },
    output_schema: null,
    annotations: {},
    access,
    enabled: state === "offered",
    state,
    seen_at: "2026-12-01T08:00:00Z",
  } as AdminTool;
}

const SERVER: AdminServer = {
  id: "s1",
  slug: "espocrm",
  origin: "platform:addon:espocrm/espocrm@1.0.0",
  title: "EspoCRM",
  description: "",
  url: "http://espocrm-mcp:8000/mcp",
  internal: true,
  internal_host: true,
  mode: "exchange",
  mode_hint: "exchange",
  audience: "mcp-espocrm",
  max_class: "internal",
  state: "new",
  health: "reachable",
  health_detail: "",
  checked_at: null,
  default_on: false,
  access: "all",
  roles: [],
  instructions_mode: "use",
  instructions_text: "",
  seen_instructions: "",
  instructions_changed: false,
  identity_headers: false,
  key_header: "Authorization",
  key_scheme: "bearer",
  key_scope: "admin",
  admin_key_set: false,
  scopes: [],
  discovered: false,
  oauth: null,
  catalogue: { entry: "espocrm", provider: "addon:espocrm", version: "1.0.0", content_hash: "h", blocked: null },
  connected: 0,
  approved_by: null,
  approved_at: null,
  tools: [],
  work_client: "papaia-work",
};

let requests: { method: string; url: string; body: unknown }[];

function setup(server: AdminServer, answer: AdminServer) {
  requests = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      const method = init.method ?? "GET";
      requests.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : undefined });
      return Promise.resolve(
        new Response(JSON.stringify(answer), { status: 200, headers: { "Content-Type": "application/json" } }),
      );
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.frame("de"), FRAME);
  client.setQueryData(keys.me, { csrf_token: "token-1", admin: true } as Me);
  client.setQueryData(keys.adminServer(server.id), server);
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale="de">
        <MemoryRouter initialEntries={[`/admin/integrations/${server.id}`]}>
          <Routes>
            <Route path="/admin/integrations/:id" element={<ServerAdminPage />} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the approval of a tool server", () => {
  it("approves the reading tools and switches the server on in one step", async () => {
    const approved: AdminServer = {
      ...SERVER,
      state: "approved",
      discovered: true,
      default_on: true,
      tools: [tool("search", "read", "offered"), tool("update", "write")],
      discovery_error: null,
    };
    setup(SERVER, approved);
    // Approval does not wait for "Werkzeuge abrufen": the workplace lists them itself.
    const button = screen.getByRole("button", { name: "Freigeben" });
    expect(button).toBeEnabled();
    expect(screen.getByRole("checkbox", { name: "Alle lesenden Werkzeuge freigeben" })).toBeChecked();
    await userEvent.click(screen.getByRole("checkbox", { name: "In neuen Gesprächen an" }));
    await userEvent.click(button);
    expect(requests).toEqual([
      {
        method: "POST",
        url: "/api/v1/admin/mcp/servers/s1/approve",
        body: { read_tools: true, default_on: true },
      },
    ]);
    expect(await screen.findByRole("button", { name: "Pausieren" })).toBeInTheDocument();
    expect(screen.queryByText(/Das Modell sieht keine/)).toBeNull();
  });

  it("says that the model sees no tools when none could be listed", async () => {
    const approved: AdminServer = { ...SERVER, state: "approved", discovery_error: "exchange_refused" };
    setup(SERVER, approved);
    await userEvent.click(screen.getByRole("button", { name: "Freigeben" }));
    expect(await screen.findByText(/das Modell sieht keine/)).toHaveTextContent("exchange_refused");
    // The refused exchange is a missing pairing: the operator's command is named.
    expect(
      screen.getByText(
        "papaia-ctl pairing approve --client=papaia-work --audience=mcp-espocrm --effects=r",
      ),
    ).toBeInTheDocument();
  });

  it("names the pairing for an entry whose audience leaves out the workplace", () => {
    const blocked: AdminServer = {
      ...SERVER,
      catalogue: { ...SERVER.catalogue!, blocked: "not_approved" },
    };
    setup(blocked, blocked);
    expect(screen.getByText(/Client des Arbeitsplatzes \(papaia-work\)/)).toHaveTextContent("mcp-espocrm");
    expect(screen.getByText(/--audience=mcp-espocrm/)).toBeInTheDocument();
  });

  it("leaves the reading tools of a server added by hand to the administrator", () => {
    setup({ ...SERVER, origin: "manual", catalogue: null }, SERVER);
    expect(screen.getByRole("checkbox", { name: "Alle lesenden Werkzeuge freigeben" })).not.toBeChecked();
  });

  it("warns about an approved server without an approved tool", () => {
    setup({ ...SERVER, state: "approved", discovered: true, tools: [tool("update", "write")] }, SERVER);
    expect(screen.getByText(/Kein Werkzeug dieses Servers ist freigegeben/)).toBeInTheDocument();
  });
});

describe("the highest data class", () => {
  const options = () =>
    Array.from(screen.getByRole<HTMLSelectElement>("combobox", { name: "Höchste Datenklasse" }).options, (o) => o.value);

  it("offers no class above the one the catalogue declares for the web search", () => {
    const search = { ...SERVER, max_class: "internal", class_limit: "internal" };
    setup(search, search);
    expect(options()).toEqual(["public", "internal"]);
    expect(screen.getByText(/nur bis „Intern“ zu/)).toBeInTheDocument();
  });

  it("offers every class for any other server", () => {
    setup(SERVER, SERVER);
    expect(options()).toHaveLength(8);
  });
});
