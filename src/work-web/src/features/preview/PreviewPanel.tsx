// The page of the newest answer beside the conversation, with its source to copy or save.

import { useState } from "react";

import { IconButton } from "../../frame/controls";
import { SidePanel } from "../../frame/side-panel";
import { useI18n } from "../../i18n";
import { copyText } from "../../lib/clipboard";
import { PreviewFrame } from "./PreviewFrame";

export const PREVIEW_PANEL = "html-preview";

/** A short name of a text, to start the frame anew when the page changes. */
function digest(text: string): string {
  let hash = 0x811c9dc5;
  for (let at = 0; at < text.length; at += 1) hash = Math.imul(hash ^ text.charCodeAt(at), 0x01000193);
  return `${text.length}-${hash >>> 0}`;
}

/** Saves the source as the model wrote it. */
export function saveSource(html: string, name: string): void {
  const address = URL.createObjectURL(new Blob([html], { type: "text/html;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = address;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(address), 0);
}

export function PreviewPanel({ html }: { html: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    if (await copyText(html)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    }
  };

  const copyLabel = copied ? t("chat.copied") : t("preview.copy");

  // Symbols only: a narrow screen keeps the panel's title readable.
  return (
    <SidePanel
      id={PREVIEW_PANEL}
      title={t("preview.title")}
      symbol="file-text"
      actions={
        <>
          <IconButton icon={copied ? "check" : "copy"} label={copyLabel} title={copyLabel} onClick={() => void copy()} />
          <IconButton
            icon="download"
            label={t("preview.download")}
            title={t("preview.download")}
            onClick={() => saveSource(html, t("preview.file"))}
          />
        </>
      }
    >
      <div className="pk-side-panel-body preview-body">
        <p className="muted preview-note">{t("preview.note")}</p>
        <PreviewFrame key={digest(html)} html={html} title={t("preview.title")} />
      </div>
    </SidePanel>
  );
}
