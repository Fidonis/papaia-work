import { IconPlayerStopFilled, IconSend } from "@tabler/icons-react";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";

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
  /** Controls left of the input, e.g. the tools menu. */
  toolbar?: ReactNode;
  /** A row above the input, e.g. the chips of the servers switched on. */
  above?: ReactNode;
  /** The choice of the conversation partner (the model), in a row below the input. */
  partner?: ReactNode;
}

const MAX_HEIGHT = 280;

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

  useEffect(() => {
    const el = area.current;
    if (!el) return;
    // Empty: leave the height to CSS (measuring before the styles apply would overshoot).
    if (!text) {
      el.style.height = "";
      return;
    }
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT)}px`;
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
    <form className={large ? "composer large" : "composer"} onSubmit={submit}>
      {above ? <div className="composer-above">{above}</div> : null}
      {toolbar}
      <label className="sr-only" htmlFor="composer-input">
        {t("chat.placeholder", { partner: partnerName })}
      </label>
      <textarea
        id="composer-input"
        ref={area}
        rows={large ? 3 : 1}
        value={text}
        placeholder={t("chat.placeholder", { partner: partnerName })}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
        autoFocus={autoFocus}
        aria-describedby="composer-hint"
      />
      {busy ? (
        <button type="button" className="btn stop" onClick={onStop}>
          <IconPlayerStopFilled size={16} aria-hidden />
          {t("chat.stop")}
        </button>
      ) : (
        <button type="submit" className="btn primary" disabled={!text.trim()}>
          <IconSend size={16} aria-hidden />
          {t("chat.send")}
        </button>
      )}
      <p id="composer-hint" className="sr-only">
        {sendOnEnter ? t("chat.hint") : t("chat.hintCtrl")}
      </p>
      <div className="composer-partner">
        <span className="composer-partner-name">{t("chat.partnerNote", { partner: partnerName })}</span>
        {partner}
      </div>
    </form>
  );
}
