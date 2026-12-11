/**
 * The one module that talks to the network (frontend.md §4: "nothing but the client talks to
 * `fetch`"). Base path `/api`, same origin, cookies included, and the `csrftoken` cookie echoed as
 * `X-CSRFToken` on every unsafe method (ADR 0014 §2).
 *
 * The §4 error *table* (401 → login, 403 → inline refusal, …) and the idempotency-key lifecycle
 * belong to the screen and query layer; this module's job is transport plus a typed `ApiError` that
 * carries the envelope's `code`, `message` and `fields` (spec/README.md §6).
 */

export const API_BASE = "/api";

/** One refusal from the API, or one failure to reach it (`status: 0`, `code: network_error`). */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fields: Readonly<Record<string, string>> | undefined;

  constructor(
    status: number,
    code: string,
    message: string,
    fields?: Readonly<Record<string, string>>,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fields = fields;
  }
}

export type RequestOptions = {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  /** Generated once per user intent and reused verbatim across retries (frontend.md §4). */
  idempotencyKey?: string;
  signal?: AbortSignal;
};

type ErrorEnvelope = {
  error?: { code?: string; message?: string; fields?: Record<string, string> };
};

function isUnsafe(method: string): boolean {
  return method !== "GET" && method !== "HEAD" && method !== "OPTIONS";
}

function readCookie(name: string): string | null {
  const prefix = `${name}=`;
  for (const part of document.cookie.split(";")) {
    const cookie = part.trim();
    if (cookie.startsWith(prefix)) {
      return decodeURIComponent(cookie.slice(prefix.length));
    }
  }
  return null;
}

function messageFor(status: number): string {
  if (status === 401) return "Your session has ended. Sign in again.";
  if (status === 403) return "You are not allowed to do that.";
  if (status === 404) return "Not found.";
  return "The request could not be completed.";
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (isUnsafe(method)) {
    const token = readCookie("csrftoken");
    if (token) {
      headers["X-CSRFToken"] = token;
    }
  }
  if (options.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      credentials: "same-origin",
      signal: options.signal ?? null,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") {
      throw cause;
    }
    // A request that never reached the server: the offline banner asks for a retry, and the
    // caller may retry with the same idempotency key (frontend.md §8).
    throw new ApiError(0, "network_error", "The server could not be reached.");
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const payload = await parseJson(response);
  if (!response.ok) {
    const envelope = (payload ?? {}) as ErrorEnvelope;
    const error = envelope.error ?? {};
    throw new ApiError(
      response.status,
      error.code ?? `http_${response.status}`,
      error.message ?? messageFor(response.status),
      error.fields,
    );
  }
  return payload as T;
}

async function parseJson(response: Response): Promise<unknown> {
  const text = await response.text();
  if (text === "") {
    return null;
  }
  try {
    return JSON.parse(text);
  } catch {
    // A 200 that is not JSON is a defect on the server side, not a screen's empty state.
    throw new ApiError(
      response.status,
      "invalid_response",
      "The server answered with something that is not JSON.",
    );
  }
}
