import { IconPencil } from "@tabler/icons-react";
import { useRef, useState } from "react";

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
            <button
              type="button"
              className="icon-btn xs"
              aria-label={t("dash.note.edit")}
              title={t("dash.note.edit")}
              onClick={() => open(widget.text)}
            >
              <IconPencil size={14} aria-hidden />
            </button>
          ) : null
        }
      />
      <WidgetBody editing={editing} className="widget-note-body">
        {draft !== null && !editing ? (
          <textarea
            className="note-input"
            aria-label={t("dash.note.label")}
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
        ) : widget.text ? (
          <p className="note-text" onDoubleClick={() => open(widget.text)}>
            {widget.text}
          </p>
        ) : (
          <button type="button" className="note-empty" onClick={() => open("")}>
            {t("dash.note.empty")}
          </button>
        )}
      </WidgetBody>
    </>
  );
}
