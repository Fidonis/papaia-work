// The files of a message, and what an answer's model call got of them only in part.

import type { FileNote, Message } from "../../api/types";
import { Icon } from "../../frame/Icon";
import { useI18n, type MessageKey } from "../../i18n";
import { numberText } from "../../frame/formats";

/** The files of a message of the person; each one that is stored can be downloaded. */
export function MessageFiles({ files, conversationId }: { files: NonNullable<Message["files"]>; conversationId: string }) {
  const { t } = useI18n();
  return (
    <ul className="file-chips sent" aria-label={t("files.attached")}>
      {files.map((file, index) => (
        <li key={file.id ?? index}>
          <Icon name="file-text" size="sm" />
          {file.id ? (
            <a
              href={`/api/v1/conversations/${conversationId}/files/${file.id}`}
              download={file.name}
              title={t("files.download", { name: file.name })}
            >
              <bdi>{file.name}</bdi>
            </a>
          ) : (
            <bdi>{file.name}</bdi>
          )}
        </li>
      ))}
    </ul>
  );
}

function noteKey(note: FileNote): MessageKey {
  if (note.state === "picture_text") {
    return note.reason === "limit" ? "files.note.pictureLimit" : "files.note.pictureText";
  }
  if (note.state === "picture_none") return "files.note.pictureNone";
  return `files.note.${note.state}`;
}

export function FileNotes({ notes }: { notes: FileNote[] }) {
  const { t, locale } = useI18n();
  return (
    <ul className="file-notes" aria-label={t("files.notes")}>
      {notes.map((note) => (
        <li key={note.id}>
          <Icon name="info" size="sm" />
          <span>
            <bdi>{note.name}</bdi>:{" "}
            {t(noteKey(note), {
              sent: numberText(locale, note.sent ?? 0),
              total: numberText(locale, note.total ?? 0),
            })}
            {note.state === "picture_text" && note.sent
              ? ` ${t("files.note.part", {
                  sent: numberText(locale, note.sent),
                  total: numberText(locale, note.total ?? 0),
                })}`
              : null}
          </span>
        </li>
      ))}
    </ul>
  );
}
