// Files a person attaches to a message: what the composer holds until it is sent, and the
// checks it can make before the upload. work-bff decides; it detects the type from the content.

import type { FileInfo, FilesInfo, ModelList } from "../../api/types";
import { de, type MessageKey } from "../../i18n/de";
import type { Failure } from "../../lib/errors";

export interface Attachment {
  key: string;
  file: File;
  /** Set once uploaded; sending again does not upload it twice. */
  uploaded?: FileInfo;
  /** Refused before the upload; the message cannot be sent with it. */
  problem?: "file_too_large" | "file_empty";
  /** The upload failed; sending again tries again. */
  failure?: Failure;
}

let attached = 0;

export function toAttachment(file: File, limits: FilesInfo): Attachment {
  attached += 1;
  const problem = file.size > limits.max_bytes ? "file_too_large" : file.size === 0 ? "file_empty" : undefined;
  return { key: `file-${attached}`, file, problem };
}

/** A name as it is shown before work-bff cleaned it: no control or direction characters. */
export function shownName(name: string): string {
  return name.replace(/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]/g, "");
}

export function isPicture(file: File): boolean {
  return file.type.startsWith("image/");
}

/** The catalogue key of a file's refusal (`contract_code` of the envelope), if there is one. */
export function fileErrorKey(code: string | null | undefined): MessageKey | null {
  const key = `files.error.${code ?? ""}`;
  return Object.hasOwn(de, key) ? (key as MessageKey) : null;
}

/** The model a step uses, as the model picker shows it. */
export function currentModel(models: ModelList | undefined, chosen: string | null | undefined): string | null {
  const list = models?.models ?? [];
  if (chosen && list.includes(chosen)) return chosen;
  return models?.default ?? list[0] ?? null;
}
