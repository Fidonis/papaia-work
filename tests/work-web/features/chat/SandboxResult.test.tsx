import { render, screen, within } from "@testing-library/react";

import type { SandboxView, ToolLine } from "@/api/types";
import { ToolLines } from "@/features/chat/ToolLines";
import { I18nProvider } from "@/i18n";

const VIEW: SandboxView = {
  tool: "run_code",
  files: [
    { id: "f1", name: "diagramm.png", media_type: "image/png", size: 2048, picture: true },
    { id: "f2", name: "<img src=x>.txt", media_type: "text/plain", size: 3, picture: false },
  ],
  notes: ["Ein Hinweis der Sandbox."],
  skipped: [{ code: "file_not_passed_limit", file: "gross.txt" }],
  run: { status: "timeout", exit_code: null, stdout: "<script>alert(1)</script>", stderr: "", truncated: true },
};

function line(sandbox: SandboxView, more: Partial<ToolLine> = {}): ToolLine {
  return {
    id: "t1",
    server_id: "s1",
    server: "Sandbox",
    tool: sandbox.tool,
    title: "Code ausführen",
    access: "read",
    external: false,
    data_class: "professional_secret",
    status: "done",
    error: null,
    arguments: { code: "print(1)\nprint(2)" },
    action_id: null,
    sources: null,
    calculation: null,
    sandbox,
    ...more,
  };
}

function show(tools: ToolLine[], locale: "de" | "en" = "de") {
  return render(
    <I18nProvider locale={locale}>
      <ToolLines conversationId="c1" tools={tools} busy={false} />
    </I18nProvider>,
  );
}

describe("the line of a call in the sandbox", () => {
  it("shows code, output as text and the files to download", () => {
    const { container } = show([line(VIEW)]);
    expect(container.querySelector("dd pre")?.textContent).toBe("print(1)\nprint(2)");
    expect(screen.getByText("<script>alert(1)</script>")).toBeInTheDocument();
    expect(screen.getByText("Abgebrochen: Die Laufzeit ist überschritten.")).toBeInTheDocument();
    expect(screen.getByText("Die Ausgabe ist gekürzt.")).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();

    const files = screen.getByRole("list", { name: "Erzeugte Dateien" });
    const links = within(files).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/api/v1/conversations/c1/results/f1",
      "/api/v1/conversations/c1/results/f2",
    ]);
    expect(links[1]).toHaveAttribute("download", "<img src=x>.txt");
    // Only the picture is shown; the name of the other file is text.
    const pictures = files.querySelectorAll("img");
    expect(pictures).toHaveLength(1);
    expect(pictures[0]).toHaveAttribute("src", "/api/v1/conversations/c1/results/f1/picture");
    expect(screen.getByText("Ein Hinweis der Sandbox.")).toBeInTheDocument();
    expect(
      screen.getByText("Nicht an den Code übergeben: gross.txt (zu groß oder der Speicher der Sandbox ist voll)."),
    ).toBeInTheDocument();
  });

  it("lists added, removed and changed passages of two documents", () => {
    const view: SandboxView = {
      tool: "compare_documents",
      files: [],
      notes: [],
      skipped: [],
      comparison: {
        summary: { added: 1, removed: 1, changed: 1 },
        changes: [
          {
            type: "changed",
            old_position: 2,
            new_position: 2,
            old_text: "Laufzeit 12 Monate.",
            new_text: "Laufzeit 24 Monate.",
            words: [
              ["equal", "Laufzeit "],
              ["delete", "12"],
              ["insert", "24"],
            ],
          },
          { type: "added", old_position: null, new_position: 5, old_text: "", new_text: "Neu.", words: [] },
          // A long passage has no words marked.
          { type: "changed", old_position: 6, new_position: 6, old_text: "Vorher.", new_text: "Nachher.", words: [] },
          { type: "removed", old_position: 7, new_position: null, old_text: "Alt.", new_text: "", words: [] },
        ],
        truncated: false,
      },
    };
    const { container } = show([line(view, { arguments: { old: "a.txt", new: "b.txt" } })], "en");
    expect(screen.getByText("Differences: 1 added, 1 removed, 1 changed")).toBeInTheDocument();
    expect([...container.querySelectorAll("del")].map((node) => node.textContent)).toEqual(["12", "Vorher.", "Alt."]);
    expect([...container.querySelectorAll("ins")].map((node) => node.textContent)).toEqual(["24", "Neu.", "Nachher."]);
    expect(screen.getByText("Passage old –, new 5")).toBeInTheDocument();
  });
});
