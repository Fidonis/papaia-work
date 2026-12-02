import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";

import { makeFormats, Moment, Num, TimeZoneProvider } from "@/frame/formats";
import { I18nProvider, translate, type Locale, type MessageKey } from "@/i18n";

function formats(lang: Locale, timeZone = "Europe/Berlin") {
  return makeFormats(lang, timeZone, (key: MessageKey, params?: Record<string, string>) => translate(lang, key, params));
}

describe("the formats of pattern 9", () => {
  it("writes dates and times with the kit's patterns in the installation's time zone", () => {
    const de = formats("de");
    const en = formats("en");
    expect(de.dateTime("2026-03-07T13:05:00Z")).toBe("07.03.2026, 14:05");
    expect(en.dateTime("2026-03-07T13:05:00Z")).toBe("7 Mar 2026, 14:05");
    expect(de.date("2026-07-01T22:30:00Z")).toBe("02.07.2026");
    expect(formats("de", "UTC").date("2026-07-01T22:30:00Z")).toBe("01.07.2026");
    expect(de.time("2026-03-07T13:05:00Z")).toBe("14:05");
    expect(de.dateTime("no time")).toBe("");
    expect(de.dateTime(null)).toBe("");
  });

  it("shows the time of day for today and the date before in lists", () => {
    const de = formats("de");
    const now = new Date("2026-03-07T20:00:00Z");
    expect(de.listDate("2026-03-07T08:00:00Z", now)).toBe("09:00");
    expect(de.listDate("2026-03-06T08:00:00Z", now)).toBe("06.03.2026");
  });

  it("groups numbers and rounds them the kit's way", () => {
    const de = formats("de");
    const en = formats("en");
    expect(de.number(1234567.5, 1)).toBe("1.234.567,5");
    expect(en.number(1234567.5, 1)).toBe("1,234,567.5");
    expect(de.number(2.5)).toBe("3");
    expect(de.decimal(12.5, 2)).toBe("12,5");
    expect(de.decimal(12, 2)).toBe("12");
    expect(de.number(1e-7, 2)).toBe("0,00");
  });

  it("writes shares, sizes and large numbers on an axis", () => {
    const de = formats("de");
    const en = formats("en");
    expect(de.percent(0.125)).toBe("12,5\u00a0%");
    expect(en.percent(0.125)).toBe("12.5%");
    expect(de.percent(0.1, 1, true)).toBe("+10\u00a0%");
    expect(de.percent(0, 1, true)).toBe("0\u00a0%");
    expect(de.size(512)).toBe("512 B");
    expect(de.size(2048)).toBe("2 KB");
    expect(de.size(1.5 * 1024 * 1024)).toBe("1,5 MB");
    expect(de.compact(12000)).toBe("12 Tsd.");
    expect(en.compact(1_500_000)).toBe("1.5M");
    expect(de.compact(12.345)).toBe("12,35");
  });
});

describe("Moment and Num", () => {
  function show(node: ReactNode, lang: Locale = "de") {
    return render(
      <I18nProvider locale={lang}>
        <TimeZoneProvider value="Europe/Berlin">{node}</TimeZoneProvider>
      </I18nProvider>,
    );
  }

  it("marks a time with <time datetime> and the weekday where the kind carries one", () => {
    const { container } = show(
      <p>
        <Moment value="2026-03-07T13:05:00Z" kind="due" />
      </p>,
    );
    const time = container.querySelector("time")!;
    expect(time).toHaveAttribute("datetime", "2026-03-07T14:05:00+01:00");
    expect(container.querySelector("[data-pk-weekday]")).toHaveTextContent("Sa.");
    expect(container.querySelector("p")).toHaveTextContent(/^Sa\., 07\.03\.2026, 14:05$/);
  });

  it("names the whole moment where it shows a part of it", () => {
    const { container } = show(<Moment value="2026-03-07T13:05:00Z" show="date" />, "en");
    expect(container.querySelector("[data-pk-weekday]")).toBeNull();
    const time = container.querySelector("time")!;
    expect(time).toHaveTextContent("7 Mar 2026");
    expect(time).toHaveAttribute("title", "7 Mar 2026, 14:05");
  });

  it("shows nothing for a value that is no time", () => {
    const { container } = show(<Moment value="" />);
    expect(container).toBeEmptyDOMElement();
  });

  it("marks a number with <data value>", () => {
    show(<Num value={1234.5} decimals={2} />);
    const data = screen.getByText("1.234,50");
    expect(data.tagName).toBe("DATA");
    expect(data).toHaveAttribute("value", "1234.5");
  });
});

// Every date, time and number goes through the kit (frame/formats.tsx): no formatting with the
// browser's locale data in the sources. Each exception names its reason.
const ALLOWED: Record<string, string> = {
  "src/lib/person.ts": "Intl.DisplayNames names a language in the profile; no date, time or number",
};

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(ts|tsx)$/.test(name) ? [path] : [];
  });
}

describe("the sources", () => {
  it("format dates, times and numbers only through the kit", () => {
    const root = resolve(process.cwd());
    const found = sources(join(root, "src"))
      .filter((path) => /\bIntl\b|\.toLocale[A-Za-z]*\(/.test(readFileSync(path, "utf-8")))
      .map((path) => relative(root, path).split("\\").join("/"))
      .sort();
    expect(found).toEqual(Object.keys(ALLOWED).sort());
    for (const reason of Object.values(ALLOWED)) expect(reason.length).toBeGreaterThan(20);
  });
});
