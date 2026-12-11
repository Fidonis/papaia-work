// The kit's split view and side panel (component side_panel of contract/patterns/): a view with
// a panel beside it, as the kit's macros `split`, `split_main` and `side_panel` write it. The
// kit's side-panel.js (shell input assets.side_panel) opens, closes and resizes the panel and
// keeps its width and closed state per device and area. React writes only the state to start
// from: data-pk-side, aria-expanded, aria-valuenow and the width belong to the script, so no
// prop here ever changes them after the first render.

import { classes } from "@papaia/kit";
import type { HTMLAttributes, ReactNode } from "react";

import { useI18n } from "../i18n";
import { Icon, type SymbolName } from "./Icon";

/** What side-panel.js offers the page (window.pkSidePanel). */
interface SidePanelScript {
  open: (el: Element | null) => void;
  close: (el: Element | null) => void;
  fit: (field: HTMLTextAreaElement) => void;
}

declare global {
  interface Window {
    pkSidePanel?: SidePanelScript;
  }
}

/** From this width the kit shows view and panel side by side; below it one of the two. */
export const SIDE_BY_SIDE = "(min-width: 48rem)";

/** Opens the panel `id` through the kit's script, as its launcher does. */
export function openSidePanel(id: string): void {
  window.pkSidePanel?.open(document.getElementById(id));
}

/** Closes the panel `id` through the kit's script, as its close button does. */
export function closeSidePanel(id: string): void {
  window.pkSidePanel?.close(document.getElementById(id));
}

/** Lets a composer field take the height of its text (the kit's script; nothing without it). */
export function fitField(field: HTMLTextAreaElement | null): void {
  if (field) window.pkSidePanel?.fit(field);
}

interface SplitProps extends HTMLAttributes<HTMLDivElement> {
  /** The place side-panel.js keeps width and closed state under (`pk.side-panel.<area>`). */
  area: string;
}

/** `div.pk-split`: the panel starts open where the screen has room for it (`auto`). */
export function Split({ area, className, children, ...rest }: SplitProps) {
  return (
    <div {...rest} className={className ? `${classes.split} ${className}` : classes.split} data-pk-side="auto" data-pk-area={area}>
      {children}
    </div>
  );
}

/** `div.pk-split-main`: the view; it scrolls on its own. */
export function SplitMain({ className, children, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div {...rest} className={className ? `${classes.splitMain} ${className}` : classes.splitMain}>
      {children}
    </div>
  );
}

interface SidePanelProps {
  id: string;
  title: string;
  symbol?: SymbolName;
  /** The launcher's text; the title if left out. */
  launcher?: string;
  /** Shown in the launcher after its text, e.g. that an answer is being written. */
  launcherExtra?: ReactNode;
  /** Controls in the head between the title and the close button. */
  actions?: ReactNode;
  /** `.pk-side-panel-body` and an optional `.pk-side-panel-foot` (SidePanelBody, SidePanelFoot). */
  children: ReactNode;
}

/** `section.pk-side-panel` with its resize edge and head, followed by the launcher. */
export function SidePanel({
  id,
  title,
  symbol = "messages-square",
  launcher,
  launcherExtra,
  actions,
  children,
}: SidePanelProps) {
  const { t } = useI18n();
  return (
    <>
      <section className={classes.sidePanel} id={id} aria-labelledby={`${id}-title`}>
        <div
          className={classes.sideResize}
          role="separator"
          aria-orientation="vertical"
          tabIndex={0}
          aria-controls={id}
          aria-label={t("sidePanel.resize", { label: title })}
          aria-valuemin={288}
          aria-valuemax={896}
          aria-valuenow={416}
        />
        <header className={classes.sidePanelHead}>
          <h2 className={classes.sidePanelTitle} id={`${id}-title`}>
            <Icon name={symbol} />
            {title}
          </h2>
          {actions ? <div className={classes.sidePanelActions}>{actions}</div> : null}
          <button
            type="button"
            className={classes.btn}
            data-pk-variant="ghost"
            data-pk-size="sm"
            data-pk-icon-only=""
            data-pk-side-close=""
            aria-controls={id}
            aria-label={t("sidePanel.close", { label: title })}
          >
            <Icon name="close" />
          </button>
        </header>
        {children}
      </section>
      <button
        type="button"
        className={`${classes.btn} ${classes.sideLauncher}`}
        data-pk-variant="primary"
        data-pk-side-open=""
        aria-controls={id}
        aria-expanded="false"
      >
        <Icon name={symbol} />
        {launcher ?? title}
        {launcherExtra}
      </button>
    </>
  );
}
