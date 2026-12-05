// Toasts in the kit's markup and live region (contract/patterns/README.md, "Symbols and
// surfaces"; shell.md, zone "toasts"): the frame's `#pk-toasts` holds `div[role=status]` for
// confirmations and `div[role=alert]` for errors; a toast is the tone's symbol, the text in
// `p.pk-message-text` and the close button "Meldung schließen". A confirmation stands at least
// 6 s and longer while the pointer or the focus is inside; an error stays until it is closed.
// The front end closes its own toasts (shell.js closes those work-bff wrote): React owns them.

import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { useI18n } from "../i18n";
import { TONE_SYMBOLS, type Tone } from "./controls";
import { Icon } from "./Icon";

/** How long a confirmation stands at least (`patterns.yaml`, `timing`). */
export const TOAST_MS = 6000;

interface ToastItem {
  id: number;
  tone: Tone;
  text: string;
}

type Show = (tone: Tone, text: string) => void;

const ToastContext = createContext<Show>(() => undefined);

/** Shows a toast in the frame's region: `useToast()("success", t("…"))`. */
export function useToast(): Show {
  return useContext(ToastContext);
}

function stillWanted(element: HTMLElement | null): boolean {
  if (!element) return false;
  if (element.contains(document.activeElement)) return true;
  try {
    return element.matches(":hover");
  } catch {
    return false;
  }
}

/**
 * One toast in the kit's markup; `onClose` takes it away. Without `onClose` it stays (the
 * specimen page, which marks it with the kit's hook `specimen`).
 */
export function Toast({
  tone,
  text,
  onClose,
  specimen,
}: {
  tone: Tone;
  text: string;
  onClose?: () => void;
  specimen?: string;
}) {
  const { t } = useI18n();
  const ref = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  });

  useEffect(() => {
    if (tone === "error" || !closeRef.current) return;
    let timer = 0;
    const later = () => {
      timer = window.setTimeout(() => (stillWanted(ref.current) ? later() : closeRef.current?.()), TOAST_MS);
    };
    later();
    return () => window.clearTimeout(timer);
  }, [tone]);

  return (
    <div ref={ref} className="pk-toast" data-pk-tone={tone} data-pk-specimen={specimen}>
      <Icon name={TONE_SYMBOLS[tone]} />
      <p className="pk-message-text">{text}</p>
      <button
        type="button"
        className="pk-btn"
        data-pk-variant="ghost"
        data-pk-size="sm"
        data-pk-icon-only=""
        data-pk-dismiss=""
        aria-label={t("toast.close")}
        onClick={(event) => {
          if (!onClose) return;
          // The front end takes its toast away itself; shell.js would remove the node under React.
          event.stopPropagation();
          if (ref.current?.contains(document.activeElement)) document.getElementById("pk-main")?.focus();
          onClose();
        }}
      >
        <Icon name="close" />
      </button>
    </div>
  );
}

function region(role: "status" | "alert"): Element | null {
  return document.querySelector(`#pk-toasts [role="${role}"]`);
}

/** The toasts of the front end, in the frame's region; without the region nothing shows. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const next = useRef(0);
  const [regions] = useState(() => ({ status: region("status"), alert: region("alert") }));

  const show = useCallback<Show>((tone, text) => {
    next.current += 1;
    const id = next.current;
    setItems((list) => [...list, { id, tone, text }]);
  }, []);
  const close = useCallback((id: number) => setItems((list) => list.filter((item) => item.id !== id)), []);

  const render = (errors: boolean) =>
    items
      .filter((item) => (item.tone === "error") === errors)
      .map((item) => <Toast key={item.id} tone={item.tone} text={item.text} onClose={() => close(item.id)} />);

  return (
    <ToastContext.Provider value={show}>
      {children}
      {regions.status ? createPortal(render(false), regions.status) : null}
      {regions.alert ? createPortal(render(true), regions.alert) : null}
    </ToastContext.Provider>
  );
}
