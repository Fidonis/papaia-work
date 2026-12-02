import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { setLanguage } from "../api/client";
import { de, type MessageKey } from "./de";
import { en } from "./en";

export type Locale = "de" | "en";

const catalogs: Record<Locale, Record<MessageKey, string>> = { de, en };

export function browserLocale(): Locale {
  return navigator.language?.toLowerCase().startsWith("en") ? "en" : "de";
}

/**
 * The language of the page: work-bff writes it into `<html lang>` from the person's setting
 * (or the browser's language), and changes go through the kit's frame (`/_kit/language`).
 */
export function documentLocale(): Locale {
  const lang = document.documentElement.lang.toLowerCase();
  return lang === "en" || lang.startsWith("en-") ? "en" : "de";
}

export function translate(locale: Locale, key: MessageKey, params?: Record<string, string>): string {
  let text = catalogs[locale][key] ?? de[key] ?? key;
  if (params) {
    for (const [name, value] of Object.entries(params)) text = text.replaceAll(`{${name}}`, value);
  }
  return text;
}

interface I18n {
  locale: Locale;
  /** Follows a change made elsewhere (the event pk:preferences of the kit's frame). */
  setLocale: (locale: Locale) => void;
  t: (key: MessageKey, params?: Record<string, string>) => string;
}

const I18nContext = createContext<I18n | null>(null);

export function I18nProvider({ children, locale: fixed }: { children: ReactNode; locale?: Locale }) {
  const [locale, setLocaleState] = useState<Locale>(fixed ?? documentLocale);

  useEffect(() => setLanguage(locale), [locale]);

  const setLocale = useCallback(
    (next: Locale) => {
      if (fixed) return;
      setLocaleState(next);
      document.documentElement.lang = next;
    },
    [fixed],
  );

  const value = useMemo<I18n>(
    () => ({ locale, setLocale, t: (key, params) => translate(locale, key, params) }),
    [locale, setLocale],
  );
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18n {
  const value = useContext(I18nContext);
  if (!value) throw new Error("useI18n outside I18nProvider");
  return value;
}

export type { MessageKey };
