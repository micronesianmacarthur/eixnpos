import { Icon } from './Icon';
import type { DashboardOpenSession, DashboardSession } from './DashboardTypes';
import {
  businessDayDifference,
  daysLabel,
  formatDateTime,
  formatMoney,
} from './dashboardFormat';
import { deriveSessionCardState, hasOpenShift } from './sessionState';
import './DashboardPage.css';

/**
 * Current open shift(s) card.
 *
 * Shows the open shift(s) — today's, or shifts left open on an earlier day —
 * with a "Close & reconcile" link per closable shift, or the "No open shift"
 * state with a "Start shift" call-to-action.
 *
 * The status label and the call-to-action are chosen from ONE derived state
 * (`deriveSessionCardState`, see `sessionState.ts`), so the card can never say
 * "No open shift" while offering to close a shift. An unclosed shift is open
 * whichever business day it started: that is the same rule the Sales guard and
 * the Close screen apply through `/api/sessions/current/`.
 *
 * The dashboard is available to every authenticated role: managers and admins
 * see shifts on all registers, while cashiers see only registers they may
 * operate (`IsDashboardReader` requires only authentication).
 *
 * Sessions are closed MANUALLY only, so a shift left open at midnight is
 * listed here (never auto-closed, never silently hidden) until someone closes
 * it.
 *
 * Rows only offer the close link when the server says `can_close` (the
 * register-access rule the close endpoint enforces); a shift the caller may
 * not operate is still listed, but read-only.
 */

/** One reminder for the whole card — shifts never close on their own. */
const MANUAL_CLOSE_REMINDER =
  'Shifts stay open — even overnight — until a cashier, manager, or admin ' +
  'closes and reconciles them; they never close automatically at midnight.';

/** Main label for earlier-day shifts, singular/plural. */
function carryoverLabel(count: number): string {
  return count === 1
    ? 'Open shift from an earlier day'
    : `${count} open shifts from earlier days`;
}

function singleSessionRow(session: DashboardOpenSession, businessTimezone?: string | null) {
  const openedLabel = formatDateTime(
    session.opened_at_local,
    businessTimezone,
  );
  const openers = (session.cashiers ?? []).slice().sort().join(', ');
  return (
    <div className="dashboard-session-header">
      <span className="mm-icon-tile mm-icon-tile--success">
        <Icon name="close" size={22} />
      </span>
      <div className="dashboard-session-title-wrapper">
        <h2 className="dashboard-session-title">Open since {openedLabel}</h2>
        <p className="mm-muted dashboard-session-subtitle">
          Register {session.register_name}
          {session.opened_by?.username
            ? ` · Opener ${session.opened_by.username}`
            : ''}
          {openers ? ` · Cashiers ${openers}` : ''}
          {session.starting_cash
            ? ` · Starting cash ${formatMoney(session.starting_cash)}`
            : ''}
        </p>
      </div>
      {session.can_close !== false && (
        <a
          className="mm-btn mm-btn--sm dashboard-session-close"
          href={`/close?session=${session.session_id}`}
        >
          Close &amp; reconcile
        </a>
      )}
    </div>
  );
}

function previousDaySessionRow(
  session: DashboardOpenSession,
  today: string,
  businessTimezone?: string | null,
) {
  const openedLabel = formatDateTime(session.opened_at_local, businessTimezone);
  const age = businessDayDifference(session.business_day, today);
  return (
    <li key={session.session_id} className="dashboard-session-stale-item">
      <div className="dashboard-session-stale-text">
        <span className="dashboard-session-stale-register">
          Register {session.register_name}
        </span>
        <span className="mm-muted dashboard-session-stale-meta">
          Business day {session.business_day} · opened {openedLabel}
          {age > 0 ? ` · ${daysLabel(age)} ago` : ''}
          {session.opened_by?.username
            ? ` · Opener ${session.opened_by.username}`
            : ''}
        </span>
      </div>
      {session.can_close !== false && (
        <a
          className="mm-btn mm-btn--sm dashboard-session-close-link"
          href={`/close?session=${session.session_id}`}
        >
          Close &amp; reconcile
        </a>
      )}
    </li>
  );
}

