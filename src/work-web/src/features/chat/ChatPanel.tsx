// The conversation beside a view (an analysis, the mailbox): the kit's side panel. Its script
// (side-panel.js) opens and closes it, sets its width and keeps both per area on this device;
// closed, the launcher at the end of the split brings it back.

import type { ReactNode } from "react";

import { useMe } from "../../api/queries";
import { SidePanel } from "../../frame/side-panel";
import { useI18n } from "../../i18n";

export function mediaMatches(query: string): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(query).matches;
}

interface Props {
  id: string;
  /** An answer is being written: the launcher of the closed panel says so. */
  busy?: boolean;
  /** The panel's body and foot: ConversationView with `panel`. */
  children: ReactNode;
}

/** The conversation with the partner in the kit's side panel. */
export function ChatSidePanel({ id, busy, children }: Props) {
  const { t } = useI18n();
  const me = useMe();
  const title = t("chat.panel.title", { partner: me.data?.partner_name ?? "papaia" });
  return (
    <SidePanel
      id={id}
      title={title}
      launcherExtra={busy ? <span className="live-dot" aria-hidden /> : null}
    >
      {children}
    </SidePanel>
  );
}
