/**
 * The §4 error table, in one place (frontend.md §4: "one table, not per-screen guesswork").
 *
 * `apiFetch` throws an `ApiError` carrying the envelope's `code`, `message` and `fields`
 * (spec/README.md §6). This module turns that error into the one decision a screen has to make —
 * whether to send the caller to sign-in, refuse inline, show an empty state, offer a refresh, bind
 * field errors, or raise the offline banner — so no screen re-implements the mapping.
 *
 * The table's statuses are quoted from §4. Anything it does not name still has to land somewhere:
 * `400` is README §6's validation status (and the envelope's `fields` is present only for
 * validation, so it binds exactly like `422`), `429` is a refusal whose server message carries the
 * wait (the sign-in lockout), and any other `4xx` is an inline refusal rather than a silent no-op.
 */

import { ApiError } from "./client";

/** What went wrong, in the vocabulary of the §4 table. */
export type ErrorKind =
  | "unauthenticated"
  | "forbidden"
  | "missing"
  | "conflict"
  | "validation"
  | "unreachable"
  | "unexpected";

/**
 * What the screen must render. A screen dispatches on this, never on the status:
 * `login` is the app's redirect (no panel), `empty` is the screen's own empty state,
 * `fields` additionally binds `fields` to inputs (see `inputErrorProps`).
 */
export type ErrorSurface = "login" | "inline" | "empty" | "conflict" | "fields" | "offline";

export type PresentedError = {
  kind: ErrorKind;
  surface: ErrorSurface;
  /** 0 for a request that never reached the server (`ApiError.status`). */
  status: number;
  code: string;
  message: string;
  fields: Readonly<Record<string, string>>;
  /** The offline banner's Retry action belongs on screen. */
  retryable: boolean;
  /** The conflict's Refresh action belongs on screen. */
  refreshable: boolean;
};

type Rule = Pick<PresentedError, "kind" | "surface" | "message">;

/**
 * frontend.md §4, row for row. The default messages are the §4 wording; the envelope's own
 * `message` wins whenever the server sends one, because it names the actual state that changed.
 */
const STATUS_RULES: Readonly<Record<number, Rule>> = {
  400: { kind: "validation", surface: "fields", message: "Some values need fixing." },
  401: { kind: "unauthenticated", surface: "login", message: "Your session has ended. Sign in again." },
  403: { kind: "forbidden", surface: "inline", message: "You are not allowed to do that." },
  404: { kind: "missing", surface: "empty", message: "That item no longer exists." },
  409: { kind: "conflict", surface: "conflict", message: "That record changed since you loaded it." },
  422: { kind: "validation", surface: "fields", message: "Some values need fixing." },
  429: { kind: "forbidden", surface: "inline", message: "Please wait and try again." },
};

/** The network case: no status to read, so it is the offline banner (§4, §8). */
const UNREACHABLE: Rule = {
  kind: "unreachable",
  surface: "offline",
  message: "Can't reach the server. Check the connection and try again.",
};

/** An error that is not an `ApiError` at all — a defect report, not a screen's empty state. */
const UNEXPECTED: Rule = {
  kind: "unexpected",
  surface: "inline",
  message: "Something went wrong.",
};

/** 5xx: the server answered, but not with an answer the screen can use (§4 row "network / 5xx"). */
const SERVER_FAILED: Rule = {
  kind: "unreachable",
  surface: "offline",
  message: "The server could not complete the request.",
};

/** The table, for a caller that has a status and nothing else. */
export function ruleForStatus(status: number): Rule {
  const named = STATUS_RULES[status];
  if (named) {
    return named;
  }
  if (status === 0) {
    return UNREACHABLE;
  }
  if (status >= 500) {
    return SERVER_FAILED;
  }
  // Any other 4xx: refuse inline rather than pretend the request did nothing.
  return { ...UNEXPECTED, kind: "forbidden", message: "The request was refused." };
}

/**
 * One failure, decided once. `presentApiError` is what `ErrorPanel` renders and what a form reads
 * its field errors from; it never guesses a different surface than the table.
 */
export function presentApiError(error: unknown): PresentedError {
  if (!(error instanceof ApiError)) {
    return {
      ...UNEXPECTED,
      status: 0,
      code: "unknown_error",
      fields: {},
      // A thrown `TypeError` is a defect: a Retry button would only rehearse it.
      retryable: false,
      refreshable: false,
    };
  }

  const rule = ruleForStatus(error.status);
  return {
    ...rule,
    status: error.status,
    code: error.code,
    // The server's message names the state that changed (409) or the wait (429); keep it.
    message: error.message || rule.message,
    fields: error.fields ?? {},
    retryable: rule.surface === "offline",
    refreshable: rule.surface === "conflict",
  };
}

/**
 * Binds one `fields` entry to its input: `{ error: true, helperText }` spreads onto an MUI
 * `TextField`. A field the server did not name stays clean, so a 422 never marks the whole form.
 */
export function inputErrorProps(
  presented: PresentedError,
  field: string,
): { error: boolean; helperText?: string } {
  const message = presented.surface === "fields" ? presented.fields[field] : undefined;
  return message ? { error: true, helperText: message } : { error: false };
}

/** True when the caller must be sent back to sign-in (§4 row 401). */
export function isUnauthenticated(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}
