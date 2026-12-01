import { IconMailForward, IconSparkles } from "@tabler/icons-react";

import { useI18n } from "../../i18n";
import type { MailDraft } from "./mailText";

const PREVIEW_CHARS = 320;

interface Props {
  draft: MailDraft;
  /** A mail is open, so a reply can be threaded to it. */
  canReply: boolean;
  onUse: (draft: MailDraft) => void;
}

/** A mail the model drafted in a `papaia-mail` block; the person takes it into the editor. */
export function MailDraftCard({ draft, canReply, onUse }: Props) {
  const { t } = useI18n();
  const reply = draft.reply && canReply;
  const preview = draft.body.length > PREVIEW_CHARS ? `${draft.body.slice(0, PREVIEW_CHARS)} …` : draft.body;
  return (
    <div className="mail-draft-card">
      <div className="mail-draft-head">
        <IconSparkles size={16} aria-hidden />
        <b>{reply ? t("mail.draft.reply") : t("mail.draft.new")}</b>
      </div>
      {draft.to.length || draft.subject ? (
        <dl className="mail-draft-meta">
          {draft.to.length ? (
            <>
              <dt>{t("mail.to")}</dt>
              <dd>{draft.to.join(", ")}</dd>
            </>
          ) : null}
          {draft.subject ? (
            <>
              <dt>{t("mail.subject")}</dt>
              <dd>{draft.subject}</dd>
            </>
          ) : null}
        </dl>
      ) : null}
      <p className="mail-draft-preview">{preview}</p>
      <button type="button" className="btn primary xs" onClick={() => onUse(draft)}>
        <IconMailForward size={14} aria-hidden />
        {t("mail.draft.use")}
      </button>
    </div>
  );
}
