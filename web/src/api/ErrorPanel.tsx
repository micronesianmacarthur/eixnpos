/**
 * The one renderer for `presentApiError`'s six surfaces (frontend.md §4).
 *
 * A screen passes the failure it caught and, at most, an empty state for `404` and a callback for
 * a conflict's Refresh. It does not choose wording, severity or buttons — those come from the
 * table. A `401` is the app's redirect, so this panel stays silent for it rather than drawing a
 * refusal the caller is about to be navigated away from.
 */

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import type { ReactNode } from "react";

import { presentApiError, type PresentedError } from "./errors";

export function ErrorPanel({
  error,
  emptyState,
  onRetry,
  onRefresh,
}: {
  error: unknown;
  /** The screen's own empty state, rendered for a `404` (frontend.md §4). */
  emptyState?: ReactNode;
  /** Re-runs the request the offline banner names (§4, §8). */
  onRetry?: () => void;
  /** Reloads the record a `409` says changed underneath (§4). */
  onRefresh?: () => void;
}) {
  if (error === null || error === undefined) {
    return null;
  }
  const presented = presentApiError(error);
  return <ErrorSurface presented={presented} emptyState={emptyState} onRetry={onRetry} onRefresh={onRefresh} />;
}

/** The same panel for a caller that already presented the error (a form reading `fields`). */
export function ErrorSurface({
  presented,
  emptyState,
  onRetry,
  onRefresh,
}: {
  presented: PresentedError;
  emptyState?: ReactNode;
  onRetry?: () => void;
  onRefresh?: () => void;
}) {
  switch (presented.surface) {
    case "login":
      // The redirect is the app's job (frontend.md §3, §4); drawing a refusal here would flash.
      return null;
    case "empty":
      return <>{emptyState ?? null}</>;
    case "fields":
      // The message explains the refusal; the per-input text arrives through `inputErrorProps`
      // in `errors.ts`, so the form's state is never rebuilt to show it.
      return (
        <Alert severity="error" role="alert">
          {presented.message}
        </Alert>
      );
    case "conflict":
      return (
        <Alert
          severity="warning"
          role="alert"
          action={
            onRefresh ? (
              <Button color="inherit" size="small" onClick={onRefresh}>
                Refresh
              </Button>
            ) : undefined
          }
        >
          {presented.message}
        </Alert>
      );
    case "offline":
      return (
        <Alert
          severity="error"
          role="alert"
          action={
            onRetry ? (
              <Button color="inherit" size="small" onClick={onRetry}>
                Retry
              </Button>
            ) : undefined
          }
        >
          {presented.message}
        </Alert>
      );
    case "inline":
      return (
        <Alert severity="error" role="alert">
          {presented.message}
        </Alert>
      );
  }
}
