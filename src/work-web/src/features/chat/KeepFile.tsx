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

type State = "idle" | "keeping" | "kept" | "removing";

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
      setFailure(failureOf(error));
      setState(before);
    }
  };
  const keep = () => run("keeping", "kept", () => keepConversationFile(conversationId, fileId));
  const remove = () =>
    run("removing", "idle", () =>
      api(`/api/v1/conversations/${conversationId}/files/${fileId}/keep`, { method: "DELETE" }),
    );

  const kept = state === "kept" || state === "removing";
  const busy = state === "keeping" || state === "removing";
  return (
    <>
      <button
        type="button"
        className="pk-btn"
        data-pk-variant="ghost"
        data-pk-size="sm"
        aria-label={t(kept ? "files.keep.undoOf" : "files.keep.of", { name })}
        aria-disabled={busy}
        onClick={() => {
          if (!busy) void (kept ? remove() : keep());
        }}
      >
        {t(kept ? "files.keep.undo" : "files.keep")}
      </button>
      <span className="file-kept" role="status">
        {state === "keeping" ? t("files.keep.running") : null}
        {kept ? t("files.keep.done") : null}
        {kept && truncated ? ` ${t("files.keep.cut")}` : null}
      </span>
      {failure ? (
        <span className="file-kept" role="alert">
          <ErrorText failure={failure} />
        </span>
      ) : null}
    </>
  );
}
