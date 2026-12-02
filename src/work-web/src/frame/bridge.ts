// The bridge between the front end and the kit's frame around every page.
//
// work-bff writes the frame of the page that loads: title, navigation, the panel of
// conversations, the header actions. After that the router changes pages without a new document,
// and the frame follows through the kit's shell.js: window.pkShell.update() sets the h1 and the
// document title, the current navigation row and panel row, moves the focus to the h1 and
// announces the title. The route table comes from work-bff (GET /api/v1/frame), so both sides
// match a path the same way (`{name}` is one path segment) and say the same.

import type { Frame, FramePage } from "../api/types";

/** What `pkShell.update` takes (kit shell.md §9). */
export interface ShellState {
  title?: string;
  navCurrent?: string;
  /** The href of the current row of the panel; null: none. */
  panelCurrent?: string | null;
  /** False: the focus stays where it is (a title that arrives with the data). */
  focus?: boolean;
}

interface PkShell {
  update(state: ShellState): void;
  closeDrawer(options?: { focus?: boolean }): boolean;
}

declare global {
  interface Window {
    /** Set by the kit's shell.js (deferred, so before the front end's module script runs). */
    pkShell?: PkShell;
  }
}

export interface FoundPage {
  page: FramePage;
  /** The path parameters as they stand in the path (still percent-encoded). */
  params: Record<string, string>;
}

const PARAM = /^\{([a-z_]+)\}$/;

/** The page of the route table that `pathname` is, as work-bff's `frame/pages.py` matches it. */
export function findPage(pages: readonly FramePage[], pathname: string): FoundPage | null {
  const parts = pathname.split("/");
  for (const page of pages) {
    const pattern = page.path.split("/");
    if (pattern.length !== parts.length) continue;
    const params: Record<string, string> = {};
    const matches = pattern.every((segment, index) => {
      const part = parts[index] ?? "";
      const name = PARAM.exec(segment)?.[1];
      if (name === undefined) return segment === part;
      params[name] = part;
      return part !== "";
    });
    if (matches) return { page, params };
  }
  return null;
}

/** A link of the route table with the page's parameters filled in. */
export function fillHref(template: string, params: Record<string, string>): string {
  return template.replace(/\{([a-z_]+)\}/g, (_, name: string) => params[name] ?? "");
}

/**
 * Title, navigation row and panel row of a path: the page's title (or the title from the data,
 * such as a conversation's), its navigation row (a path that names no row marks none) and the
 * conversation it shows; for a path that is no page the title of the state "not found".
 */
export function shellState(
  frame: Frame,
  pathname: string,
  dataTitle?: string,
): Required<Omit<ShellState, "focus">> {
  const found = findPage(frame.pages, pathname);
  if (!found) return { title: frame.not_found.title, navCurrent: pathname, panelCurrent: null };
  const { page, params } = found;
  return {
    title: dataTitle || page.title,
    navCurrent: page.nav ?? pathname,
    panelCurrent: page.panel_param ? `/c/${params[page.panel_param] ?? ""}` : null,
  };
}

/** Tells the kit's frame about a change; nothing happens where shell.js is missing. */
export function updateShell(state: ShellState): void {
  window.pkShell?.update(state);
}

/**
 * The navigation state of a change the person made (a new conversation, a new title, a
 * deletion): the bridge says `announce` in the frame's status region once the router has opened
 * the next page. Changes the person did not make (a title the partner gives, a new answer,
 * another tab) are never announced.
 */
export interface Announced {
  announce: string;
}

export function announced(text: string): Announced {
  return { announce: text };
}

/** The announcement a navigation carries, if any. */
export function announcementOf(state: unknown): string | null {
  if (typeof state !== "object" || state === null) return null;
  const text = (state as Partial<Announced>).announce;
  return typeof text === "string" && text ? text : null;
}

/** The session's form token as work-bff wrote it into the frame's forms. */
export function frameCsrfToken(): string {
  return document.querySelector<HTMLInputElement>('form input[name="pk_csrf"]')?.value ?? "";
}

/** Says `text` in the frame's status region (`#pk-toasts [role=status]`). */
export function announce(text: string): void {
  const status = document.querySelector('#pk-toasts [role="status"]');
  if (status) status.textContent = text;
}

/**
 * The address a click on a link in the frame's navigation or panel goes to, when the router can
 * show it: a plain click (main button, no modifier, no other target, no download) on a link of
 * this origin to a page of the route table. Anything else (the switcher, the brand, the footer,
 * the account menu, another module) stays with the browser.
 */
export function takenOver(event: MouseEvent, pages: readonly FramePage[]): string | null {
  if (event.defaultPrevented || event.button !== 0) return null;
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null;
  const target = event.target;
  if (!(target instanceof Element)) return null;
  const link = target.closest("a[href]");
  if (!(link instanceof HTMLAnchorElement)) return null;
  if (!link.closest('[data-pk-zone="nav"], [data-pk-zone="panel"]')) return null;
  if ((link.target && link.target !== "_self") || link.hasAttribute("download")) return null;
  const url = new URL(link.href, window.location.href);
  if (url.origin !== window.location.origin || !findPage(pages, url.pathname)) return null;
  return url.pathname + url.search + url.hash;
}
