// Dialogs in the kit's markup (`dialog.pk-dialog`, patterns 2 and 5): the question as heading,
// one sentence on what follows, then the buttons in `.pk-dialog-actions`, the safe one first
// with the focus. A dialog over a page opens modal; Escape cancels it, and the focus returns to
// where it was. A page that is itself a dialog (`/c/{id}/delete`) and the specimen page show it
// in place, open.

import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { useI18n } from "../i18n";

/**
 * Marks the safe button: the browser focuses it when the dialog opens (`autofocus`, which React
 * itself only turns into a focus() call), so that the Enter key does nothing harmful.
 */
export function autofocus(element: HTMLElement | null): void {
  element?.setAttribute("autofocus", "");
}

function openModal(dialog: HTMLDialogElement): void {
  if (dialog.open) return;
  try {
    dialog.showModal();
  } catch {
    // A browser without modal dialogs shows it in place.
    dialog.setAttribute("open", "");
  }
}

export interface DialogProps {
  id: string;
  title: string;
  /** The sentence below the heading (`aria-describedby`); a dialog of a form may have none. */
  text?: ReactNode;
  /** Modal over the page (default), or shown in place (a page that is a dialog, the specimen). */
  modal?: boolean;
  /** Escape, a click beside the dialog, or the safe button. */
  onCancel?: () => void;
  /** The actions (`.pk-dialog-actions`) and what stands between text and actions. */
  children: ReactNode;
}

const FOCUSABLE = "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])";

/** A click on the backdrop of a modal dialog reaches the dialog itself, outside its box. */
function beside(dialog: HTMLDialogElement, event: { clientX: number; clientY: number }): boolean {
  const box = dialog.getBoundingClientRect();
  if (box.width === 0 && box.height === 0) return false;
  return event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom;
}

export function Dialog({ id, title, text, modal = true, onCancel, children }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  // The control that opened the dialog, read before the dialog's button takes the focus.
  const [before] = useState(() => (document.activeElement instanceof HTMLElement ? document.activeElement : null));

  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!modal || !dialog) return;
    openModal(dialog);
    // The safe button where there is one, the first control otherwise.
    (dialog.querySelector<HTMLElement>("[autofocus]") ?? dialog.querySelector<HTMLElement>(FOCUSABLE))?.focus();
    return () => {
      if (dialog.open) {
        if (typeof dialog.close === "function") dialog.close();
        else dialog.removeAttribute("open");
      }
      // Back to the control that opened the dialog, where it is still on the page.
      if (before?.isConnected) before.focus();
    };
  }, [modal, before]);

  return (
    <dialog
      ref={ref}
      className="pk-dialog"
      aria-labelledby={`${id}-title`}
      aria-describedby={text === undefined ? undefined : `${id}-text`}
      open={modal ? undefined : true}
      onCancel={(event) => {
        // The browser's Escape on a modal dialog: the page decides whether it closes.
        event.preventDefault();
        onCancel?.();
      }}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || !onCancel) return;
        event.preventDefault();
        event.stopPropagation();
        onCancel();
      }}
      onMouseDown={(event) => {
        if (modal && onCancel && event.target === event.currentTarget && beside(event.currentTarget, event)) onCancel();
      }}
    >
      <h2 id={`${id}-title`}>{title}</h2>
      {text === undefined ? null : <p id={`${id}-text`}>{text}</p>}
      {children}
    </dialog>
  );
}

/**
 * Pattern 5 for one object deleted for good: the question as heading, what follows, then
 * "Abbrechen", which has the focus, and "Löschen". With `onDelete` the front end deletes instead
 * of the form's post; `failure` stands between the text and the buttons.
 */
export function DestructiveDialog({
  id,
  object,
  csrfToken = "",
  action,
  failure,
  modal = false,
  onCancel,
  onDelete,
}: {
  id: string;
  object: string;
  csrfToken?: string;
  action?: string;
  failure?: ReactNode;
  modal?: boolean;
  onCancel?: () => void;
  onDelete?: () => void;
}) {
  const { t } = useI18n();
  return (
    <Dialog
      id={id}
      title={t("dialog.deleteTitle", { object })}
      text={t("dialog.deleteFinal", { object })}
      modal={modal}
      onCancel={onCancel}
    >
      {failure}
      <form
        method="post"
        className="pk-dialog-actions"
        action={action}
        onSubmit={(event) => {
          if (!onDelete) return;
          event.preventDefault();
          onDelete();
        }}
      >
        <input type="hidden" name="pk_csrf" value={csrfToken} />
        <button ref={autofocus} autoFocus type="button" className="pk-btn" data-pk-variant="secondary" onClick={onCancel}>
          {t("dialog.cancel")}
        </button>
        <button type="submit" className="pk-btn" data-pk-variant="danger">
          {t("dialog.delete")}
        </button>
      </form>
    </Dialog>
  );
}

/**
 * A question before an action of the page (pattern 5 for more than one object, a reset):
 * "Abbrechen" with the focus, then the action, red where it removes something.
 */
export function ConfirmDialog({
  id,
  title,
  text,
  confirm,
  danger = true,
  busy = false,
  failure,
  onCancel,
  onConfirm,
}: {
  id: string;
  title: string;
  text?: string;
  confirm: string;
  danger?: boolean;
  busy?: boolean;
  failure?: ReactNode;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const { t } = useI18n();
  return (
    <Dialog id={id} title={title} text={text} onCancel={onCancel}>
      {failure}
      <div className="pk-dialog-actions">
        <button ref={autofocus} autoFocus type="button" className="pk-btn" data-pk-variant="secondary" onClick={onCancel}>
          {t("dialog.cancel")}
        </button>
        <button
          type="button"
          className="pk-btn"
          data-pk-variant={danger ? "danger" : "primary"}
          disabled={busy}
          onClick={onConfirm}
        >
          {confirm}
        </button>
      </div>
    </Dialog>
  );
}

/** Pattern 2, leaving unsaved changes: "Weiter bearbeiten" with the focus, then "Verwerfen". */
export function DiscardDialog({ id, onKeep, onDiscard }: { id: string; onKeep: () => void; onDiscard: () => void }) {
  const { t } = useI18n();
  return (
    <Dialog id={id} title={t("dialog.discardTitle")} text={t("dialog.discardText")} onCancel={onKeep}>
      <div className="pk-dialog-actions">
        <button ref={autofocus} autoFocus type="button" className="pk-btn" data-pk-variant="secondary" onClick={onKeep}>
          {t("dialog.keepEditing")}
        </button>
        <button type="button" className="pk-btn" data-pk-variant="danger" onClick={onDiscard}>
          {t("dialog.discard")}
        </button>
      </div>
    </Dialog>
  );
}
