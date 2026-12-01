import {
  IconLayoutSidebarLeftCollapse,
  IconLayoutSidebarLeftExpand,
  IconMenu2,
  IconX,
} from "@tabler/icons-react";
import { useState } from "react";
import { Outlet } from "react-router";

import type { Me } from "../api/types";
import { useI18n } from "../i18n";
import { useStoredWidth } from "./ResizeHandle";
import { Sidebar } from "./Sidebar";
import { UserMenu } from "./UserMenu";

export function Logo() {
  return (
    <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true" className="logo">
      <rect x="1" y="1" width="9" height="9" rx="2" fill="var(--color-primary)" />
      <rect x="12" y="1" width="9" height="9" rx="2" fill="var(--color-accent)" />
      <rect x="1" y="12" width="9" height="9" rx="2" fill="var(--color-primary)" />
      <rect x="12" y="12" width="9" height="9" rx="2" fill="var(--color-primary-text)" />
    </svg>
  );
}

const COLLAPSED_KEY = "work.nav.collapsed";

function rememberedCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSED_KEY) === "1";
  } catch {
    return false; // storage blocked
  }
}

export function Shell({ me }: { me: Me }) {
  const { t } = useI18n();
  const [navOpen, setNavOpen] = useState(false);
  // From tablet width on, the navigation can shrink to a strip of icons; phones use the drawer.
  const [collapsed, setCollapsed] = useState(rememberedCollapsed);
  const navWidth = useStoredWidth("work.size.nav", 264, 200, 440);

  const toggleCollapsed = () => {
    setCollapsed((value) => {
      try {
        localStorage.setItem(COLLAPSED_KEY, value ? "0" : "1");
      } catch {
        // storage blocked: the choice lasts for this page only
      }
      return !value;
    });
  };

  return (
    <div className="shell">
      <a className="skip" href="#main">
        {t("app.skip")}
      </a>
      <header className="topbar">
        <button
          type="button"
          className="icon-btn nav-toggle"
          aria-controls="sidebar"
          aria-expanded={navOpen}
          aria-label={navOpen ? t("nav.close") : t("nav.open")}
          onClick={() => setNavOpen((value) => !value)}
        >
          {navOpen ? <IconX size={20} aria-hidden /> : <IconMenu2 size={20} aria-hidden />}
        </button>
        <button
          type="button"
          className="icon-btn nav-collapse"
          aria-controls="sidebar"
          aria-expanded={!collapsed}
          aria-label={collapsed ? t("nav.expand") : t("nav.collapse")}
          title={collapsed ? t("nav.expand") : t("nav.collapse")}
          onClick={toggleCollapsed}
        >
          {collapsed ? (
            <IconLayoutSidebarLeftExpand size={20} aria-hidden />
          ) : (
            <IconLayoutSidebarLeftCollapse size={20} aria-hidden />
          )}
        </button>
        <div className="brand">
          <Logo />
          <span>{t("app.name")}</span>
          <small>{t("app.area")}</small>
        </div>
        <div className="spacer" />
        <span className="partner-pill hide-narrow" title={t("chat.partnerNote", { partner: me.partner_name })}>
          <span className="avatar partner" aria-hidden>
            {me.partner_name.charAt(0).toLowerCase()}
          </span>
          {me.partner_name}
        </span>
        <UserMenu me={me} />
      </header>
      <div className="shell-body">
        <Sidebar open={navOpen} collapsed={collapsed} size={navWidth} onNavigate={() => setNavOpen(false)} />
        {navOpen ? <div className="scrim" onClick={() => setNavOpen(false)} aria-hidden /> : null}
        <main id="main" className="main" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}
