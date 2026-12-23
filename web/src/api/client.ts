/**
 * The one module that talks to the network (frontend.md §4: "nothing but the client talks to
 * `fetch`"). Base path `/api`, same origin, cookies included, and the `csrftoken` cookie echoed as
 * `X-CSRFToken` on every unsafe method (ADR 0014 §2).
 *
 * The §4 error *table* (401 → login, 403 → inline refusal, …) lives in `errors.ts`, one mapping
 * for every screen; the idempotency-key lifecycle lives in `idempotency.ts`. This module's job is
 * transport plus a typed `ApiError` that carries the envelope's `code`, `message` and `fields`
 * (spec/README.md §6) — it invents no wording of its own.
 */

export const API_BASE = "/api";

/** One refusal from the API, or one failure to reach it (`status: 0`, `code: network_error`). */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fields: Readonly<Record<string, string>> | undefined;
  /** The API path that failed, without the `/api` prefix — `/auth/me`, `/sales`, … */
  readonly path: string;

  constructor(
    status: number,
    code: string,
    message: string,
    fields?: Readonly<Record<string, string>>,
    path = "",
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fields = fields;
    this.path = path;
  }
}

export type RequestOptions = {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  /**
   * A multipart body (the Business tab's logo upload). When present the browser supplies the
   * boundary and this module must not set `Content-Type`; `body` is ignored.
   */
  form?: FormData;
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

/** Structural check: an abort signal's rejection wears `name: "AbortError"` in every realm. */
function isAbort(cause: unknown): boolean {
  return (
    typeof cause === "object" && cause !== null && (cause as { name?: unknown }).name === "AbortError"
  );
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

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.form === undefined && options.body !== undefined) {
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
      body:
        options.form ??
        (options.body === undefined ? undefined : JSON.stringify(options.body)),
    });
  } catch (cause) {
    // A cancelled request is not a failure: let it through untouched so a screen can tell "the
    // operator navigated away" from "the server is unreachable". `instanceof DOMException` is not
    // enough — jsdom, MSW and a real browser each hand back their own realm's object.
    if (options.signal?.aborted || isAbort(cause)) {
      throw cause;
    }
    // A request that never reached the server: the offline banner asks for a retry, and the
    // caller may retry with the same idempotency key (frontend.md §8). No wording here — the
    // offline sentence belongs to the §4 table in `errors.ts`.
    throw new ApiError(0, "network_error", "", undefined, path);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const payload = await parseJson(response, path);
  if (!response.ok) {
    const envelope = (payload ?? {}) as ErrorEnvelope;
    const error = envelope.error ?? {};
    throw new ApiError(
      response.status,
      error.code ?? `http_${response.status}`,
      // No invented wording here: the §4 table's text belongs to `errors.ts`, which is the one
      // place that decides what a screen shows for a status (frontend.md §4).
      error.message ?? "",
      error.fields,
      path,
    );
  }
  return payload as T;
}

/**
 * One protected file, fetched by the app itself (frontend.md §7).
 *
 * A file the session guards cannot be saved through a plain `<a href download>`: the browser may
 * hand that URL to a download manager, which re-requests it on its own — with no cookie — and reads
 * the `401`. This request is the app's, so the session travels with it, and the caller turns the
 * `Blob` into a `blob:` URL that no download manager claims (§7).
 *
 * A failure is the same `ApiError` as `apiFetch`'s: the envelope's `code`, `message` and `fields`
 * when the body is the API's JSON, and a sentence naming the status when what came back was a page
 * instead (§4). Success has nothing to parse — the body *is* the file.
 */
export async function apiDownload(
  path: string,
  options: { signal?: AbortSignal } = {},
): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: "GET",
      // `*/*`, not `application/pdf`: a DRF view negotiates `Accept` against its renderer list,
      // and the report view renders JSON only — `Accept: application/pdf` is answered
      // `406 not_acceptable` ("Could not satisfy the request Accept header."). The route names
      // the file's type in its `Content-Type`; the caller asks for a file (frontend §7).
      headers: { Accept: "*/*" },
      credentials: "same-origin",
      signal: options.signal ?? null,
    });
  } catch (cause) {
    // Same rule as `apiFetch`: a cancelled request is not a failure, and a request that never
    // reached the server is the offline banner's (§8), not a refusal.
    if (options.signal?.aborted || isAbort(cause)) {
      throw cause;
    }
    throw new ApiError(0, "network_error", "", undefined, path);
  }

  if (!response.ok) {
    // `parseJson` throws the §4 sentence when the failure body is a page rather than the envelope,
    // so a 500 from a proxy still names its status.
    const payload = await parseJson(response, path);
    const envelope = (payload ?? {}) as ErrorEnvelope;
    const error = envelope.error ?? {};
    throw new ApiError(
      response.status,
      error.code ?? `http_${response.status}`,
      error.message ?? "",
      error.fields,
      path,
    );
  }
  return response.blob();
}

async function parseJson(response: Response, path: string): Promise<unknown> {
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
      `The server answered ${response.status} with a page instead of JSON — check the server's log.`,
      undefined,
      path,
    );
  }
}
