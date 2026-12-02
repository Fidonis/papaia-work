import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState, type ReactNode } from "react";

import { HeadCell, List, ListRow, pageOf, Pager, TableScroll, useSorting } from "@/frame/lists";
import { ActionsMenu, Popover } from "@/frame/parts";
import { I18nProvider } from "@/i18n";

const ROWS = Array.from({ length: 120 }, (_, i) => `Zeile ${i + 1}`);

function Table() {
  const { sorting, sortBy } = useSorting<"name">({ key: "name", direction: "ascending" });
  const [page, setPage] = useState(0);
  const rows = sorting.direction === "ascending" ? ROWS : [...ROWS].reverse();
  return (
    <>
      <TableScroll label="Zeilen">
        <table className="pk-table">
          <thead>
            <tr>
              <HeadCell sort={sorting.direction} sortLabel="Nach Name sortieren" onSort={() => sortBy("name")}>
                Name
              </HeadCell>
              <HeadCell numeric>Betrag</HeadCell>
            </tr>
          </thead>
          <tbody>
            {pageOf(rows, page).map((row) => (
              <tr key={row}>
                <td>{row}</td>
                <td className="pk-num">1</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableScroll>
      <Pager page={page} total={rows.length} onPage={setPage} />
    </>
  );
}

function show(node: ReactNode) {
  return render(<I18nProvider locale="de">{node}</I18nProvider>);
}

describe("tables (pattern 1)", () => {
  it("sort by a header button with aria-sort and show 50 rows a page with the range", async () => {
    show(<Table />);
    expect(screen.getByRole("region", { name: "Zeilen" })).toHaveAttribute("tabindex", "0");
    const header = screen.getAllByRole("columnheader")[0]!;
    expect(header).toHaveAttribute("aria-sort", "ascending");
    expect(screen.getAllByRole("columnheader")[1]).toHaveClass("pk-num");
    expect(screen.getAllByRole("row")).toHaveLength(51);
    const pager = screen.getByRole("navigation", { name: "Seiten" });
    expect(within(pager).getByText("1–50 von 120")).toBeInTheDocument();
    expect(within(pager).getByRole("button", { name: "Vorherige Seite" })).toBeDisabled();
    await userEvent.click(within(pager).getByRole("button", { name: "Nächste Seite" }));
    await userEvent.click(within(pager).getByRole("button", { name: "Nächste Seite" }));
    expect(within(pager).getByText("101–120 von 120")).toBeInTheDocument();
    expect(within(pager).getByRole("button", { name: "Nächste Seite" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Nach Name sortieren" }));
    expect(header).toHaveAttribute("aria-sort", "descending");
  });

  it("show no pager while everything fits on one page", () => {
    const { container } = show(<Pager page={0} total={50} onPage={() => undefined} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("lists", () => {
  it("are rows with symbol, primary and meta line and one action at the end", () => {
    show(
      <List label="Gespräche" density="compact">
        <ListRow
          linked
          symbol="chat"
          primary={
            <a className="pk-list-link" href="/c/1">
              Angebot
            </a>
          }
          meta="gestern"
          trail={<button type="button">Öffnen</button>}
        />
      </List>,
    );
    const list = screen.getByRole("list", { name: "Gespräche" });
    expect(list).toHaveAttribute("data-pk-density", "compact");
    const row = within(list).getByRole("listitem");
    expect(row).toHaveAttribute("data-pk-linked");
    expect(row.querySelector(".pk-list-meta")).toHaveTextContent("gestern");
    expect(row.querySelector(".pk-list-trail")).toContainElement(screen.getByRole("button", { name: "Öffnen" }));
  });
});

describe("menus", () => {
  it("offer the page's own actions as buttons that close the menu", async () => {
    const onSelect = vi.fn();
    show(
      <ActionsMenu
        label="Weitere Aktionen für Post"
        sprite="/sprite.svg"
        items={[{ label: "Entfernen", href: "", destructive: true, onSelect }]}
      />,
    );
    const details = document.querySelector("details.pk-menu")!;
    await userEvent.click(screen.getByLabelText("Weitere Aktionen für Post"));
    expect(details).toHaveAttribute("open");
    const item = screen.getByRole("button", { name: "Entfernen" });
    expect(item).toHaveClass("pk-menu-item");
    expect(item).toHaveAttribute("data-pk-destructive");
    await userEvent.click(item);
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(details).not.toHaveAttribute("open");
  });

  it("hold a small form as a popover that Escape closes, focus back on its summary", async () => {
    const onApply = vi.fn();
    show(
      <Popover summary="Filter hinzufügen" panelLabel="Filter hinzufügen">
        {(close) => (
          <button
            type="button"
            onClick={() => {
              onApply();
              close();
            }}
          >
            Anwenden
          </button>
        )}
      </Popover>,
    );
    const summary = screen.getByText("Filter hinzufügen");
    expect(summary.tagName).toBe("SUMMARY");
    expect(summary).toHaveClass("pk-btn");
    expect(screen.queryByRole("group", { name: "Filter hinzufügen" })).toBeNull();
    await userEvent.click(summary);
    const panel = screen.getByRole("group", { name: "Filter hinzufügen" });
    expect(panel).toHaveClass("pk-menu-panel");
    screen.getByRole("button", { name: "Anwenden" }).focus();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("group", { name: "Filter hinzufügen" })).toBeNull();
    expect(summary).toHaveFocus();
    await userEvent.click(summary);
    await userEvent.click(screen.getByRole("button", { name: "Anwenden" }));
    expect(onApply).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("group", { name: "Filter hinzufügen" })).toBeNull();
  });
});
