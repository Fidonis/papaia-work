import { useRef, useState } from "react";

import { IconButton } from "../../../frame/controls";
import { EmptyState } from "../../../frame/states";
import { useI18n } from "../../../i18n";
import { WidgetBody, WidgetHead, useWidgetTitle, type WidgetProps } from "../parts";

const NOTE_MAX = 4000;

/** A note of the person, stored with the start page. */
export function NoteWidget({ widget, titleId, editing, tools, onChange }: WidgetProps<"note">) {
  const { t } = useI18n();
  const title = useWidgetTitle(widget);
  const [draft, setDraft] = useState<string | null>(null);
  // Set once the note is saved or dropped: the blur that follows must not save it again.
  const closed = useRef(true);

  const open = (text: string) => {
    closed.current = false;
    setDraft(text);
  };

  const finish = (value: string | null) => {
    if (closed.current) return;
    closed.current = true;
    setDraft(null);
    if (value !== null && value !== widget.text) onChange({ text: value });
  };

  return (
    <>
      <WidgetHead
        widget={widget}
        titleId={titleId}
        title={title}
        tools={tools}
        action={
          draft === null ? (
            <IconButton
              label={t("dash.note.edit")}
              icon="pencil"
              title={t("dash.note.edit")}
              onClick={() => open(widget.text)}
            />
          ) : null
        }
      />
      <WidgetBody editing={editing} className="widget-note-body">
        {draft !== null && !editing ? (
          <div className="pk-field note-field">
            <label htmlFor={`${titleId}-note`} className="pk-sr-only">
              {t("dash.note.label")}
            </label>
            <textarea
              id={`${titleId}-note`}
              value={draft}
              maxLength={NOTE_MAX}
              placeholder={t("dash.note.placeholder")}
              autoFocus
              onChange={(event) => setDraft(event.target.value)}
              onBlur={() => finish(draft)}
              onKeyDown={(event) => {
                if (event.key === "Escape") finish(null);
                if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) finish(draft);
              }}
            />
          </div>
        ) : widget.text ? (
          <p className="note-text" onDoubleClick={() => open(widget.text)}>
            {widget.text}
          </p>
        ) : (
          <EmptyState
            icon="sticky-note"
            compact
            action={
              <button type="button" className="pk-btn" data-pk-variant="secondary" data-pk-size="sm" onClick={() => open("")}>
                {t("dash.note.write")}
              </button>
            }
          >
            {t("dash.note.empty")}
          </EmptyState>
        )}
      </WidgetBody>
    </>
  );
}
