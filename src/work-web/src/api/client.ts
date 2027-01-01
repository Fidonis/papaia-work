// Calls to work-bff. The browser holds no token: the session cookie travels on its own,
// and changing requests carry the CSRF token from /api/v1/me.
//
// Every request carries a correlation id and the person's language. An error answer is the
// kit's envelope (application/problem+json, error.v1); it is checked with parseEnvelope, and
// only its code, class and correlation id are used: the texts for the person are rebuilt in
// the browser (lib/errors.tsx), the received title, message and hint are never shown.

import {
  ERROR_CLASSES,
  classForCode,
  isValidCorrelationId,
  parseEnvelope,
  type ErrorEnvelope,
} from "@papaia/kit";

import { readEvents } from "./sse";
import type { FileInfo } from "./types";

export const CORRELATION_HEADER = "X-Papaia-Correlation-Id";

let csrfToken = "";
let language = "de";

export function setCsrfToken(token: string): void {
  csrfToken = token;
}

/** The person's language; work-bff writes the texts of its envelopes in it. */
export function setLanguage(lang: string): void {
  language = lang;
}

/** A new correlation id for a request (a random UUID); work-bff keeps a valid one. */
export function newCorrelationId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  // Pages served over plain HTTP have no randomUUID.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6]! & 0x0f) | 0x40;
  bytes[8] = (bytes[8]! & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

/** The kit code of an answer that carries no envelope (a proxy's page), by its status. */
export function codeForStatus(status: number): string {
  if (status === 401) return "PK-AUTH-001";
  if (status === 403 || status === 404) return "PK-ACCESS-001";
  if (status === 409 || status === 412) return "PK-CONFLICT-001";
  if (status === 429) return "PK-RATE-001";
  if (status === 502 || status === 503 || status === 504) return "PK-UPSTREAM-001";
  if (status >= 400 && status < 500) return "PK-INPUT-001";
  return "PK-INTERNAL-001";
}

/**
 * An envelope for a code the browser knows without a received one: a stream event, a stored
 * failure, a redirect, an answer without an envelope. It carries no texts.
 */
export function localEnvelope(code: string, correlationId: string, status = 0): ErrorEnvelope {
  const errorClass = classForCode(code);
  return {
    type: "",
    title: "",
    status,
    code,
    errorClass,
    message: "",
    hint: "",
    correlationId,
    retryable: ERROR_CLASSES[errorClass]?.retryable ?? false,
    retryAfter: null,
    contractCode: null,
  };
}

/** A failed request. `status` is the HTTP status; `envelope` the received envelope, or one
 * built from the status when the answer carried none. */
export class ApiError extends Error {
  readonly status: number;
  readonly envelope: ErrorEnvelope;

  constructor(status: number, envelope: ErrorEnvelope) {
    super(`${status} ${envelope.code}`);
    this.status = status;
    this.envelope = envelope;
  }

  get code(): string {
    return this.envelope.code;
  }
}

export function signIn(): never {
  const next = window.location.pathname + window.location.search;
  window.location.assign(`/auth/login?next=${encodeURIComponent(next)}`);
  throw new ApiError(401, localEnvelope("PK-AUTH-001", newCorrelationId(), 401));
}


export function headers(method: string, json: boolean, correlationId: string): Record<string, string> {
  const result: Record<string, string> = {
    Accept: "application/json",
    "Accept-Language": language,
    [CORRELATION_HEADER]: correlationId,
  };
  if (json) result["Content-Type"] = "application/json";
  if (method !== "GET" && method !== "HEAD") result["X-CSRF-Token"] = csrfToken;
  return result;
}

/** The error of a failed answer; `sentId` is the correlation id the request carried. */
export async function errorFrom(response: Response, sentId: string): Promise<ApiError> {
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    // not JSON: a page of a proxy in between
  }
  try {
    return new ApiError(response.status, parseEnvelope(body));
  } catch {
    const returned = response.headers.get(CORRELATION_HEADER);
    const correlationId = isValidCorrelationId(returned) ? returned : sentId;
    return new ApiError(response.status, localEnvelope(codeForStatus(response.status), correlationId, response.status));
  }
}

/** A GET the page makes by itself: a session that has ended does not take the person, who may be
 * writing, to the sign-in. Their next own request does. */
export async function quietly<T>(path: string): Promise<T> {
  const correlationId = newCorrelationId();
  const response = await fetch(path, {
    credentials: "same-origin",
    headers: headers("GET", false, correlationId),
  });
  if (!response.ok) throw await errorFrom(response, correlationId);
  return (await response.json()) as T;
}

