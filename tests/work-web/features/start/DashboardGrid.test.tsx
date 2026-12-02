import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";

import type { Widget } from "@/api/types";
import { DashboardGrid } from "@/features/start/DashboardGrid";
import { WidgetCatalog } from "@/features/start/WidgetCatalog";
import { I18nProvider } from "@/i18n";

const notes: Widget[] = [
  { id: "a", type: "note", title: "Einkauf", x: 0, y: 0, w: 4, h: 2, text: "Angebot Weber" },
  { id: "b", type: "note", title: "", x: 4, y: 0, w: 4, h: 2, text: "" },
];

/** The place start.css reads: custom properties set through the CSSOM, no style attribute in markup. */
function placeOf(element: HTMLElement) {
  const value = (name: string) => element.style.getPropertyValue(name);
  return { col: value("--col"), row: value("--row"), w: value("--w"), h: value("--h") };
}

function setup(editing: boolean, widgets = notes) {
  const handlers = {
    onLayout: vi.fn(),
    onWidgetChange: vi.fn(),
    onRemove: vi.fn(),
    onConfigure: vi.fn(),
  };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <I18nProvider locale="de">
        <MemoryRouter>
          <DashboardGrid widgets={widgets} editing={editing} {...handlers} />
        </MemoryRouter>
      </I18nProvider>
    </QueryClientProvider>,
  );
  return handlers;
}

describe("DashboardGrid", () => {
  it("places widgets on the grid and offers no tools outside editing", () => {
    setup(false);
    const first = screen.getByRole("article", { name: "Einkauf" });
    expect(placeOf(first)).toEqual({ col: "1", row: "1", w: "4", h: "2" });
    expect(placeOf(screen.getByRole("article", { name: "Notiz" }))).toEqual({ col: "5", row: "1", w: "4", h: "2" });
    expect((first.closest(".dash") as HTMLElement).style.getPropertyValue("--dash-rows")).toBe("2");
    expect(screen.getByRole("article", { name: "Notiz" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Einkauf verschieben" })).not.toBeInTheDocument();
    expect(within(first).getByText("Angebot Weber")).toBeInTheDocument();
  });

  it("moves with the arrow keys and resizes with Shift", async () => {
    const { onLayout } = setup(true);
    const grip = screen.getByRole("button", { name: "Einkauf verschieben" });
    grip.focus();
    await userEvent.keyboard("{ArrowDown}");
    const moved = onLayout.mock.calls[0]?.[0] as Widget[];
    expect(moved.find((w) => w.id === "a")).toMatchObject({ x: 0, y: 1 });
    expect(screen.getByText("Einkauf: Spalte 1, Zeile 2")).toBeInTheDocument();

    await userEvent.keyboard("{Shift>}{ArrowRight}{/Shift}");
    const resized = onLayout.mock.calls[1]?.[0] as Widget[];
    // Wider by one column: the neighbour moves down out of the way.
    expect(resized.find((w) => w.id === "a")).toMatchObject({ w: 5, h: 2 });
    expect(resized.find((w) => w.id === "b")).toMatchObject({ x: 4, y: 2 });
  });

  it("does not move a widget off the grid", async () => {
    const { onLayout } = setup(true);
    screen.getByRole("button", { name: "Einkauf verschieben" }).focus();
    await userEvent.keyboard("{ArrowLeft}{ArrowUp}");
    expect(onLayout).not.toHaveBeenCalled();
  });

  it("removes and configures from the head while editing", async () => {
    const { onRemove, onConfigure } = setup(true);
    await userEvent.click(screen.getByRole("button", { name: "Notiz entfernen" }));
    expect(onRemove).toHaveBeenCalledWith("b");
    await userEvent.click(screen.getByRole("button", { name: "Einkauf einstellen" }));
    expect(onConfigure).toHaveBeenCalledWith("a");
  });

  it("saves a note written in place", async () => {
    const { onWidgetChange } = setup(false);
    await userEvent.click(screen.getByRole("button", { name: "Notiz schreiben" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Notiz" }), "Rückruf Kühn{Control>}{Enter}{/Control}");
    expect(onWidgetChange).toHaveBeenCalledWith("b", { text: "Rückruf Kühn" });
  });
});

describe("WidgetCatalog", () => {
  function catalog(mail: boolean, full = false) {
    const onAdd = vi.fn();
    const onClose = vi.fn();
    render(
      <I18nProvider locale="de">
        <WidgetCatalog mail={mail} full={full} onAdd={onAdd} onClose={onClose} />
      </I18nProvider>,
    );
    return { onAdd, onClose };
  }

  it("offers the mail widget only while the mail module is on", async () => {
    const { onAdd } = catalog(false);
    expect(screen.getByRole("dialog", { name: "Widget hinzufügen" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Hinzufügen: Post" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Hinzufügen: Notiz" }));
    expect(onAdd).toHaveBeenCalledWith("note");
  });

  it("closes with Escape and refuses more widgets when full", async () => {
    const { onAdd, onClose } = catalog(true, true);
    expect(screen.getByRole("button", { name: "Hinzufügen: Post" })).toBeDisabled();
    await userEvent.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalled();
    expect(onAdd).not.toHaveBeenCalled();
  });
});
