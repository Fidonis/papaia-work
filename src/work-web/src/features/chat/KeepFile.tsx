// Keep a sent file among the person's own documents, and take it back again. work-bff decides
// whether it may: the documents have to be at least as protected as the file.

import { useState } from "react";

import { api, keepConversationFile } from "../../api/client";
import { useI18n } from "../../i18n";
import { ErrorText, failureOf, type Failure } from "../../lib/errors";

interface Props {
  conversationId: string;
  fileId: string;
  name: string;
  /** The text read from the file is cut: only that part is kept. */
  truncated?: boolean;
}

// "left": stored although it is not protected enough there, and could not be taken back.
type State = "idle" | "keeping" | "kept" | "left" | "removing";

export function KeepFile({ conversationId, fileId, name, truncated }: Props) {
  const { t } = useI18n();
  const [state, setState] = useState<State>("idle");
  const [failure, setFailure] = useState<Failure | null>(null);

  const run = async (during: State, after: State, action: () => Promise<unknown>) => {
    const before = state;
    setState(during);
    setFailure(null);
    try {
      await action();
      setState(after);
    } catch (error) {
      const failed = failureOf(error);
      setFailure(failed);
      // What is stored all the same, the person has to be able to remove.
      setState(failed.envelope?.contractCode === "keep_left" ? "left" : before);
    }
  };
  const keep = () => run("keeping", "kept", () => keepConversationFile(conversationId, fileId));
  const remove = () =>
    run("removing", "idle", () =>
      api(`/api/v1/conversations/${conversationId}/files/${fileId}/keep`, { method: "DELETE" }),
    );

  const removable = state === "kept" || state === "left" || state === "removing";
  const busy = state === "keeping" || state === "removing";
  return (
    <>
      <button
        type="button"
        className="pk-btn"
        data-pk-variant="ghost"
        data-pk-size="sm"
        aria-label={t(removable ? "files.keep.undoOf" : "files.keep.of", { name })}
        aria-disabled={busy}
        onClick={() => {
          if (!busy) void (removable ? remove() : keep());
        }}
      >
        {t(removable ? "files.keep.undo" : "files.keep")}
      </button>
      <span className="file-kept" role="status">
        {state === "keeping" ? t("files.keep.running") : null}
        {state === "kept" ? t("files.keep.done") : null}
        {state === "kept" && truncated ? ` ${t("files.keep.cut")}` : null}
      </span>
      {failure ? (
        <span className="file-kept" role="alert">
          <ErrorText failure={failure} />
        </span>
      ) : null}
    </>
  );
}
