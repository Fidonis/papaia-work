// The kit's composer (component composer of contract/patterns/): the field takes the whole
// width, the tools and "Senden" / "Anhalten" stand in the row below it, the conversation
// partner and the model choice in the note after it. The kit's side-panel.js lets the field
// grow with its text; the keys stay here, since the person chooses between Enter and Ctrl+Enter.

import { classes } from "@papaia/kit";
import {
  useEffect,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";

import type { FilesInfo } from "../../api/types";
import { Button, IconButton } from "../../frame/controls";
import { numberText } from "../../frame/formats";
import { Icon } from "../../frame/Icon";
import { fitField } from "../../frame/side-panel";
import { useI18n } from "../../i18n";
import { ErrorText, failureOf } from "../../lib/errors";
import { DictateButtons, DictationStatus, useDictation } from "../voice/Dictation";
import { discardUpload, fileErrorKey, isPicture, shownName, toAttachment, type Attachment } from "./files";
import type { Draft } from "./turns";

interface Props {
  partnerName: string;
  busy: boolean;
  onSend: (text: string, files?: Attachment[]) => void;
  onStop: () => void;
  autoFocus?: boolean;
  large?: boolean;
  /** Text placed into the box from outside, e.g. a suggestion. */
  preset?: { text: string; nonce: number };
  /** False: Ctrl+Enter sends and Enter adds a line (personal setting). */
  sendOnEnter?: boolean;
  /** Controls in the row below the input, before the send button, e.g. the tools menu. */
  toolbar?: ReactNode;
  /** A row above the input, e.g. the chips of the servers switched on. */
  above?: ReactNode;
  /** The choice of the conversation partner (the model), in the note below the row. */
  partner?: ReactNode;
  /** With it, files can be attached: by button, drop and paste. */
  files?: FilesInfo;
  /** False: the chosen model does not see pictures. */
  seesPictures?: boolean;
  /** Told how many files are attached. */
  onFiles?: (count: number) => void;
  /** A message that was not sent, taken back with its files. */
  restore?: Draft | null;
  /** With it, the person can dictate; `conversationId` of the conversation, once there is one. */
  dictation?: { maxSeconds: number; conversationId?: string };
}

export function Composer({
  partnerName,
  busy,
  onSend,
  onStop,
  autoFocus,
  large,
  preset,
  sendOnEnter = true,
  toolbar,
  above,
  partner,
  files: limits,
  seesPictures = true,
  onFiles,
  restore,
  dictation,
}: Props) {
  const { t, locale } = useI18n();
  const [text, setText] = useState("");
  const [files, setFiles] = useState<Attachment[]>([]);
  const [tooMany, setTooMany] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [restoreSeen, setRestoreSeen] = useState<number | undefined>(undefined);
  const picker = useRef<HTMLInputElement>(null);
  const [presetSeen, setPresetSeen] = useState<number | undefined>(undefined);
  const area = useRef<HTMLTextAreaElement>(null);
  // Where the caret goes after dictated text was inserted.
  const caret = useRef<number | null>(null);

  // A new suggestion replaces the text (adjusting state during render, not in an effect).
  if (preset && preset.nonce !== presetSeen) {
    setPresetSeen(preset.nonce);
    setText(preset.text);
  }

  if (restore && restore.nonce !== restoreSeen) {
    setRestoreSeen(restore.nonce);
    // What the person typed since stays behind the text that comes back.
    setText(text.trim() ? `${restore.text}\n${text}` : restore.text);
    setFiles([...restore.files, ...files]);
  }

  // Without scrolling: what stands above the field on a small window, as the notices of debug, is
  // seen before the person gets to it.
  const focusAtStart = useRef(autoFocus);
  useEffect(() => {
    if (focusAtStart.current) area.current?.focus({ preventScroll: true });
  }, []);

  useEffect(() => {
    if (preset) area.current?.focus();
  }, [preset]);

  useEffect(() => {
    onFiles?.(files.length);
  }, [files.length, onFiles]);

  // The kit fits the field on typing; text set from here (a suggestion, sending) needs a call.
  useEffect(() => {
    fitField(area.current);
    if (caret.current !== null) {
      area.current?.focus();
      area.current?.setSelectionRange(caret.current, caret.current);
      caret.current = null;
    }
  }, [text]);

  // Dictated text goes where the caret is; the person checks it and sends it.
  const insert = (heard: string) => {
    const start = area.current?.selectionStart;
    const end = area.current?.selectionEnd;
    setText((current) => {
      const before = current.slice(0, start ?? current.length);
      const after = current.slice(end ?? current.length);
      const lead = before && !/\s$/.test(before) ? " " : "";
      const tail = after && !/^\s/.test(after) ? " " : "";
      caret.current = before.length + lead.length + heard.length;
      return `${before}${lead}${heard}${tail}${after}`;
    });
  };
  const voice = useDictation(dictation, insert);

  const blocked = files.some((a) => a.problem);
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (busy) return;
    const value = text.trim();
    if (!value || blocked) return;
    if (files.length) onSend(value, files);
    else onSend(value);
    setText("");
    setFiles([]);
    setTooMany(false);
  };

  const add = (incoming: File[]) => {
    if (!limits || !incoming.length) return;
    const room = Math.max(limits.per_message - files.length, 0);
    setTooMany(incoming.length > room);
    setFiles([...files, ...incoming.slice(0, room).map((file) => toAttachment(file, limits))]);
  };
  const remove = (attachment: Attachment) => {
    setFiles(files.filter((a) => a.key !== attachment.key));
    setTooMany(false);
    area.current?.focus();
    // Where it could not be deleted the chip comes back and says why.
    void discardUpload(attachment).catch((error: unknown) =>
      setFiles((current) => [...current, { ...attachment, failure: failureOf(error) }]),
    );
  };
  const carriesFiles = (event: DragEvent) => Boolean(limits) && event.dataTransfer.types.includes("Files");
  const onDrop = (event: DragEvent) => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    setDragging(false);
    add(Array.from(event.dataTransfer.files));
  };
  const onPaste = (event: ClipboardEvent<HTMLTextAreaElement>) => {
    const pasted = Array.from(event.clipboardData.files);
    // Copied text often comes with a picture of itself: then the text is meant.
    if (!limits || !pasted.length || event.clipboardData.types.includes("text/plain")) return;
    event.preventDefault();
    add(pasted);
  };

  const sizeText = (bytes: number) =>
    bytes < 1024 * 1024
      ? `${numberText(locale, Math.ceil(bytes / 1024))} KB`
      : `${numberText(locale, bytes / 1024 / 1024, 1)} MB`;

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
    const withModifier = event.ctrlKey || event.metaKey;
    if (sendOnEnter ? !event.shiftKey : withModifier) {
      event.preventDefault();
      submit();
    }
  };

  return (
    <form
      className={dragging ? `${classes.composer} dragging` : classes.composer}
      onSubmit={submit}
      onDragOver={(event) => {
        if (!carriesFiles(event)) return;
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false);
      }}
      onDrop={onDrop}
    >
      {above ? <div className={classes.composerAbove}>{above}</div> : null}
      {limits ? (
        <p className="pk-sr-only" role="status">
          {files.length ? t("files.count", { count: String(files.length) }) : ""}
        </p>
      ) : null}
      {files.length ? (
        <ul className="file-chips" aria-label={t("files.attached")}>
          {files.map((attachment) => {
            const name = shownName(attachment.file.name);
            const refused = fileErrorKey(attachment.problem ?? attachment.failure?.envelope?.contractCode);
            return (
              <li key={attachment.key} className={refused || attachment.failure ? "refused" : undefined}>
                <Icon name="file-text" size="sm" />
                <bdi>{name}</bdi>
                <span className="muted">{sizeText(attachment.file.size)}</span>
                <IconButton label={t("files.remove", { name })} icon="close" onClick={() => remove(attachment)} />
                {attachment.problem === "file_too_large" && limits ? (
                  <span className="file-problem">{t("files.tooLarge", { max: sizeText(limits.max_bytes) })}</span>
                ) : attachment.problem ? (
                  <span className="file-problem">{refused ? t(refused) : null}</span>
                ) : attachment.failure ? (
                  <span className="file-problem">
                    <ErrorText failure={attachment.failure} />
                  </span>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : null}
      {tooMany && limits ? (
        <p className="file-hint" role="alert">
          {t("files.tooMany", { count: String(limits.per_message) })}
        </p>
      ) : null}
      {files.length && limits ? (
        <>
          {!limits.extraction ? <p className="file-hint">{t("files.noExtraction")}</p> : null}
          {limits.extraction && !seesPictures && files.some((a) => isPicture(a.file)) ? (
            <p className="file-hint">{t("files.noVision")}</p>
          ) : null}
          {!text.trim() ? <p className="file-hint">{t("files.ask")}</p> : null}
        </>
      ) : null}
      {dictation ? <DictationStatus voice={voice} /> : null}
      <label className="pk-sr-only" htmlFor="composer-input">
        {t("chat.placeholder", { partner: partnerName })}
      </label>
      <textarea
        id="composer-input"
        ref={area}
        rows={large ? 3 : 2}
        value={text}
        placeholder={t("chat.placeholder", { partner: partnerName })}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
        onPaste={onPaste}
        aria-describedby="composer-input-hint"
      />
      <div className={classes.composerRow}>
        {toolbar || limits || dictation ? (
          <div className={classes.composerTools}>
            {limits ? (
              <>
                <input
                  ref={picker}
                  type="file"
                  multiple
                  hidden
                  data-testid="composer-files"
                  onChange={(event) => {
                    add(Array.from(event.target.files ?? []));
                    // The same file can be chosen again.
                    event.target.value = "";
                  }}
                />
                <IconButton
                  label={t("files.attach")}
                  icon="paperclip"
                  title={limits.extraction ? t("files.attach") : t("files.noExtraction")}
                  onClick={() => picker.current?.click()}
                />
              </>
            ) : null}
            {dictation ? <DictateButtons voice={voice} /> : null}
            {toolbar}
          </div>
        ) : null}
        {busy ? (
          <Button icon="square" data-pk-composer-stop="" onClick={onStop}>
            {t("chat.stop")}
          </Button>
        ) : (
          <Button icon="send" variant="primary" type="submit" data-pk-composer-send="" disabled={!text.trim() || blocked}>
            {t("chat.send")}
          </Button>
        )}
      </div>
      <p id="composer-input-hint" className="pk-sr-only">
        {sendOnEnter ? t("chat.hint") : t("chat.hintCtrl")}
      </p>
      <p className={classes.composerNote}>
        <span>{t("chat.partnerNote", { partner: partnerName })}</span>
        {partner}
      </p>
    </form>
  );
}
