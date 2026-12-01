import { IconLogout, IconPlug, IconSettings, IconUserCircle } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { signOut } from "../api/client";
import { useSaveSettings } from "../api/queries";
import type { Me, ThemeChoice } from "../api/types";
import { useI18n, type Locale } from "../i18n";
import { initials } from "../lib/person";

export function UserMenu({ me }: { me: Me }) {
  const { t, locale } = useI18n();
  const save = useSaveSettings();
  const [open, setOpen] = useState(false);
  const theme = me.settings.theme;
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const themes: ThemeChoice[] = ["system", "light", "dark"];
  const locales: Locale[] = ["de", "en"];

  return (
    <div className="user-menu" ref={root}>
      <button
        type="button"
        className="avatar user"
        aria-haspopup="true"
        aria-expanded={open}
        aria-label={`${t("menu.user")}: ${me.name}`}
        onClick={() => setOpen((value) => !value)}
      >
        {initials(me.name)}
      </button>
      {open ? (
        <div className="popover" role="dialog" aria-label={t("menu.user")}>
          <div className="popover-head">
            <b className="ellipsis">{me.name}</b>
            {me.email ? <small className="ellipsis">{me.email}</small> : null}
          </div>
          <fieldset className="segmented">
            <legend>{t("menu.theme")}</legend>
            {themes.map((value) => (
              <label key={value} className={theme === value ? "on" : undefined}>
                <input
                  type="radio"
                  name="theme"
                  value={value}
                  checked={theme === value}
                  onChange={() => void save({ theme: value })}
                />
                {t(`menu.theme.${value}`)}
              </label>
            ))}
          </fieldset>
          <fieldset className="segmented">
            <legend>{t("menu.language")}</legend>
            {locales.map((value) => (
              <label key={value} className={locale === value ? "on" : undefined}>
                <input
                  type="radio"
                  name="locale"
                  value={value}
                  checked={locale === value}
                  onChange={() => void save({ locale: value })}
                />
                {value === "de" ? "Deutsch" : "English"}
              </label>
            ))}
          </fieldset>
          <Link to="/profile" className="btn ghost logout" onClick={() => setOpen(false)}>
            <IconUserCircle size={16} aria-hidden />
            {t("menu.profile")}
          </Link>
          <Link to="/settings" className="btn ghost logout" onClick={() => setOpen(false)}>
            <IconSettings size={16} aria-hidden />
            {t("menu.settings")}
          </Link>
          {me.admin ? (
            <Link to="/verwaltung/werkzeuge" className="btn ghost logout" onClick={() => setOpen(false)}>
              <IconPlug size={16} aria-hidden />
              {t("menu.adminTools")}
            </Link>
          ) : null}
          <button type="button" className="btn ghost logout" onClick={() => void signOut()}>
            <IconLogout size={16} aria-hidden />
            {t("menu.logout")}
          </button>
        </div>
      ) : null}
    </div>
  );
}
