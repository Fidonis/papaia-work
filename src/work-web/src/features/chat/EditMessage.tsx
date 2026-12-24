// An own message being changed (in place of its bubble), and the question asked before sending
// it removes more than the answer right below it.

import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import type { ToolLine } from "../../api/types";
import { Button, Field } from "../../frame/controls";
import { autofocus, Dialog } from "../../frame/dialog";
import { fitField } from "../../frame/side-panel";
import { useI18n } from "../../i18n";
import type { EditLosses } from "./editLosses";

interface Props {
  initial: string;
  /** An answer is being written: nothing can be sent now. */
  busy: boolean;
  /** False: Ctrl+Enter sends and Enter adds a line (personal setting). */
  sendOnEnter: boolean;
  onSend: (text: string) => void;
  onCancel: () => void;
}

export function EditMessage({ initial, busy, sendOnEnter, onSend, onCancel }: Props) {
  const { t } = useI18n();
  const [text, setText] = useState(initial);
  const area = useRef<HTMLTextAreaElement>(null);

  // Writing goes on at the end of the text.
  useEffect(() => {
    const field = area.current;
    field?.focus();
    field?.setSelectionRange(field.value.length, field.value.length);
  }, []);

  useLayoutEffect(() => {
    fitField(area.current);
  }, [text]);

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const value = text.trim();
    if (!busy && value) onSend(value);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "Escape") {
      // Only the edit closes, not a panel around the conversation.
      event.preventDefault();
      event.stopPropagation();
      onCancel();
      return;
    }
    if (event.key !== "Enter") return;
    const withModifier = event.ctrlKey || event.metaKey;
    if (sendOnEnter ? !event.shiftKey : withModifier) {
      event.preventDefault();
      submit();
    }
  };

  return (
    <form className="msg-edit" onSubmit={submit}>
      <Field label={t("chat.editLabel")} hint={t(sendOnEnter ? "chat.editHint" : "chat.editHintCtrl")}>
        {(control) => (
          <textarea
            {...control}
            ref={area}
            rows={3}
            value={text}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={onKeyDown}
          />
        )}
      </Field>
      <div className="pk-form-actions">
        <Button onClick={onCancel}>{t("dialog.cancel")}</Button>
        <Button type="submit" variant="primary" icon="send" disabled={busy || !text.trim()}>
          {t("chat.send")}
        </Button>
      </div>
    </form>
  );
}

function Writes({ title, lines }: { title: string; lines: ToolLine[] }) {
  if (!lines.length) return null;
  return (
    <>
      <p>{title}</p>
      <ul>
        {lines.map((line) => (
          <li key={line.id}>
            {line.server} · {line.title}
          </li>
        ))}
      </ul>
    </>
  );
}

export function EditDialog({
  losses,
  busy,
  onCancel,
  onConfirm,
}: {
  losses: EditLosses;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const { t } = useI18n();
  return (
    <Dialog
      id="edit-message"
      title={t("chat.editDialogTitle")}
      text={
        losses.answers > 1
          ? t("chat.editDialogAnswers", { count: String(losses.answers) })
          : t("chat.editDialogAnswer")
      }
      onCancel={onCancel}
    >
      {losses.files.length ? (
        <p>
          {t("chat.editDialogFiles")} <bdi>{losses.files.join(", ")}</bdi>
        </p>
      ) : null}
      <Writes title={t("chat.editDialogRan")} lines={losses.ran} />
      <Writes title={t("chat.editDialogMayHaveRun")} lines={losses.mayHaveRun} />
      <div className="pk-dialog-actions">
        <button ref={autofocus} autoFocus type="button" className="pk-btn" data-pk-variant="secondary" onClick={onCancel}>
          {t("dialog.cancel")}
        </button>
        <button type="button" className="pk-btn" data-pk-variant="danger" disabled={busy} onClick={onConfirm}>
          {t("chat.editDialogConfirm")}
        </button>
      </div>
    </Dialog>
  );
}
