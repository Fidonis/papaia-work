import type { Localized } from "../../api/types";
import type { Locale } from "../../i18n";

/** The text in the person's language, else in the other one. */
export function localized(texts: Localized, locale: Locale): string {
  return texts[locale] || texts.de || texts.en || "";
}
