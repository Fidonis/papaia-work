// The kit's fixed texts in the front end's message files: tests/fixtures/kit-texts.json names
// the source of each copy (tests/work-bff/test_kit_texts.py compares it with the kit); here the
// message files are compared with it.

import { translate, type MessageKey } from "@/i18n";

import { fixture } from "./markup";

interface KitText {
  kit: string;
  de: string;
  en: string;
}

const TEXTS = (JSON.parse(fixture("kit-texts.json")) as { texts: Record<string, KitText> }).texts;

// translate() fills placeholders; given each placeholder back, it returns the text as written.
function written(locale: "de" | "en", key: string): string {
  const raw = locale === "de" ? TEXTS[key]!.de : TEXTS[key]!.en;
  const params = Object.fromEntries([...raw.matchAll(/\{(\w+)\}/g)].map(([, name]) => [name!, `{${name}}`]));
  return translate(locale, key as MessageKey, params);
}

describe("the kit's fixed texts", () => {
  it("lists the copies of the patterns, states and the reference", () => {
    expect(Object.keys(TEXTS).length).toBeGreaterThan(30);
    expect(TEXTS["state.notFound.title"]?.kit).toBe("states:not_found.title");
  });

  it.each(Object.keys(TEXTS))("%s is the kit's text in both languages", (key) => {
    expect(written("de", key)).toBe(TEXTS[key]!.de);
    expect(written("en", key)).toBe(TEXTS[key]!.en);
  });
});
