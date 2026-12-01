import type { DashboardOpenSession, DashboardSession } from './DashboardTypes';

/**
 * The session card's ONE derived state.
 *
 * The dashboard card, the Sales guard (`RequireOpenSession`) and the Close
 * screen must all treat the same Session rows the same way. The rule that used
 * to disagree was "is a shift open?" — the card asked the dashboard payload's
 * today-scoped `open` flag while Sales/Close ask `/api/sessions/current/`,
 * which reports an unclosed earlier-day shift as open (`carriedOver: true`).
 * A card with a live carryover therefore printed "No open shift" above that
 * shift's own "Close & reconcile" link.
 *
 * This selector answers the question once, from the payload's two lists of
 * *unclosed* sessions (today's and earlier days'), and the component derives
 * the status label and the call-to-action from its single `kind`. Adding a
 * second boolean is what caused the defect; do not reintroduce one.
 */
export type SessionCardState =
  | { kind: 'loading' }
  | { kind: 'error'; message: string }
  /** Nothing is open, today or earlier: "No open shift" + "Start shift". */
  | { kind: 'no-session' }
  /** Only earlier-day shifts are open: never "No open shift". */
  | { kind: 'carryover-only'; previousDaySessions: DashboardOpenSession[] }
  /** At least one shift open today (optionally with earlier-day carryovers). */
  | {
      kind: 'open-current';
      sessions: DashboardOpenSession[];
      previousDaySessions: DashboardOpenSession[];
    };

/** Whether the card has any unclosed shift to render (label + close links). */
export function hasOpenShift(state: SessionCardState): boolean {
  return state.kind === 'carryover-only' || state.kind === 'open-current';
}

/**
 * Resolve the card state. Order matters and mirrors the render precedence the
 * card has always used: a load failure with no usable payload wins over the
 * in-flight skeleton, and the skeleton wins over a stale payload.
 */
export function deriveSessionCardState({
  session,
  loading,
  error,
}: {
  session: DashboardSession | null;
  loading: boolean;
  error: string | null;
}): SessionCardState {
  if (error && !session) return { kind: 'error', message: error };
  if (loading) return { kind: 'loading' };

  const sessions = session?.sessions ?? [];
  const previousDaySessions = session?.previous_day_sessions ?? [];

  // ``open`` is deliberately not consulted: it is a server-side summary of
  // these same lists, and deriving from the lists keeps the card correct
  // against payloads produced before that summary was fixed.
  if (sessions.length > 0) {
    return { kind: 'open-current', sessions, previousDaySessions };
  }
  if (previousDaySessions.length > 0) {
    return { kind: 'carryover-only', previousDaySessions };
  }
  return { kind: 'no-session' };
}
