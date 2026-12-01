import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { setLanguage } from "../api/client";
import type { LocaleChoice } from "../api/types";
import { de, type MessageKey } from "./de";
import { en } from "./en";

export type Locale = "de" | "en";

const catalogs: Record<Locale, Record<MessageKey, string>> = { de, en };
const STORAGE_KEY = "work.locale";

function browserLocale(): Locale {
  return navigator.language?.toLowerCase().startsWith("en") ? "en" : "de";
}

export function initialLocale(): Locale {
  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored === "de" || stored === "en") return stored;
  } catch {
    // storage blocked
  }
  return browserLocale();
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
  setLocale: (locale: Locale) => void;
  /** Applies the stored choice of the person; "auto" follows the browser. */
  applyChoice: (choice: LocaleChoice) => void;
  t: (key: MessageKey, params?: Record<string, string>) => string;
}

const I18nContext = createContext<I18n | null>(null);

export function I18nProvider({ children, locale: fixed }: { children: ReactNode; locale?: Locale }) {
  const [locale, setLocaleState] = useState<Locale>(fixed ?? initialLocale);

  useEffect(() => setLanguage(locale), [locale]);

  const setLocale = useCallback((next: Locale) => {
    setLocaleState(next);
    document.documentElement.lang = next;
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // storage blocked: the choice lasts for this page only
    }
  }, []);

  const applyChoice = useCallback(
    (choice: LocaleChoice) => {
      if (fixed) return;
      if (choice !== "auto") {
        setLocale(choice);
        return;
      }
      try {
        localStorage.removeItem(STORAGE_KEY);
      } catch {
        // storage blocked
      }
      const next = browserLocale();
      setLocaleState(next);
      document.documentElement.lang = next;
    },
    [fixed, setLocale],
  );

  const value = useMemo<I18n>(
    () => ({ locale, setLocale, applyChoice, t: (key, params) => translate(locale, key, params) }),
    [locale, setLocale, applyChoice],
  );
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18n {
  const value = useContext(I18nContext);
  if (!value) throw new Error("useI18n outside I18nProvider");
  return value;
}

export type { MessageKey };
