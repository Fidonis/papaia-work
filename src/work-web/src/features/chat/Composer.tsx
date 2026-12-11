// The kit's composer (component composer of contract/patterns/): the field takes the whole
// width, the tools and "Senden" / "Anhalten" stand in the row below it, the conversation
// partner and the model choice in the note after it. The kit's side-panel.js lets the field
// grow with its text; the keys stay here, since the person chooses between Enter and Ctrl+Enter.

import { classes } from "@papaia/kit";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";

import { Button } from "../../frame/controls";
import { fitField } from "../../frame/side-panel";
import { useI18n } from "../../i18n";

interface Props {
  partnerName: string;
  busy: boolean;
  onSend: (text: string) => void;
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
}: Props) {
  const { t } = useI18n();
  const [text, setText] = useState("");
  const [presetSeen, setPresetSeen] = useState<number | undefined>(undefined);
  const area = useRef<HTMLTextAreaElement>(null);

  // A new suggestion replaces the text (adjusting state during render, not in an effect).
  if (preset && preset.nonce !== presetSeen) {
    setPresetSeen(preset.nonce);
    setText(preset.text);
  }

  useEffect(() => {
    if (preset) area.current?.focus();
  }, [preset]);

  // The kit fits the field on typing; text set from here (a suggestion, sending) needs a call.
  useEffect(() => {
    fitField(area.current);
  }, [text]);

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (busy) return;
    const value = text.trim();
    if (!value) return;
    onSend(value);
    setText("");
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
    const withModifier = event.ctrlKey || event.metaKey;
    if (sendOnEnter ? !event.shiftKey : withModifier) {
      event.preventDefault();
      submit();
    }
  };

  return (
    <form className={classes.composer} onSubmit={submit}>
      {above ? <div className={classes.composerAbove}>{above}</div> : null}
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
        autoFocus={autoFocus}
        aria-describedby="composer-input-hint"
      />
      <div className={classes.composerRow}>
        {toolbar ? <div className={classes.composerTools}>{toolbar}</div> : null}
        {busy ? (
          <Button icon="square" data-pk-composer-stop="" onClick={onStop}>
            {t("chat.stop")}
          </Button>
        ) : (
          <Button icon="send" variant="primary" type="submit" data-pk-composer-send="" disabled={!text.trim()}>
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
