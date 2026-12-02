// Pieces of the kit's patterns the front end renders inside the frame: the state "not found"
// (pattern 8), the actions menu "Weitere Aktionen", popovers in the same menu and the sign-out
// form of the account menu.
// Their markup is the kit's (components of contract/patterns/); the states, dialogs, toasts,
// tables and lists are in states.tsx, dialog.tsx, toasts.tsx and lists.tsx.

import { useId, useState, type ReactNode } from "react";

import { useMe } from "../api/queries";
import { useI18n } from "../i18n";
import { Button } from "./controls";
import { useFrameTitle } from "./FrameBridge";
import { StatePage, useStateTitle } from "./states";

/** The state "Nicht gefunden oder nicht erlaubt"; its title stands in the frame's h1. */
export function NotFound({ correlationId }: { correlationId?: string | null }) {
  useFrameTitle(useStateTitle()("not_found"));
  return <StatePage kind="not_found" correlationId={correlationId} />;
}

/** The state "Kein Zugang" inside the frame (an area for administrators); its title in the h1. */
export function NoAccessPage({ module }: { module?: string }) {
  useFrameTitle(useStateTitle()("no_access"));
  return <StatePage kind="no_access" module={module} />;
}

export interface MenuItem {
  label: string;
  href: string;
  /** A button in a form that posts with pk_csrf instead of a link. */
  post?: boolean;
  destructive?: boolean;
  /** An action of the page itself (a dialog it opens): a button instead of a link. */
  onSelect?: () => void;
}

/**
 * The kit's actions menu (`details.pk-menu`, component `menu`): links, or buttons in forms with
 * `pk_csrf`, or buttons of the page (`onSelect`). `link` renders a link where the router should
 * open it (the page header).
 */
export function ActionsMenu({
  label,
  items,
  sprite,
  csrfToken = "",
  size,
  open,
  link,
}: {
  label: string;
  items: readonly MenuItem[];
  sprite: string;
  csrfToken?: string;
  size?: "sm";
  open?: boolean;
  link?: (item: MenuItem, className: string) => ReactNode;
}) {
  return (
    <details className="pk-menu" open={open}>
      <summary className="pk-btn" data-pk-variant="ghost" data-pk-icon-only="" data-pk-size={size} aria-label={label}>
        <svg className="pk-icon" aria-hidden="true" focusable="false">
          <use href={`${sprite}#pk-icon-ellipsis`} />
        </svg>
      </summary>
      <ul className="pk-menu-panel">
        {items.map((item) => (
          <li key={`${item.href} ${item.label}`}>
            {item.onSelect ? (
              <button
                type="button"
                className="pk-menu-item"
                data-pk-destructive={item.destructive ? "" : undefined}
                onClick={(event) => {
                  event.currentTarget.closest("details")?.removeAttribute("open");
                  item.onSelect?.();
                }}
              >
                {item.label}
              </button>
            ) : item.post ? (
              <form method="post" action={item.href}>
                <input type="hidden" name="pk_csrf" value={csrfToken} />
                <button type="submit" className="pk-menu-item" data-pk-destructive={item.destructive ? "" : undefined}>
                  {item.label}
                </button>
              </form>
            ) : link ? (
              link(item, "pk-menu-item")
            ) : (
              <a className="pk-menu-item" href={item.href} data-pk-destructive={item.destructive ? "" : undefined}>
                {item.label}
              </a>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

/** Signing out, as the frame's account menu does it: a form with the session's token. */
export function SignOutForm() {
  const { t } = useI18n();
  const me = useMe();
  return (
    <form method="post" action="/auth/logout" className="sign-out">
      <input type="hidden" name="pk_csrf" value={me.data?.csrf_token ?? ""} />
      <Button icon="sign-out" variant="ghost" type="submit">
        {t("menu.logout")}
      </Button>
    </form>
  );
}

/**
 * A popover in the kit's menu (`details.pk-menu`) whose panel holds a small form instead of menu
 * items: the analysis filter and the composer's tools. shell.js closes it on Escape and on a
 * click or focus outside and returns focus to the summary; the same Escape works here without
 * it. The panel exists while open only, so every opening starts afresh; `children` gets `close`
 * for the panel's own buttons.
 */
export function Popover({
  summary,
  label,
  title,
  summaryClass,
  plain = false,
  panelClass,
  panelLabel,
  onOpenChange,
  children,
}: {
  summary: ReactNode;
  /** The summary's name where it shows a symbol or a part of a text only. */
  label?: string;
  title?: string;
  /** Own classes of the summary beside the kit's small ghost button. */
  summaryClass?: string;
  /** A summary of its own look instead of the button (`summaryClass` alone). */
  plain?: boolean;
  /** Own classes of the panel beside `pk-menu-panel` (its width and side). */
  panelClass?: string;
  panelLabel: string;
  onOpenChange?: (open: boolean) => void;
  children: (close: () => void) => ReactNode;
}) {
  const summaryId = useId();
  const [open, setOpen] = useState(false);
  const change = (next: boolean) => {
    setOpen(next);
    onOpenChange?.(next);
  };
  const close = () => {
    change(false);
    document.getElementById(summaryId)?.focus();
  };
  return (
    <details
      className="pk-menu"
      open={open}
      onToggle={(event) => {
        if (event.currentTarget.open !== open) change(event.currentTarget.open);
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape" && open) {
          event.preventDefault();
          close();
        }
      }}
    >
      <summary
        id={summaryId}
        className={plain ? summaryClass : summaryClass ? `pk-btn ${summaryClass}` : "pk-btn"}
        data-pk-variant={plain ? undefined : "ghost"}
        data-pk-size={plain ? undefined : "sm"}
        aria-label={label}
        title={title}
        onClick={(event) => {
          event.preventDefault();
          change(!open);
        }}
      >
        {summary}
      </summary>
      {open ? (
        <div className={panelClass ? `pk-menu-panel ${panelClass}` : "pk-menu-panel"} role="group" aria-label={panelLabel}>
          {children(close)}
        </div>
      ) : null}
    </details>
  );
}
