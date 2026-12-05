// The front end inside the kit's frame (bridge.ts): keeps the frame in step with the router,
// lets the router open the links of the frame's navigation and panel, renders the rows of the
// module panel (ConversationPanel.tsx), the header actions and the way back of `?from=`
// (breadcrumb.ts) of pages the router opened, confirms the person's own changes with a toast
// (toasts.tsx), and follows a change of language made in another module.

import { useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation, useNavigate } from "react-router";

import { keys, useFrame, useMe } from "../api/queries";
import type { Frame } from "../api/types";
import { browserLocale, useI18n } from "../i18n";
import { announcementOf, fillHref, findPage, shellState, takenOver, updateShell } from "./bridge";
import { frameCatalog, returnCrumb, showCrumb } from "./breadcrumb";
import { ConversationPanel } from "./ConversationPanel";
import { ActionsMenu, type MenuItem } from "./parts";
import { useToast } from "./toasts";

interface DataTitle {
  path: string;
  title: string;
}

const TitleContext = createContext<(value: DataTitle) => void>(() => undefined);

/**
 * A page whose title comes with its data (a conversation, an analysis, a server) names it here;
 * the frame's h1 and the document title follow, without moving the focus.
 */
export function useFrameTitle(title: string | undefined): void {
  const set = useContext(TitleContext);
  const { pathname } = useLocation();
  useEffect(() => {
    if (title) set({ path: pathname, title });
  }, [set, pathname, title]);
}

export function FrameBridge({ children }: { children: ReactNode }) {
  const { pathname, search, state: navigation } = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { setLocale } = useI18n();
  const frame = useFrame();
  const toast = useToast();
  const [dataTitle, setDataTitle] = useState<DataTitle | null>(null);
  // The page work-bff wrote the document for; its frame is already right.
  const [documentPath] = useState(pathname);
  const [documentSearch] = useState(search);
  const shown = useRef<{ path: string; title: string } | null>(null);
  const catalog = useMemo(() => frameCatalog(frame.data?.catalog), [frame.data]);

  // "Zurück zu <module>" of `?from=`: work-bff wrote it into the first document; once the router
  // opened another address the front end owns the breadcrumb.
  const lang = frame.data?.lang;
  useEffect(() => {
    if (!lang || (pathname === documentPath && search === documentSearch)) return;
    showCrumb(returnCrumb(catalog, search, lang), lang);
  }, [catalog, lang, pathname, search, documentPath, documentSearch]);

  useEffect(() => {
    const data = frame.data;
    if (!data) return;
    const title = dataTitle?.path === pathname ? dataTitle.title : undefined;
    const state = shellState(data, pathname, title);
    const before = shown.current;
    shown.current = { path: pathname, title: state.title };
    if (before === null && pathname === documentPath) {
      // Only a title from the data changes the frame of the first page; the focus stays.
      if (title) updateShell({ title: state.title, focus: false });
    } else if (before === null || before.path !== pathname) {
      // A dialog of pattern 5 keeps the focus on its safe button ("Abbrechen").
      const dialog = Boolean(findPage(data.pages, pathname)?.page.dialog);
      updateShell({ ...state, focus: !dialog });
      // A confirmation of the person's own change, after the page's title that pkShell.update says.
      const said = announcementOf(navigation);
      if (said) toast("success", said);
    } else if (before.title !== state.title) {
      updateShell({ title: state.title, focus: false });
    }
  }, [frame.data, pathname, navigation, dataTitle, documentPath, toast]);

  // The links of the frame's navigation and panel open in the router, without a new document.
  const pages = frame.data?.pages;
  useEffect(() => {
    const sidebar = document.getElementById("pk-sidebar");
    if (!sidebar || !pages) return;
    const onClick = (event: MouseEvent) => {
      const to = takenOver(event, pages);
      if (to === null) return;
      event.preventDefault();
      (event.target as Element).closest("details")?.removeAttribute("open");
      window.pkShell?.closeDrawer({ focus: false });
      void navigate(to);
    };
    sidebar.addEventListener("click", onClick);
    return () => sidebar.removeEventListener("click", onClick);
  }, [pages, navigate]);

  // Another module changed the person's language or appearance (theme-sync.js reads it from
  // the cookie pk_ui): the texts follow, the frame's route table comes again in that language.
  useEffect(() => {
    const onPreferences = (event: Event) => {
      const locale = (event as CustomEvent<{ locale?: string }>).detail?.locale;
      setLocale(locale === "de" || locale === "en" ? locale : browserLocale());
      void queryClient.invalidateQueries({ queryKey: keys.me });
    };
    window.addEventListener("pk:preferences", onPreferences);
    return () => window.removeEventListener("pk:preferences", onPreferences);
  }, [setLocale, queryClient]);

  return (
    <TitleContext.Provider value={setDataTitle}>
      {children}
      {frame.data ? <HeaderActions frame={frame.data} owned={pathname !== documentPath} /> : null}
      {frame.data ? <ConversationPanel frame={frame.data} /> : null}
    </TitleContext.Provider>
  );
}

/**
 * The page header's primary action and "Weitere Aktionen" with the kit's markup. work-bff wrote
 * those of the first page; once the router opened another page, the front end owns `.pk-actions`
 * and renders the current page's actions there.
 */
function HeaderActions({ frame, owned }: { frame: Frame; owned: boolean }) {
  const { pathname } = useLocation();
  const [container] = useState(() => document.querySelector<HTMLElement>(".pk-page-header .pk-actions"));
  const [host] = useState(() => {
    const element = document.createElement("div");
    element.className = "work-actions";
    return element;
  });

  useLayoutEffect(() => {
    if (owned && container && host.parentNode !== container) container.replaceChildren(host);
  }, [owned, container, host]);

  if (!container) return null;
  return createPortal(<Actions key={pathname} frame={frame} pathname={pathname} />, host);
}

function ActionLink({ frame, action, className, variant }: {
  frame: Frame;
  action: MenuItem;
  className: string;
  variant?: string;
}) {
  const destructive = action.destructive ? "" : undefined;
  // A page of the route table opens in the router; anything else (a download) in the browser.
  if (findPage(frame.pages, action.href.split("?")[0] ?? "")) {
    return (
      <Link className={className} data-pk-variant={variant} data-pk-destructive={destructive} to={action.href}>
        {action.label}
      </Link>
    );
  }
  return (
    <a className={className} data-pk-variant={variant} data-pk-destructive={destructive} href={action.href}>
      {action.label}
    </a>
  );
}

function Actions({ frame, pathname }: { frame: Frame; pathname: string }) {
  const me = useMe();
  const found = findPage(frame.pages, pathname);
  if (!found) return null;
  const { page, params } = found;
  const filled = (action: MenuItem): MenuItem => ({ ...action, href: fillHref(action.href, params) });
  return (
    <>
      {page.primary_action ? (
        <ActionLink frame={frame} action={filled(page.primary_action)} className="pk-btn" variant="primary" />
      ) : null}
      {page.more_actions.length ? (
        <ActionsMenu
          label={frame.more_label}
          sprite={frame.sprite}
          csrfToken={me.data?.csrf_token ?? ""}
          items={page.more_actions.map(filled)}
          link={(item, className) => <ActionLink frame={frame} action={item} className={className} />}
        />
      ) : null}
    </>
  );
}
