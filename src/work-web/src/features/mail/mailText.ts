// Pure helpers of the mail module: addresses, replies, links, dates and sizes.

import { ApiError } from "../../api/client";
import type { MailAccount, MailAddress, MailFolder, MailMessage } from "../../api/types";
import type { Locale, MessageKey } from "../../i18n";

type T = (key: MessageKey, params?: Record<string, string>) => string;

export function folderName(t: T, folder: MailFolder): string {
  return folder.role ? t(`mail.folder.${folder.role}` as MessageKey) : folder.name;
}

export function accountName(account: MailAccount): string {
  return account.label || account.address;
}

export function displayName(address: MailAddress | null | undefined): string {
  if (!address) return "";
  return address.name.trim() || address.email;
}

export function formatAddress(address: MailAddress): string {
  return address.name.trim() && address.email ? `${address.name.trim()} <${address.email}>` : address.email || address.name;
}

export function initials(address: MailAddress | null | undefined): string {
  const name = displayName(address).replace(/[<>"]/g, "");
  const parts = name.split(/[\s.@_-]+/).filter(Boolean);
  const first = parts[0]?.[0] ?? "?";
  const second = parts.length > 1 ? (parts[1]?.[0] ?? "") : "";
  return (first + second).toUpperCase();
}

export function domainOf(email: string): string {
  const at = email.lastIndexOf("@");
  return at === -1 ? "" : email.slice(at + 1).toLowerCase();
}

/** A recipient outside the domain of the sending account. */
export function isExternal(email: string, accountAddress: string): boolean {
  const own = domainOf(accountAddress);
  return Boolean(own) && domainOf(email) !== own;
}

const EMAIL = /^[^@\s<>()[\],;:"\\]{1,64}@[^@\s<>()[\],;:"\\]{1,253}\.[^@\s<>()[\],;:"\\]{2,63}$/;

/** Addresses typed into a field: "a@x.org, Name <b@y.org>; c@z.org" → valid and invalid ones. */
export function parseAddresses(input: string): { valid: string[]; invalid: string[] } {
  const valid: string[] = [];
  const invalid: string[] = [];
  for (const raw of input.split(/[,;\n]+/)) {
    const part = raw.trim();
    if (!part) continue;
    const bracket = /<([^<>]+)>\s*$/.exec(part);
    const address = (bracket?.[1] ?? part).trim();
    if (EMAIL.test(address)) {
      if (!valid.some((v) => v.toLowerCase() === address.toLowerCase())) valid.push(address);
    } else {
      invalid.push(part);
    }
  }
  return { valid, invalid };
}

/** "AW: Betreff", without stacking prefixes ("Re: AW: AW: …"). */
export function replySubject(subject: string, prefix: string): string {
  const stripped = subject.replace(/^\s*((re|aw|antw|wg|fw|fwd)\s*(\[\d+\])?\s*:\s*)+/i, "");
  return `${prefix} ${stripped}`.trim();
}

function sameAddress(a: string, b: string): boolean {
  return a.trim().toLowerCase() === b.trim().toLowerCase();
}

/** Recipients of an answer: the sender (or Reply-To), and for "reply all" everyone else in Cc. */
export function replyRecipients(
  message: MailMessage,
  accountAddress: string,
  all: boolean,
): { to: string[]; cc: string[] } {
  const primary = (message.reply_to.length ? message.reply_to : message.sender ? [message.sender] : [])
    .map((a) => a.email)
    .filter(Boolean);
  const to = primary.filter((email) => !sameAddress(email, accountAddress));
  // A reply to one's own sent mail goes to its recipients.
  if (!to.length) to.push(...message.to.map((a) => a.email).filter((e) => e && !sameAddress(e, accountAddress)));
  if (!all) return { to: dedupe(to), cc: [] };
  const cc = [...message.to, ...message.cc]
    .map((a) => a.email)
    .filter((email) => email && !sameAddress(email, accountAddress) && !to.some((t) => sameAddress(t, email)));
  return { to: dedupe(to), cc: dedupe(cc) };
}

function dedupe(values: string[]): string[] {
  const seen = new Set<string>();
  return values.filter((v) => {
    const key = v.toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** The answered mail below the answer, every line marked with "> ". */
export function quoteBody(message: MailMessage, t: T, locale: Locale): string {
  const when = message.date ? formatDateTime(locale, message.date) : "";
  const intro = t("mail.compose.quote", { date: when, name: displayName(message.sender) || "?" });
  const lines = message.body.split("\n").map((line) => (line.startsWith(">") ? `>${line}` : `> ${line}`));
  return `${intro}\n${lines.join("\n")}`;
}

export type Segment = { kind: "text"; text: string } | { kind: "link"; text: string };

/** Splits plain text at http(s) links; the link text is the address itself, so nothing hides. */
export function linkify(text: string): Segment[] {
  const segments: Segment[] = [];
  const pattern = /https?:\/\/[^\s<>"']+/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    let url = match[0];
    // Closing punctuation belongs to the sentence, not to the link.
    while (/[.,;:!?)\]}]$/.test(url)) url = url.slice(0, -1);
    const start = match.index ?? 0;
    if (start > last) segments.push({ kind: "text", text: text.slice(last, start) });
    segments.push({ kind: "link", text: url });
    last = start + url.length;
  }
  if (last < text.length) segments.push({ kind: "text", text: text.slice(last) });
  return segments;
}

export function formatDateTime(locale: Locale, iso: string): string {
  return new Date(iso).toLocaleString(locale, { dateStyle: "medium", timeStyle: "short" });
}

/** List dates: the time for today, day and month this year, the full date before. */
export function formatListDate(locale: Locale, iso: string | null, now = new Date()): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (date.toDateString() === now.toDateString()) {
    return date.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
  }
  if (date.getFullYear() === now.getFullYear()) {
    return date.toLocaleDateString(locale, { day: "numeric", month: "short" });
  }
  return date.toLocaleDateString(locale, { dateStyle: "medium" });
}

export function formatSize(locale: Locale, bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = unit === 0 || value >= 10 ? 0 : 1;
  return `${value.toLocaleString(locale, { maximumFractionDigits: digits })} ${units[unit]}`;
}

/** A translated text for a failed mail request, with the server's own words where it sent some. */
export function mailErrorText(t: T, error: unknown): string {
  if (!(error instanceof ApiError)) return t("error.network");
  const key = `mail.error.${error.detail}` as MessageKey;
  let text = t(key);
  if (text === key) {
    const generic = `error.${error.detail}` as MessageKey;
    text = t(generic) === generic ? t("error.unknown") : t(generic);
  }
  return error.serverMessage ? `${text} (${error.serverMessage})` : text;
}

export interface MailDraft {
  reply: boolean;
  to: string[];
  cc: string[];
  subject: string;
  body: string;
}

function addressList(value: unknown): string[] {
  const parts = Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
  if (typeof value === "string") parts.push(value);
  return parseAddresses(parts.join(", ")).valid;
}

/** A `papaia-mail` block of the model, read as data: known fields only, addresses checked. */
export function parseMailDraft(text: string): MailDraft | null {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return null;
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) return null;
  const record = data as Record<string, unknown>;
  const body = typeof record.body === "string" ? record.body.slice(0, 100_000) : "";
  if (!body.trim()) return null;
  const subject = typeof record.subject === "string" ? record.subject.replace(/[\r\n]+/g, " ").trim().slice(0, 998) : "";
  return {
    reply: record.reply === true,
    to: addressList(record.to),
    cc: addressList(record.cc),
    subject,
    body: body.replace(/\r\n/g, "\n").trim(),
  };
}
