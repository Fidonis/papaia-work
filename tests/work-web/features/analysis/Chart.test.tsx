import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";

import type { ViewResult, ViewSpec } from "@/api/types";
import { Chart, SERIES_COLOURS, seriesClass } from "@/features/analysis/Chart";
import { I18nProvider } from "@/i18n";

const REGIONS = ["Nord", "Süd", "Ost", "West", "Mitte", "Küste", "Berg", "Insel", "Stadt"];
const VIEW: ViewSpec = { chart: "bar", x: "Monat", measure: "Umsatz", agg: "sum", series: "Region", filters: [] };

function result(series: string[]): ViewResult {
  return {
    categories: ["2026-01", "2026-02"],
    series,
    values: [series.map((_, i) => i + 1), series.map((_, i) => i + 2)],
    totals: [null, null],
    series_totals: series.map(() => null),
    overall: null,
    rows: 2,
    categories_total: 2,
    series_total: series.length,
    kpis: [],
  };
}

function draw(series: string[], chart: ViewSpec["chart"] = "bar", locale: "de" | "en" = "de") {
  return render(
    <I18nProvider locale={locale}>
      <Chart result={result(series)} view={{ ...VIEW, chart }} xType="month" seriesType="text" label="Umsatz" />
    </I18nProvider>,
  );
}

const classesOf = (elements: NodeListOf<Element>) => [...elements].map((el) => el.getAttribute("class"));

describe("Chart", () => {
  it("takes the kit's seven chart colours and draws every later series as other", () => {
    expect(SERIES_COLOURS).toBe(7);
    expect(seriesClass(0)).toBe("series-0");
    expect(seriesClass(6)).toBe("series-6");
    expect(seriesClass(7)).toBe("series-other");
    const { container } = draw(REGIONS);
    const bars = container.querySelectorAll("svg path[class]");
    expect(bars).toHaveLength(2 * REGIONS.length);
    expect(classesOf(bars).slice(0, REGIONS.length)).toEqual([
      "series-0",
      "series-1",
      "series-2",
      "series-3",
      "series-4",
      "series-5",
      "series-6",
      "series-other",
      "series-other",
    ]);
    for (const bar of bars) expect(bar).toHaveAttribute("fill", "var(--series)");
  });

  it("names the first seven series in the legend and then the others", () => {
    const { container } = draw(REGIONS);
    const legend = screen.getByRole("list", { name: "Region" });
    expect(within(legend).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      ...REGIONS.slice(0, 7),
      "Andere",
    ]);
    expect(classesOf(legend.querySelectorAll("i"))).toEqual([
      ...REGIONS.slice(0, 7).map((_, s) => `key series-${s}`),
      "key series-other",
    ]);
    expect(container.querySelectorAll("[style]")).toHaveLength(0);
  });

  it("says Other in English", () => {
    draw(REGIONS, "line", "en");
    expect(screen.getByRole("list", { name: "Region" }).lastElementChild).toHaveTextContent("Other");
  });

  it("keeps a legend of up to seven series to their names, lines and markers included", () => {
    const { container } = draw(REGIONS.slice(0, 3), "line");
    expect(within(screen.getByRole("list", { name: "Region" })).getAllByRole("listitem")).toHaveLength(3);
    const lines = container.querySelectorAll("svg path[stroke='var(--series)']");
    expect(classesOf(lines)).toEqual(["series-0", "series-1", "series-2"]);
    expect(container.querySelectorAll("svg circle[fill='var(--series)']")).toHaveLength(6);
  });

  it("places its tooltip through custom properties, with the series' colours", () => {
    draw(REGIONS.slice(0, 2));
    fireEvent.keyDown(screen.getByRole("group", { name: "Umsatz" }), { key: "ArrowRight" });
    const tooltip = screen.getByRole("status");
    expect(tooltip.style.getPropertyValue("--tip-x")).toMatch(/^\d+(\.\d+)?px$/);
    expect(tooltip.style.getPropertyValue("--tip-y")).toMatch(/^\d+(\.\d+)?px$/);
    expect(classesOf(tooltip.querySelectorAll("i"))).toEqual(["key line series-0", "key line series-1"]);
  });
});