export async function api<T>(
  path: string,
  init: { method?: string; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const method = init.method ?? "GET";
  const correlationId = newCorrelationId();
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: headers(method, init.body !== undefined, correlationId),
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
    signal: init.signal,
  });
  if (response.status === 401) signIn();
  if (!response.ok) throw await errorFrom(response, correlationId);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/**
 * Uploads a file of a conversation. Reading it takes time (OCR), so work-bff answers with a
 * stream: comments while it reads, then `file.stored` or `file.refused` with the envelope.
 */
export function uploadConversationFile(conversationId: string, file: File, signal: AbortSignal): Promise<FileInfo> {
  return uploadRead(`/api/v1/conversations/${conversationId}/files`, file, signal);
}

/** Uploads a file of a project: the same stream as for a file of a conversation. */
export function uploadProjectFile(projectId: string, file: File, signal: AbortSignal): Promise<FileInfo> {
  return uploadRead(`/api/v1/projects/${encodeURIComponent(projectId)}/files`, file, signal);
}

async function uploadRead(path: string, file: File, signal: AbortSignal): Promise<FileInfo> {
  const correlationId = newCorrelationId();
  // The name travels in a header, since access logs keep addresses; a lone surrogate, which
  // cannot be encoded, becomes U+FFFD.
  const name = new TextDecoder().decode(new TextEncoder().encode(file.name || "upload"));
  const response = await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: {
      ...headers("POST", false, correlationId),
      "Content-Type": "application/octet-stream",
      "X-File-Name": encodeURIComponent(name),
      Accept: "text/event-stream",
    },
    body: file,
    signal,
  });
  if (response.status === 401) signIn();
  if (!response.ok || !response.body) throw await errorFrom(response, correlationId);
  for await (const { event, data } of readEvents(response.body)) {
    if (event === "file.stored") return data as FileInfo;
    if (event === "file.refused") {
      const envelope = parseEnvelope(data);
      throw new ApiError(envelope.status || 422, envelope);
    }
  }
  throw new Error("the upload ended without an answer");
}

/**
 * Keeps a sent file among the person's own documents. The answer is a stream like the upload's:
 * comments while the search server works, then `file.kept` or `file.refused` with the envelope.
 */
export async function keepConversationFile(conversationId: string, fileId: string): Promise<void> {
  const correlationId = newCorrelationId();
  const response = await fetch(`/api/v1/conversations/${conversationId}/files/${fileId}/keep`, {
    method: "POST",
    credentials: "same-origin",
    headers: { ...headers("POST", false, correlationId), Accept: "text/event-stream" },
  });
  if (response.status === 401) signIn();
  if (!response.ok || !response.body) throw await errorFrom(response, correlationId);
  for await (const { event, data } of readEvents(response.body)) {
    if (event === "file.kept") return;
    if (event === "file.refused") {
      const envelope = parseEnvelope(data);
      throw new ApiError(envelope.status || 422, envelope);
    }
  }
  throw new Error("keeping the file ended without an answer");
}

/** Sends a file as the request body as it is; work-bff caps the size while reading. */
export async function uploadFile<T>(path: string, file: File): Promise<T> {
  const correlationId = newCorrelationId();
  const response = await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: { ...headers("POST", false, correlationId), "Content-Type": file.type || "application/octet-stream" },
    body: file,
  });
  if (response.status === 401) signIn();
  if (!response.ok) throw await errorFrom(response, correlationId);
  return (await response.json()) as T;
}

/** The text of a recording, for the person to check and send. The recording is not kept. */
export async function dictate(
  recording: Blob,
  conversationId: string | undefined,
  signal: AbortSignal,
): Promise<string> {
  const correlationId = newCorrelationId();
  const query = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : "";
  const response = await fetch(`/api/v1/dictation${query}`, {
    method: "POST",
    credentials: "same-origin",
    headers: { ...headers("POST", false, correlationId), "Content-Type": recording.type },
    body: recording,
    signal,
  });
  if (response.status === 401) signIn();
  if (!response.ok) throw await errorFrom(response, correlationId);
  return ((await response.json()) as { text: string }).text;
}

/** One part of an answer as audio. `parts` says how many there are; 0, without audio: nothing
 * of the answer can be read aloud. */
export interface SpeechPart {
  audio: Blob | null;
  parts: number;
}

export async function speechPart(
  conversationId: string,
  messageId: string,
  part: number,
  locale: string,
  signal: AbortSignal,
): Promise<SpeechPart> {
  const correlationId = newCorrelationId();
  const response = await fetch(`/api/v1/conversations/${conversationId}/messages/${messageId}/speech`, {
    method: "POST",
    credentials: "same-origin",
    headers: { ...headers("POST", true, correlationId), Accept: "audio/mpeg" },
    body: JSON.stringify({ part, locale }),
    signal,
  });
  if (response.status === 401) signIn();
  if (!response.ok) throw await errorFrom(response, correlationId);
  const parts = Number(response.headers.get("X-Speech-Parts") ?? 0);
  return { audio: response.status === 204 ? null : await response.blob(), parts };
}
