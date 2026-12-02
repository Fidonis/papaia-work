// Pieces of the kit's patterns the front end renders inside the frame: the loading state
// (pattern 7, as work-bff writes it into #work-root), the state "not found" (pattern 8), the
// actions menu "Weitere Aktionen", the dialog of a deletion (pattern 5) and the sign-out form of
// the account menu. Their markup is the kit's (components of contract/patterns/).

import { KIT_VERSION } from "@papaia/kit";
import { IconLogout } from "@tabler/icons-react";
import type { ReactNode } from "react";

import { useFrame, useMe } from "../api/queries";
import { useI18n } from "../i18n";

export const SPRITE = `/_kit/${KIT_VERSION}/icons/sprite.svg`;

/** Pattern 7: the turning symbol next to "Wird geladen …". */
export function Loading() {
  const { t } = useI18n();
  return (
    <div className="pk-loading" data-pk-state="loading" aria-busy="true">
      <svg className="pk-icon" data-pk-spin="" aria-hidden="true" focusable="false">
        <use href={`${SPRITE}#pk-icon-loader`} />
      </svg>
      <p>{t("app.loading")}</p>
    </div>
  );
}

/** The state "Nicht gefunden oder nicht erlaubt"; its title stands in the frame's h1. */
export function NotFound() {
  const frame = useFrame();
  if (!frame.data) return <Loading />;
  const { text, todo } = frame.data.not_found;
  return (
    <div className="pk-state-page">
      <p>{text}</p>
      <p>{todo}</p>
    </div>
  );
}

export interface MenuItem {
  label: string;
  href: string;
  /** A button in a form that posts with pk_csrf instead of a link. */
  post?: boolean;
  destructive?: boolean;
}

/**
 * The kit's actions menu (`details.pk-menu`, component `menu`): links, or buttons in forms with
 * `pk_csrf`. `link` renders a link where the router should open it (the page header).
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
            {item.post ? (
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

/**
 * Pattern 5 for one object deleted for good: the question as heading, what follows, then
 * "Abbrechen", which has the focus, and "Löschen". With `onDelete` the front end deletes instead
 * of the form's post; `failure` stands between the text and the buttons.
 */
export function DestructiveDialog({
  id,
  object,
  csrfToken = "",
  action,
  failure,
  onCancel,
  onDelete,
}: {
  id: string;
  object: string;
  csrfToken?: string;
  action?: string;
  failure?: ReactNode;
  onCancel?: () => void;
  onDelete?: () => void;
}) {
  const { t } = useI18n();
  return (
    <dialog className="pk-dialog" aria-labelledby={`${id}-title`} aria-describedby={`${id}-text`} open>
      <h2 id={`${id}-title`}>{t("dialog.deleteTitle", { object })}</h2>
      <p id={`${id}-text`}>{t("dialog.deleteFinal", { object })}</p>
      {failure}
      <form
        method="post"
        className="pk-dialog-actions"
        action={action}
        onSubmit={(event) => {
          if (!onDelete) return;
          event.preventDefault();
          onDelete();
        }}
      >
        <input type="hidden" name="pk_csrf" value={csrfToken} />
        <button type="button" className="pk-btn" data-pk-variant="secondary" autoFocus onClick={onCancel}>
          {t("dialog.cancel")}
        </button>
        <button type="submit" className="pk-btn" data-pk-variant="danger">
          {t("dialog.delete")}
        </button>
      </form>
    </dialog>
  );
}

/** Signing out, as the frame's account menu does it: a form with the session's token. */
export function SignOutForm() {
  const { t } = useI18n();
  const me = useMe();
  return (
    <form method="post" action="/auth/logout" className="sign-out">
      <input type="hidden" name="pk_csrf" value={me.data?.csrf_token ?? ""} />
      <button type="submit" className="btn ghost">
        <IconLogout size={16} aria-hidden />
        {t("menu.logout")}
      </button>
    </form>
  );
}
