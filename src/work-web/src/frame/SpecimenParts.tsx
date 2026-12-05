// The specimen page /_kit/specimen (papaia-kit contract/specimen.md). work-bff writes the kit's
// reference content with its hooks (specimen_body) and exactly the kit's panel. Where the
// workplace has components of its own for a part, the front end renders them there, under the
// same hook, so that the kit's browser check reads the workplace's components:
//
// - into the element of the hook: the actions menu, the list, the badges, the alerts and the
//   dialog of a deletion;
// - into the paragraph around the hook: date and time, the number;
// - the whole section where the hook marks the component itself: the toasts ("Meldungen") and
//   the states ("Zustände"), with the section's heading and the undo toast as the kit wrote
//   them (the workplace has no undo yet).
//
// The other parts stay the kit's: buttons and fields (the kit's markup, no component of the
// workplace sets them apart), text, layout, cards, tiles, the count, the description list, the
// discard dialog, the confirming dialog and the welcome. The front end renders this tree at once
// while the page loads (src/mount.tsx).

import { useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { useI18n } from "../i18n";
import { frameCsrfToken } from "./bridge";
import { Badge, Notice, type Tone } from "./controls";
import { DestructiveDialog } from "./dialog";
import { Moment, useFormats } from "./formats";
import { SPRITE } from "./Icon";
import { List, ListRow } from "./lists";
import { useWrittenChildren } from "./own";
import { ActionsMenu } from "./parts";
import { EmptyState, ErrorMessage, Loading, Skeleton } from "./states";
import { Toast } from "./toasts";

export const SPECIMEN_PATH = "/_kit/specimen";

/** The hooks whose elements the front end renders. */
export const SPECIMEN_PARTS = [
  "menu-open",
  "dialog-destructive",
  "list",
  "badges",
  "datetime",
  "number",
  "toast-success",
  "toast-info",
  "toast-warning",
  "toast-error",
  "alerts",
  "empty",
  "loading",
  "skeleton",
  "error",
] as const;

type Hook = (typeof SPECIMEN_PARTS)[number];

function hooked(hook: string): Element | null {
  return document.querySelector(`#pk-main [data-pk-specimen="${hook}"]`);
}

/** Renders into the element of the hook (`around`: into the element around it). */
function Part({ hook, around = false, children }: { hook: Hook; around?: boolean; children: ReactNode }) {
  const [target] = useState(() => (around ? (hooked(hook)?.parentElement ?? null) : hooked(hook)));
  useWrittenChildren(target, true);
  return target ? createPortal(children, target) : null;
}

/** The section around the hook, its heading kept as the kit wrote it. */
function Section({ hook, children }: { hook: Hook; children: ReactNode }) {
  const [section] = useState(() => hooked(hook)?.closest("section") ?? null);
  const [heading] = useState(() => {
    const h2 = section?.querySelector(":scope > h2");
    return h2 ? { id: h2.id, className: h2.getAttribute("class") ?? undefined, text: h2.textContent ?? "" } : null;
  });
  useWrittenChildren(section, true);
  if (!section) return null;
  return createPortal(
    <>
      {heading ? (
        <h2 id={heading.id} className={heading.className}>
          {heading.text}
        </h2>
      ) : null}
      {children}
    </>,
    section,
  );
}

/** A part of the kit's content inside a section the front end renders, unchanged. */
function KitPart({ hook }: { hook: string }) {
  const [html] = useState(() => hooked(hook)?.innerHTML ?? null);
  return html === null ? null : <div data-pk-specimen={hook} dangerouslySetInnerHTML={{ __html: html }} />;
}

const MOMENT = "2026-03-07T13:05:00Z";

export function SpecimenParts() {
  const { t } = useI18n();
  const formats = useFormats();
  // The specimen's forms post nowhere; they carry the token of the frame's forms.
  const [csrfToken] = useState(frameCsrfToken);
  const messages: [Tone, string][] = [
    ["success", t("specimen.saved")],
    ["info", t("specimen.updated")],
    ["warning", t("state.loadingSlow")],
    ["error", t("state.loadingFailed")],
  ];
  return (
    <>
      <Part hook="datetime" around>
        <Moment value={MOMENT} kind="due" data-pk-specimen="datetime" />
      </Part>
      <Part hook="number" around>
        <data className="pk-num" value="1234567.5" data-pk-specimen="number">
          {formats.number(1234567.5, 1)}
        </data>
      </Part>
      <Part hook="list">
        <List label={t("specimen.list")}>
          <ListRow
            linked
            symbol="chat"
            primary={
              <a className="pk-list-link" href={SPECIMEN_PATH}>
                {t("specimen.object")}
              </a>
            }
            meta={formats.dateTime(MOMENT)}
          />
          <ListRow symbol="file-spreadsheet" primary={t("specimen.analysis")} trail={t("admin.state.approved")} />
        </List>
      </Part>
      <Part hook="badges">
        <Badge>{t("tools.external")}</Badge> <Badge tone="error" icon="circle-x">
          {t("tools.state.error")}
        </Badge>{" "}
        <Badge tone="success">{t("admin.state.approved")}</Badge>
      </Part>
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
      <Section hook="toast-success">
        {messages.map(([tone, text]) => (
          <Toast key={tone} tone={tone} text={text} specimen={`toast-${tone}`} />
        ))}
        <KitPart hook="toast-undo" />
        {/* The alerts in the kit's order: info first. */}
        <div className="pk-stack" data-pk-gap="sm" data-pk-specimen="alerts">
          {[messages[1]!, messages[0]!, messages[2]!, messages[3]!].map(([tone, text]) => (
            <Notice key={tone} tone={tone}>
              {text}
            </Notice>
          ))}
        </div>
      </Section>
      <Section hook="empty">
        <EmptyState specimen="empty">{t("nav.empty")}</EmptyState>
        <Loading delay={0} still specimen="loading" />
        <div data-pk-specimen="skeleton">
          <Skeleton lines={2} card />
        </div>
        <ErrorMessage failure={{ code: "PK-UPSTREAM-001", correlationId: "PK-SPECIMEN-0001" }} specimen="error" />
      </Section>
      <Part hook="dialog-destructive">
        <DestructiveDialog id="work-sp-delete" object={t("specimen.object")} csrfToken={csrfToken} action={SPECIMEN_PATH} />
      </Part>
    </>
  );
}
