// The rows of the frame's module panel, rendered by the front end (kit shell.md §12). work-bff
// writes the panel with the document; once the first list of conversations arrives, the front
// end owns the children of [data-pk-panel-body] and renders the same markup there, so that a new
// conversation, a new title, a deletion and a new answer show without a new document. The head
// of the panel ("Gespräche", "Alle") stays as work-bff wrote it.

import { panelRowActionsLabel } from "@papaia/kit";
import { Fragment, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { useLocation } from "react-router";

import { useConversations } from "../api/queries";
import type { Frame } from "../api/types";
import { shellState } from "./bridge";
import { useWrittenChildren } from "./own";
import { panelGroups, type PanelGroup } from "./panel";
import { ActionsMenu } from "./parts";

const MINUTE = 60_000;

/** The time, again every minute, so that the day groups follow midnight. */
function useNow(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), MINUTE);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

export function ConversationPanel({ frame }: { frame: Frame }) {
  const [body] = useState(() => document.querySelector<HTMLElement>("[data-pk-panel-body]"));
  const conversations = useConversations();
  const { pathname } = useLocation();
  const now = useNow();
  const items = conversations.data?.items;
  useWrittenChildren(body, items !== undefined);
  if (!body || !items) return null;
  const groups = panelGroups(items, { now, timeZone: frame.time_zone, lang: frame.lang, untitled: frame.untitled });
  // The same row pkShell.update marks for the route (FrameBridge), so both agree.
  const current = shellState(frame, pathname).panelCurrent;
  return createPortal(<PanelRows frame={frame} groups={groups} current={current} />, body);
}

/** The kit's markup of the panel's body: per group `h3#pk-panel-g<n>` and its list of rows. */
export function PanelRows({ frame, groups, current }: { frame: Frame; groups: PanelGroup[]; current: string | null }) {
  return groups.map((group, index) => {
    const id = `pk-panel-g${index + 1}`;
    return (
      <Fragment key={group.period}>
        <h3 id={id} className="pk-nav-group">
          {group.label}
        </h3>
        <ul aria-labelledby={id}>
          {group.rows.map((row) => (
            <li key={row.id} className="pk-panel-row">
              <a href={row.href} aria-current={row.href === current ? "page" : undefined}>
                <span className="pk-label">{row.label}</span>
              </a>
              <ActionsMenu
                label={panelRowActionsLabel(row.label, frame.lang)}
                sprite={frame.sprite}
                size="sm"
                items={[
                  { label: frame.panel.rename, href: `${row.href}/rename` },
                  // Pattern 5: the destructive action leads to the dialog page.
                  { label: frame.panel.delete, href: `${row.href}/delete`, destructive: true },
                ]}
              />
            </li>
          ))}
        </ul>
      </Fragment>
    );
  });
}
