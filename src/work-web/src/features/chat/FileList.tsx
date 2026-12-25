// The files of a message, and what an answer's model call got of them only in part.

import type { FileNote, Message } from "../../api/types";
import { Icon } from "../../frame/Icon";
import { useI18n, type MessageKey } from "../../i18n";
import { numberText } from "../../frame/formats";
import { KeepFile } from "./KeepFile";

interface MessageFilesProps {
  files: NonNullable<Message["files"]>;
  conversationId: string;
  /** The file search is on in the conversation: say what is still being prepared. */
  searching?: boolean;
  /** Offers to keep a file among the person's own documents. */
  keep?: boolean;
}

/** The files of a message of the person; each one that is stored can be downloaded. */
export function MessageFiles({ files, conversationId, searching, keep }: MessageFilesProps) {
  const { t, locale } = useI18n();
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
          {searching && file.search?.state === "pending" ? (
            <span className="file-indexing" role="status">
              {file.search.total
                ? t("files.indexing", {
                    done: numberText(locale, file.search.done),
                    total: numberText(locale, file.search.total),
                  })
                : t("files.indexing.waiting")}
            </span>
          ) : null}
          {keep && file.id && file.chars ? (
            <KeepFile
              conversationId={conversationId}
              fileId={file.id}
              name={file.name}
              truncated={file.truncated}
            />
          ) : null}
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
  if (note.state === "search") return `files.note.search.${note.meaning ?? "pending"}`;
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
            {note.reason === "no_tools" ? ` ${t("files.note.noTools")}` : null}
            {note.reason === "cut" ? ` ${t("files.note.searchCut")}` : null}
          </span>
        </li>
      ))}
    </ul>
  );
}
