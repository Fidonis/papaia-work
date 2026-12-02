// The specimen page /_kit/specimen (papaia-kit contract/specimen.md). work-bff writes the kit's
// reference content with its hooks (specimen_body) and exactly the kit's panel. Where the
// workplace has components of its own for a section, the front end renders them into that
// section, under the same hook, so that the kit's browser check reads the workplace's
// components: the actions menu (page header, panel rows) and the dialog of a deletion
// (/c/{id}/delete). The other sections stay the kit's until the workplace has components for
// them. The front end renders this tree at once while the page loads (src/main.tsx).

import { useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { useI18n } from "../i18n";
import { frameCsrfToken } from "./bridge";
import { SPRITE } from "./Icon";
import { useWrittenChildren } from "./own";
import { ActionsMenu, DestructiveDialog } from "./parts";

export const SPECIMEN_PATH = "/_kit/specimen";

/** The hooks of the sections the front end renders. */
export const SPECIMEN_PARTS = ["menu-open", "dialog-destructive"] as const;

function Part({ hook, children }: { hook: (typeof SPECIMEN_PARTS)[number]; children: ReactNode }) {
  const [section] = useState(() => document.querySelector(`#pk-main [data-pk-specimen="${hook}"]`));
  useWrittenChildren(section, true);
  return section ? createPortal(children, section) : null;
}

export function SpecimenParts() {
  const { t } = useI18n();
  // The specimen's forms post nowhere; they carry the token of the frame's forms.
  const [csrfToken] = useState(frameCsrfToken);
  return (
    <>
      <Part hook="menu-open">
        <ActionsMenu
          open
          label={t("specimen.menu")}
          sprite={SPRITE}
          csrfToken={csrfToken}
          items={[
            { label: t("specimen.export"), href: SPECIMEN_PATH },
            { label: t("dialog.delete"), href: SPECIMEN_PATH, post: true, destructive: true },
          ]}
        />
      </Part>
      <Part hook="dialog-destructive">
        <DestructiveDialog id="work-sp-delete" object={t("specimen.object")} csrfToken={csrfToken} action={SPECIMEN_PATH} />
      </Part>
    </>
  );
}
