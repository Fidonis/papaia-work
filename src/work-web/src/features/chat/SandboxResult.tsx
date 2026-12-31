// What a call in the sandbox shows: the output of a run, the files it produced to download and
// the differences between two documents. All of it is foreign content: text only, pictures
// from the workplace's own address.

import type { SandboxComparison, SandboxFile, SandboxView } from "../../api/types";
import { Badge } from "../../frame/controls";
import { numberText } from "../../frame/formats";
import { Icon } from "../../frame/Icon";
import { useI18n, type MessageKey } from "../../i18n";

/** The output of a run, inside the tool line. */
export function RunOutput({ run }: { run: NonNullable<SandboxView["run"]> }) {
  const { t } = useI18n();
  const failed = run.status !== "finished" || (run.exit_code !== null && run.exit_code !== 0);
  return (
    <div className="run-output">
      {failed ? <p className="muted">{t(`sandbox.status.${known(run.status)}` as MessageKey)}</p> : null}
      {run.stdout ? (
        <>
          <p className="tool-result">{t("sandbox.output")}</p>
          <pre tabIndex={0}>{run.stdout}</pre>
        </>
      ) : null}
      {run.stderr ? (
        <>
          <p className="tool-result">{t("sandbox.errors")}</p>
          <pre tabIndex={0}>{run.stderr}</pre>
        </>
      ) : null}
      {!run.stdout && !run.stderr && !failed ? <p className="muted">{t("sandbox.noOutput")}</p> : null}
      {run.truncated ? <p className="muted">{t("sandbox.truncated")}</p> : null}
    </div>
  );
}

function known(status: string): "timeout" | "memory" | "killed" | "failed" {
  return status === "timeout" || status === "memory" || status === "killed" ? status : "failed";
}

/** Produced files and differences, below the line: the person sees them without opening it. */
export function SandboxResult({ view, conversationId }: { view: SandboxView; conversationId: string }) {
  const { t, locale } = useI18n();
  if (!view.files.length && !view.comparison && !view.notes.length && !view.skipped.length) return null;
  return (
    <div className="sandbox-result">
      {view.files.length ? <Files files={view.files} conversationId={conversationId} /> : null}
      {view.comparison ? <Comparison comparison={view.comparison} /> : null}
      {view.skipped.map((note) => (
        <p className="muted" key={`${note.code}:${note.file ?? ""}`}>
          {t(`sandbox.skipped.${note.code}` as MessageKey, {
            name: note.file ?? "",
            limit: numberText(locale, note.limit ?? 0),
          })}
        </p>
      ))}
      {view.notes.map((note) => (
        <p className="muted" key={note}>
          {note}
        </p>
      ))}
    </div>
  );
}

function Files({ files, conversationId }: { files: SandboxFile[]; conversationId: string }) {
  const { t, locale } = useI18n();
  const sizeText = (bytes: number) =>
    bytes < 1024 * 1024 ? `${numberText(locale, Math.ceil(bytes / 1024))} KB` : `${numberText(locale, bytes / 1024 / 1024, 1)} MB`;
  const address = (file: SandboxFile) =>
    `/api/v1/conversations/${encodeURIComponent(conversationId)}/results/${encodeURIComponent(file.id)}`;
  return (
    <ul className="sandbox-files" aria-label={t("sandbox.files")}>
      {files.map((file) => (
        <li key={file.id}>
          {file.picture ? <img src={`${address(file)}/picture`} alt={file.name} loading="lazy" /> : null}
          <span>
            <Icon name="file-text" size="sm" />
            <a className="pk-link" href={address(file)} download={file.name} aria-label={t("files.download", { name: file.name })}>
              <bdi>{file.name}</bdi>
            </a>
            <span className="muted">{sizeText(file.size)}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}

function Comparison({ comparison }: { comparison: SandboxComparison }) {
  const { t, locale } = useI18n();
  const { summary, changes } = comparison;
  const position = (value: number | null) => (value === null ? "–" : numberText(locale, value));
  return (
    <details className="comparison" open>
      <summary>
        {t("compare.summary", {
          added: numberText(locale, summary.added),
          removed: numberText(locale, summary.removed),
          changed: numberText(locale, summary.changed),
        })}
      </summary>
      {changes.length ? (
        <ol className="comparison-changes">
          {changes.map((change, index) => (
            <li key={index} className={change.type}>
              <p className="comparison-where">
                <Badge>{t(`compare.${change.type}` as MessageKey)}</Badge>
                <span className="muted">
                  {t("compare.passage", { old: position(change.old_position), new: position(change.new_position) })}
                </span>
              </p>
              <p className="comparison-text">
                {change.words.length ? (
                  change.words.map(([kind, text], at) =>
                    kind === "delete" ? (
                      <del key={at}>{text}</del>
                    ) : kind === "insert" ? (
                      <ins key={at}>{text}</ins>
                    ) : (
                      <span key={at}>{text}</span>
                    ),
                  )
                ) : (
                  // A long passage comes without the words marked: both sides then stand whole.
                  <>
                    {change.old_text ? <del>{change.old_text}</del> : null}
                    {change.old_text && change.new_text ? <br /> : null}
                    {change.new_text ? <ins>{change.new_text}</ins> : null}
                  </>
                )}
              </p>
            </li>
          ))}
        </ol>
      ) : (
        <p className="muted">{t("compare.none")}</p>
      )}
      {comparison.truncated ? <p className="muted">{t("compare.truncated")}</p> : null}
    </details>
  );
}
