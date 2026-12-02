// Pieces of the kit's patterns the front end renders inside the frame: the loading state
// (pattern 7, as work-bff writes it into #work-root), the state "not found" (pattern 8) and the
// sign-out form of the account menu.

import { KIT_VERSION } from "@papaia/kit";
import { IconLogout } from "@tabler/icons-react";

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