export function SessionSummaryCard({
  session,
  loading,
  error,
  onRetry,
  businessTimezone,
}: {
  session: DashboardSession | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  /** IANA zone name used to format the "open since" wall clock (S2). */
  businessTimezone?: string | null;
}) {
  const state = deriveSessionCardState({ session, loading, error });
  const today = session?.business_day ?? '';

  if (state.kind === 'error') {
    return (
      <section className="mm-card dashboard-session" role="alert">
        <p className="dashboard-session-error">
          Could not load the current session.
        </p>
        <button type="button" className="mm-btn mm-btn--sm" onClick={onRetry}>
          Retry
        </button>
      </section>
    );
  }

  if (state.kind === 'loading') {
    return (
      <section className="mm-card dashboard-session" aria-busy="true">
        <div className="dashboard-session-header">
          <span className="mm-icon-tile mm-icon-tile--success">
            <Icon name="close" size={22} />
          </span>
          <div className="dashboard-session-title-wrapper">
            <span className="dashboard-session-skeleton" aria-hidden="true" />
          </div>
        </div>
      </section>
    );
  }

  const previousDaySessions =
    state.kind === 'no-session' ? [] : state.previousDaySessions;

  return (
    <section
      className="mm-card dashboard-session"
      data-session-state={state.kind}
      aria-label={hasOpenShift(state) ? 'Open shifts' : 'Register sessions'}
    >
      {state.kind === 'no-session' && (
        <div className="dashboard-session-header">
          <span className="mm-icon-tile">
            <Icon name="close" size={22} />
          </span>
          <div className="dashboard-session-title-wrapper">
            <h2 className="dashboard-session-title">No open shift</h2>
            <p className="mm-muted dashboard-session-subtitle">
              Open a register to start selling.
            </p>
          </div>
          {/*
            The starting-cash flow belongs to the session guard: /sales renders
            RequireOpenSession, which opens the "Start your shift" dialog when
            no shift is open and POSTs it on submit. Linking there reuses that
            one flow instead of growing a second modal with its own validation.
          */}
          <a className="mm-btn mm-btn--sm dashboard-session-start" href="/sales">
            Start shift
          </a>
        </div>
      )}

      {state.kind === 'carryover-only' && (
        <div className="dashboard-session-header">
          <span className="mm-icon-tile">
            <Icon name="close" size={22} />
          </span>
          <div className="dashboard-session-title-wrapper">
            <h2 className="dashboard-session-title">
              {carryoverLabel(state.previousDaySessions.length)}
            </h2>
            <p className="mm-muted dashboard-session-subtitle">
              {state.previousDaySessions.length === 1
                ? 'Close and reconcile it below.'
                : 'Close and reconcile them below.'}
            </p>
          </div>
        </div>
      )}

      {state.kind === 'open-current' &&
        (state.sessions.length === 1 ? (
          singleSessionRow(state.sessions[0], businessTimezone)
        ) : (
          <>
            <div className="dashboard-session-header">
              <span className="mm-icon-tile mm-icon-tile--success">
                <Icon name="close" size={22} />
              </span>
              <div className="dashboard-session-title-wrapper">
                <h2 className="dashboard-session-title">
                  {state.sessions.length} open shifts
                </h2>
                <p className="mm-muted dashboard-session-subtitle">
                  Across {state.sessions.length} registers
                </p>
              </div>
            </div>
            <ul className="dashboard-session-list">
              {state.sessions.map((s) => (
                <li key={s.session_id} className="dashboard-session-list-item">
                  {singleSessionRow(s, businessTimezone)}
                </li>
              ))}
            </ul>
          </>
        ))}

      {previousDaySessions.length > 0 && (
        <div className="dashboard-session-stale">
          {/* In the carryover-only state the card's main label already names
              these shifts, so only the mixed state needs a list heading. */}
          {state.kind === 'open-current' && (
            <h3 className="dashboard-session-stale-title">
              {carryoverLabel(previousDaySessions.length)}
            </h3>
          )}
          <ul className="dashboard-session-stale-list">
            {previousDaySessions.map((s) =>
              previousDaySessionRow(s, today, businessTimezone),
            )}
          </ul>
        </div>
      )}

      {hasOpenShift(state) && (
        <p className="dashboard-session-hint">{MANUAL_CLOSE_REMINDER}</p>
      )}
    </section>
  );
}
