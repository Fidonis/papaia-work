// The conversation beside a view (an analysis, the mailbox): open on the right, closed down to
// a round button in the bottom right corner. The choice is remembered per area on this device.

import { useCallback, useState, type ReactNode } from "react";

import { useMe } from "../../api/queries";
import { Icon } from "../../frame/Icon";
import { useI18n } from "../../i18n";
import { ResizeHandle, useStoredWidth, type StoredWidth } from "../../layout/ResizeHandle";

const STORAGE_PREFIX = "work.chat.";

export function mediaMatches(query: string): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(query).matches;
}

function remembered(area: string): boolean | null {
  try {
    const value = localStorage.getItem(STORAGE_PREFIX + area);
    return value === "open" ? true : value === "closed" ? false : null;
  } catch {
    return null; // storage blocked
  }
}

/**
 * Whether the conversation of an area is open: the person's last choice on this device, else
 * open where the screen has room for it (`roomQuery`).
 * The setter remembers the choice unless `remember` is false (a pane closed to make room).
 */
export function useChatPanel(area: string, roomQuery: string): [boolean, (open: boolean, remember?: boolean) => void] {
  const [open, setOpen] = useState(() => remembered(area) ?? mediaMatches(roomQuery));
  const set = useCallback(
    (next: boolean, remember = true) => {
      setOpen(next);
      if (!remember) return;
      try {
        localStorage.setItem(STORAGE_PREFIX + area, next ? "open" : "closed");
      } catch {
        // storage blocked: the choice lasts for this page only
      }
    },
    [area],
  );
  return [open, set];
}

/** Steps of an area's conversation: 2rem, from 18rem to 56rem (layout.css: data-chat-w). */
const CHAT_STEP = 32;

/** The width of an area's conversation, set by dragging its left edge, in steps of 2rem. */
export function useChatWidth(area: string, fallback: number): StoredWidth {
  return useStoredWidth(`work.size.chat.${area}`, fallback, 18 * 16, 56 * 16, CHAT_STEP);
}

/** The width as `data-chat-w`, in rem: the stylesheet has a rule for every step. */
export function chatRem(size: StoredWidth): number {
  return size.width / 16;
}

/** The left edge of the conversation panel, which the person drags to resize it. */
export function ChatResizeHandle({ size }: { size: StoredWidth }) {
  const { t } = useI18n();
  return <ResizeHandle edge="left" size={size} label={t("chat.panel.resize")} hint={t("layout.resize.hint")} />;
}

/** The round button that opens the conversation again. */
export function ChatLauncher({ controls, busy, onOpen }: { controls: string; busy?: boolean; onOpen: () => void }) {
  const { t } = useI18n();
  const me = useMe();
  const label = t("chat.panel.open", { partner: me.data?.partner_name ?? "papaia" });
  return (
    <button
      type="button"
      className="chat-launcher"
      aria-controls={controls}
      aria-expanded={false}
      title={label}
      onClick={onOpen}
    >
      <Icon name="messages-square" />
      <span className="sr-only">{label}</span>
      {busy ? <span className="live-dot" aria-hidden /> : null}
    </button>
  );
}

/** Head of the open conversation: its title, optional controls (the model) and closing. */
export function ChatPanelHead({ id, onClose, children }: { id: string; onClose: () => void; children?: ReactNode }) {
  const { t } = useI18n();
  const me = useMe();
  return (
    <header className="chat-panel-head">
      <Icon name="messages-square" size="sm" />
      <h2 id={id} className="ellipsis">
        {t("chat.panel.title", { partner: me.data?.partner_name ?? "papaia" })}
      </h2>
      {children}
      <button
        type="button"
        className="icon-btn sm"
        aria-label={t("chat.panel.close")}
        title={t("chat.panel.close")}
        onClick={onClose}
      >
        <Icon name="close" size="sm" />
      </button>
    </header>
  );
}
