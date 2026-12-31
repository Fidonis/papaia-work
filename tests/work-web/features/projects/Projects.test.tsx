import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";

import { keys } from "@/api/queries";
import type { Me, Project, ProjectList } from "@/api/types";
import { TurnProvider } from "@/features/chat/turns";
import { ProjectNewPage } from "@/features/projects/ProjectNewPage";
import { ProjectNote } from "@/features/projects/ProjectNote";
import { ProjectPage } from "@/features/projects/ProjectPage";
import { ProjectsPage } from "@/features/projects/ProjectsPage";
import { ToastProvider } from "@/frame/toasts";
import { I18nProvider } from "@/i18n";

import { FRAME } from "../../frame/fixture";

const LIST: ProjectList = {
  limit: 100,
  items: [{ id: "p1", name: "Angebot Muster", chats: 2, files: 1, updated_at: "2026-12-01T10:00:00Z" }],
};

const PROJECT: Project = {
  id: "p1",
  name: "Angebot Muster",
  instructions: "Antworte knapp.",
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
  files: [{ id: "f1", name: "Preise.txt", media_type: "text/plain", size: 10, chars: 10 }],
  chats: [{ id: "c1", title: "Rabatte", updated_at: "2026-12-01T10:00:00Z" }],
  files_limit: 20,
};

const CONVERSATIONS = {
  items: [
    { id: "c1", title: "Rabatte", model: null, created_at: "2026-12-01T10:00:00Z", updated_at: "2026-12-01T10:00:00Z" },
    { id: "c2", title: "Lieferzeit", model: null, created_at: "2026-12-01T10:00:00Z", updated_at: "2026-12-01T10:00:00Z" },
  ],
  next_page_token: null,
};

let requests: { method: string; url: string; body: unknown }[];

function answer(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(body === undefined ? null : JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

function Where() {
  const { pathname } = useLocation();
  return <p>Weiter zu {pathname}</p>;
}

function setup(path: string, pattern: string, element: React.ReactNode) {
  requests = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      const method = init.method ?? "GET";
      const body = typeof init.body === "string" ? JSON.parse(init.body) : undefined;
      requests.push({ method, url, body });
      if (method === "DELETE" || method === "PUT" && url.includes("/chats/")) return answer(undefined, 204);
      if (method === "POST" && url === "/api/v1/projects") return answer({ ...PROJECT, id: "p2", name: "Neu" }, 201);
      if (method === "PUT") return answer({ ...PROJECT, ...(body as object) });
      if (url === "/api/v1/projects") return answer(LIST);
      if (url === "/api/v1/projects/p1") return answer(PROJECT);
      if (url === "/api/v1/conversations") return answer(CONVERSATIONS);
      return answer({});
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(keys.frame("de"), FRAME);
  client.setQueryData(keys.me, {
    csrf_token: "token-1",
    admin: false,
    name: "Dev",
    partner_name: "papaia",
    files: { max_bytes: 1000, per_message: 5, extraction: true },
  } as unknown as Me);
  client.setQueryData(keys.models, { models: ["chat-small"], default: "chat-small" });
  render(
    <QueryClientProvider client={client}>
      <I18nProvider locale="de">
        <ToastProvider>
          <TurnProvider>
            <MemoryRouter initialEntries={[path]}>
              <Routes>
                <Route path={pattern} element={element} />
                <Route path="*" element={<Where />} />
              </Routes>
            </MemoryRouter>
          </TurnProvider>
        </ToastProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("projects", () => {
  it("lists the projects with their number of chats and files", async () => {
    setup("/projects", "/projects", <ProjectsPage />);

    const row = (await screen.findByRole("link", { name: "Angebot Muster" })).closest("tr")!;
    expect(row).toHaveTextContent("21");
    expect(screen.getByRole("link", { name: "Neues Projekt" })).toHaveAttribute("href", "/projects/new");
  });

  it("creates a project and opens it", async () => {
    setup("/projects/new", "/projects/new", <ProjectNewPage />);
    const user = userEvent.setup();

    await user.type(await screen.findByRole("textbox", { name: /Name/ }), "Neu");
    await user.click(screen.getByRole("button", { name: "Projekt anlegen" }));

    expect(await screen.findByText("Weiter zu /projects/p2")).toBeInTheDocument();
    expect(requests.find((r) => r.method === "POST")?.body).toEqual({ name: "Neu", instructions: "" });
  });

  it("saves new instructions", async () => {
    setup("/projects/p1", "/projects/:id", <ProjectPage />);
    const user = userEvent.setup();

    const instructions = await screen.findByRole("textbox", { name: "Anweisungen" });
    await user.clear(instructions);
    await user.type(instructions, "Antworte ausführlich.");
    await user.click(screen.getByRole("button", { name: "Speichern" }));

    await waitFor(() => expect(requests.some((r) => r.method === "PUT")).toBe(true));
    expect(requests.find((r) => r.method === "PUT")).toMatchObject({
      url: "/api/v1/projects/p1",
      body: { name: "Angebot Muster", instructions: "Antworte ausführlich." },
    });
  });

  it("deletes a file only after the question", async () => {
    setup("/projects/p1", "/projects/:id", <ProjectPage />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Preise.txt löschen" }));
    expect(requests.some((r) => r.method === "DELETE")).toBe(false);
    const dialog = screen.getByRole("dialog", { hidden: true });
    await user.click(within(dialog).getByRole("button", { name: "Löschen", hidden: true }));

    await waitFor(() =>
      expect(requests).toContainEqual({ method: "DELETE", url: "/api/v1/projects/p1/files/f1", body: undefined }),
    );
  });

  it("moves an existing chat into the project and takes one out", async () => {
    setup("/projects/p1", "/projects/:id", <ProjectPage />);
    const user = userEvent.setup();

    const choice = await screen.findByRole("combobox", { name: "Vorhandenes Gespräch hinzufügen" });
    // The chat that is in the project already is not offered.
    expect(within(choice).queryByRole("option", { name: "Rabatte" })).not.toBeInTheDocument();
    await user.selectOptions(choice, "c2");
    await user.click(screen.getByRole("button", { name: "Hinzufügen" }));
    await waitFor(() =>
      expect(requests).toContainEqual({ method: "PUT", url: "/api/v1/projects/p1/chats/c2", body: undefined }),
    );

    await user.click(screen.getByRole("button", { name: "„Rabatte“ aus dem Projekt herausnehmen" }));
    await waitFor(() =>
      expect(requests).toContainEqual({ method: "DELETE", url: "/api/v1/projects/p1/chats/c1", body: undefined }),
    );
  });

  it("takes a conversation out of its project from the conversation", async () => {
    setup("/c/c1", "/c/:id", <ProjectNote project={{ id: "p1", name: "Angebot Muster" }} conversationId="c1" />);
    const user = userEvent.setup();

    expect(screen.getByRole("link", { name: "Angebot Muster" })).toHaveAttribute("href", "/projects/p1");
    await user.click(screen.getByRole("button", { name: "Aus dem Projekt nehmen" }));

    await waitFor(() =>
      expect(requests).toContainEqual({ method: "DELETE", url: "/api/v1/projects/p1/chats/c1", body: undefined }),
    );
  });
});
