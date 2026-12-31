import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { McpServer, ToolLine } from "@/api/types";
import { ToolLines } from "@/features/chat/ToolLines";
import { countTools, defaultSelection, opensBelow } from "@/features/tools/ToolsMenu";
import { I18nProvider } from "@/i18n";

function line(overrides: Partial<ToolLine> = {}): ToolLine {
  return {
    id: "t1",
    server_id: "s1",
    server: "Jira",
    tool: "create_issue",
    title: "Vorgang anlegen",
    access: "write",
    external: true,
    data_class: "internal",
    status: "pending",
    error: null,
    arguments: { summary: "Drucker defekt" },
    action_id: "a1",
    ...overrides,
  };
}

function setup(tools: ToolLine[]) {
  const onDecide = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <I18nProvider locale="de">
        <ToolLines conversationId="c1" tools={tools} busy={false} onDecide={onDecide} />
      </I18nProvider>
    </QueryClientProvider>,
  );
  return { onDecide };
}

describe("ToolLines", () => {
  it("shows the fields of an object on their own lines", () => {
    setup([line({ arguments: { workflow: "rueckruf", input: { name: "Frau Huber", tage: 2 }, leer: {}, liste: [1] } })]);
    expect(screen.getAllByRole("term").map((e) => e.textContent)).toEqual(["workflow", "input: name", "input: tage", "leer", "liste"]);
    expect(screen.getByText("Frau Huber")).toBeInTheDocument();
  });

  it.each([
    [{ "input: tage": 9, input: { tage: 2 } }, ["input: tage", "input"]],
    [{ input: { "a: b": 1 } }, ["input"]],
  ])("splits no object whose fields could be taken for others (%j)", (values, labels) => {
    setup([line({ arguments: values })]);
    expect(screen.getAllByRole("term").map((e) => e.textContent)).toEqual(labels);
  });

  it("asks before a write runs", async () => {
    const { onDecide } = setup([line()]);
    expect(screen.getByRole("group", { name: "Aktion bestätigen" })).toBeInTheDocument();
    expect(screen.getByText("Drucker defekt")).toBeInTheDocument();
    expect(screen.getByText(/außerhalb Ihrer Organisation/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ausführen" }));
    expect(onDecide).toHaveBeenCalledWith("a1", "confirm");
    await userEvent.click(screen.getByRole("button", { name: "Ablehnen" }));
    expect(onDecide).toHaveBeenCalledWith("a1", "decline");
  });

  it("shows a finished call as one line", () => {
    setup([line({ status: "done", access: "read", external: false, action_id: null, title: "Suche" })]);
    expect(screen.queryByRole("group", { name: "Aktion bestätigen" })).not.toBeInTheDocument();
    expect(screen.getByText("Werkzeug: Jira · Suche")).toBeInTheDocument();
    expect(screen.getByText("fertig")).toBeInTheDocument();
  });

  it("says that the chosen model is not cleared when the server refuses by data class", () => {
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <I18nProvider locale="de">
          <ToolLines
            conversationId="c1"
            tools={[
              line({
                status: "failed",
                access: "read",
                action_id: null,
                error: "PK-CLASS-001",
                error_class: "class_exceeded",
                correlation_id: "work-test-0001",
              }),
            ]}
            busy={false}
          />
        </I18nProvider>
      </QueryClientProvider>,
    );
    const what = "Das gewählte Modell oder diese Anbindung ist für diese Daten nicht freigegeben.";
    expect(container.querySelector(".tool-error-short")?.textContent).toBe(what);
    expect(container.querySelector("details > p")?.textContent).toBe(
      `${what} Wählen Sie ein Modell, das für diese Daten freigegeben ist, und stellen Sie die Frage erneut. ` +
        "Bleibt es dabei, muss die Verwaltung die höchste Datenklasse der Anbindung prüfen. " +
        "Kennung: work-test-0001",
    );
  });

  it("shows part 1 of a failure collapsed and the whole message open", () => {
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <I18nProvider locale="de">
          <ToolLines
            conversationId="c1"
            tools={[
              line({
                status: "failed",
                access: "read",
                action_id: null,
                error: "WORK-MCP-004",
                error_class: "invalid_input",
                correlation_id: "work-test-0001",
              }),
            ]}
            busy={false}
          />
        </I18nProvider>
      </QueryClientProvider>,
    );
    const summary = container.querySelector("summary");
    expect(summary?.querySelector(".tool-error-short")?.textContent).toBe(
      "Die Funktion konnte die Anfrage nicht ausführen.",
    );
    expect(summary?.textContent).not.toContain("Kennung");
    const body = container.querySelector("details > p");
    expect(body?.textContent).toBe(
      "Die Funktion konnte die Anfrage nicht ausführen. Formulieren Sie Ihre Anfrage im Gespräch anders. " +
        "Kennung: work-test-0001",
    );
  });

  it("shows a line the person stopped", () => {
    setup([line({ status: "stopped", access: "read", action_id: null })]);
    expect(screen.getByText("angehalten")).toBeInTheDocument();
  });

  it("shows a declined write without buttons", () => {
    setup([line({ status: "declined", action_id: null })]);
    expect(screen.queryByRole("button", { name: "Ausführen" })).not.toBeInTheDocument();
    expect(screen.getByText("abgelehnt")).toBeInTheDocument();
  });
});

describe("countTools", () => {
  const server = (id: string, names: string[]): McpServer => ({
    id,
    title: id,
    description: "",
    external: false,
    mode: "forward",
    max_class: "internal",
    state: "connected",
    detail: "",
    default_on: false,
    personal_default: null,
    key_scope: null,
    tools: names.map((name) => ({ name, title: name, access: "read" })),
  });

  it("counts every tool of a server, or the chosen ones", () => {
    const servers = [server("a", ["x", "y", "z"]), server("b", ["q"])];
    expect(countTools(servers, [{ server_id: "a", tools: null }])).toBe(3);
    expect(countTools(servers, [{ server_id: "a", tools: ["x"] }, { server_id: "b", tools: null }])).toBe(2);
    expect(countTools(servers, [{ server_id: "gone", tools: null }])).toBe(0);
  });
});

describe("defaultSelection", () => {
  const base: McpServer = {
    id: "a",
    title: "A",
    description: "",
    external: false,
    mode: "forward",
    max_class: "internal",
    state: "connected",
    detail: "",
    default_on: true,
    personal_default: null,
    key_scope: null,
    tools: [],
  };

  it("starts with the administrator's default unless the person chose otherwise", () => {
    const servers: McpServer[] = [
      base,
      { ...base, id: "b", default_on: true, personal_default: false },
      { ...base, id: "c", default_on: false, personal_default: true },
      { ...base, id: "d", default_on: true, state: "sign_in" },
    ];
    expect(defaultSelection(servers).map((item) => item.server_id)).toEqual(["a", "c"]);
  });
});

describe("opensBelow", () => {
  const button = (top: number) => ({ top, bottom: top + 30 }) as DOMRect;
  const area = { top: 60, bottom: 900 };

  it("opens above when the menu fits there", () => {
    expect(opensBelow(button(700), area, 300)).toBe(false);
  });

  it("opens below near the top of the scrolling area, as on the start page", () => {
    expect(opensBelow(button(250), area, 300)).toBe(true);
  });

  it("stays above when there is even less room below", () => {
    expect(opensBelow(button(500), { top: 300, bottom: 560 }, 300)).toBe(false);
  });
});
