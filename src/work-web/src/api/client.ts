// Calls to work-bff. The browser holds no token: the session cookie travels on its own,
// and changing requests carry the CSRF token from /api/v1/me.

let csrfToken = "";

export function setCsrfToken(token: string): void {
  csrfToken = token;
}

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  /** The words of a remote server (a mail server's reply), shown beside the translated code. */
  readonly serverMessage: string;

  constructor(status: number, detail: string, serverMessage = "") {
    super(`${status} ${detail}`);
    this.status = status;
    this.detail = detail;
    this.serverMessage = serverMessage;
  }
}

export function signIn(): never {
  const next = window.location.pathname + window.location.search;
  window.location.assign(`/auth/login?next=${encodeURIComponent(next)}`);
  throw new ApiError(401, "not_signed_in");
}

/** Ends the session here and, where the identity provider allows it, there too. */
export async function signOut(): Promise<void> {
  const { redirect } = await api<{ redirect: string }>("/auth/logout", { method: "POST" });
  window.location.assign(redirect);
}

export function headers(method: string, json: boolean): HeadersInit {
  const result: Record<string, string> = { Accept: "application/json" };
  if (json) result["Content-Type"] = "application/json";
  if (method !== "GET" && method !== "HEAD") result["X-CSRF-Token"] = csrfToken;
  return result;
}

export async function errorFrom(response: Response): Promise<ApiError> {
  let detail = response.statusText || "error";
  let message = "";
  try {
    const body = (await response.json()) as { detail?: unknown; message?: unknown };
    if (typeof body.detail === "string") detail = body.detail;
    if (typeof body.message === "string") message = body.message;
  } catch {
    // not JSON
  }
  return new ApiError(response.status, detail, message);
}

export async function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const method = init.method ?? "GET";
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: headers(method, init.body !== undefined),
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  });
  if (response.status === 401) signIn();
  if (!response.ok) throw await errorFrom(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** Sends a file as the request body as it is; work-bff caps the size while reading. */
export async function uploadFile<T>(path: string, file: File): Promise<T> {
  const response = await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      "Content-Type": file.type || "application/octet-stream",
      "X-CSRF-Token": csrfToken,
    },
    body: file,
  });
  if (response.status === 401) signIn();
  if (!response.ok) throw await errorFrom(response);
  return (await response.json()) as T;
}
