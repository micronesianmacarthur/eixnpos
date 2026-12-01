// @vitest-environment jsdom
/**
 * Component tests for SessionSummaryCard — the dashboard's open-shift card.
 *
 * The card must read one derived session state and drive BOTH the status label
 * and the call-to-action from it. The defect these tests pin: a shift left open
 * on an earlier business day made the card print "No open shift" while it also
 * rendered that shift's "Close & reconcile" link, even though the Sales and
 * Close screens treat the same shift as open.
 *
 * Sessions are closed manually only, so the card must never imply an automatic
 * close. The component takes the session payload as a prop, so these are pure
 * render assertions and make no network calls.
 */
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '@testing-library/jest-dom/vitest'

import { SessionSummaryCard } from '../../src/SessionSummaryCard'
import { businessDayDifference, daysLabel } from '../../src/dashboardFormat'
import type { DashboardOpenSession, DashboardSession } from '../../src/DashboardTypes'

afterEach(() => {
  cleanup()
})

function openSession(overrides: Partial<DashboardOpenSession> = {}): DashboardOpenSession {
  const openedBy = { id: 3, username: 'jane', role: 'cashier' }
  return {
    session_id: 7,
    register_name: 'Front',
    opened_at: '2026-11-24T07:00:00+11:00',
    opened_at_local: '2026-11-24T07:00:00+11:00',
    started_at: '2026-11-24T07:00:00+11:00',
    started_at_local: '2026-11-24T07:00:00+11:00',
    business_day: '2026-11-24',
    register: { id: 1, name: 'Front', identifier: 'REG-1' },
    opened_by: openedBy,
    cashier: openedBy,
    cashiers: ['jane'],
    starting_cash: '100.00',
    can_close: true,
    ...overrides,
  }
}

function payload(overrides: Partial<DashboardSession> = {}): DashboardSession {
  return {
    open: false,
    count: 0,
    business_day: '2026-11-24',
    sessions: [],
    session: { open: false },
    previous_day_sessions: [],
    previous_day_count: 0,
    ...overrides,
  }
}

function staleSession(overrides: Partial<DashboardOpenSession> = {}): DashboardOpenSession {
  return openSession({
    session_id: 11,
    business_day: '2026-11-23',
    opened_at: '2026-11-23T22:00:00+11:00',
    opened_at_local: '2026-11-23T22:00:00+11:00',
    ...overrides,
  })
}

function renderCard(
  session: DashboardSession | null,
  { loading = false, error = null }: { loading?: boolean; error?: string | null } = {},
) {
  return render(
    <SessionSummaryCard
      session={session}
      loading={loading}
      error={error}
      onRetry={vi.fn()}
      businessTimezone="Pacific/Noumea"
    />,
  )
}

/**
 * The invariant the whole fix exists for: the card never claims there is no
 * open shift in the same view that offers to close one.
 */
function expectLabelAndCtaAgree() {
  const saysNoShift = screen.queryByText('No open shift') !== null
  const offersClose =
    screen.queryAllByRole('link', { name: 'Close & reconcile' }).length > 0
  expect(
    saysNoShift && offersClose,
    '"No open shift" and "Close & reconcile" must never render together',
  ).toBe(false)
}

describe('business day helpers', () => {
  it('counts whole calendar days between business-day strings', () => {
    expect(businessDayDifference('2026-11-23', '2026-11-24')).toBe(1)
    expect(businessDayDifference('2026-11-20', '2026-11-24')).toBe(4)
    expect(businessDayDifference('2026-11-24', '2026-11-24')).toBe(0)
    expect(businessDayDifference('not-a-date', '2026-11-24')).toBe(0)
  })

  it('pluralises the day label', () => {
    expect(daysLabel(0)).toBe('0 days')
    expect(daysLabel(1)).toBe('1 day')
    expect(daysLabel(3)).toBe('3 days')
  })
})

describe('SessionSummaryCard — no session', () => {
  it('shows "No open shift" with the Start shift CTA and no close action', () => {
    const { container } = renderCard(payload())

    expect(container.querySelector('[data-session-state]')).toHaveAttribute(
      'data-session-state',
      'no-session',
    )
    expect(screen.getByText('No open shift')).toBeInTheDocument()
    expect(screen.getByText('Open a register to start selling.')).toBeInTheDocument()

    // The CTA enters the same starting-cash flow the Sales guard owns.
    expect(screen.getByRole('link', { name: 'Start shift' })).toHaveAttribute(
      'href',
      '/sales',
    )
    expect(screen.queryByRole('link', { name: 'Close & reconcile' })).not.toBeInTheDocument()
    expect(screen.queryByText(/earlier day/)).not.toBeInTheDocument()
    expect(screen.queryByText(/never close automatically/)).not.toBeInTheDocument()
    expectLabelAndCtaAgree()
  })
})

describe('SessionSummaryCard — open today', () => {
  it('shows "Open since" and the close link, never the start CTA', () => {
    renderCard(payload({ open: true, count: 1, sessions: [openSession()] }))

    expect(screen.getByText(/Open since/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Close & reconcile' })).toHaveAttribute(
      'href',
      '/close?session=7',
    )
    expect(screen.getByText(/never close automatically at midnight/)).toBeInTheDocument()
    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Start shift' })).not.toBeInTheDocument()
    expectLabelAndCtaAgree()
  })

  it('lists one row per open register when several shifts are open', () => {
    renderCard(
      payload({
        open: true,
        count: 2,
        sessions: [
          openSession({ session_id: 7, register_name: 'Front' }),
          openSession({ session_id: 8, register_name: 'Back', register: { id: 2, name: 'Back', identifier: 'REG-2' } }),
        ],
      }),
    )

    expect(screen.getByText('2 open shifts')).toBeInTheDocument()
    expect(screen.getByText('Across 2 registers')).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: 'Close & reconcile' })
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '/close?session=7',
      '/close?session=8',
    ])
    expectLabelAndCtaAgree()
  })

  it('lists a shift the caller cannot close without offering the link', () => {
    renderCard(
      payload({
        open: true,
        count: 1,
        sessions: [openSession({ can_close: false })],
      }),
    )

    // Closability gates the CTA only — never the open label.
    expect(screen.getByText(/Open since/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Close & reconcile' })).not.toBeInTheDocument()
    expectLabelAndCtaAgree()
  })
})

describe('SessionSummaryCard — shift carried over from an earlier day', () => {
  it('renders the open label and close link instead of "No open shift"', () => {
    const { container } = renderCard(
      payload({
        open: true,
        count: 0,
        previous_day_sessions: [staleSession()],
        previous_day_count: 1,
      }),
    )

    expect(container.querySelector('[data-session-state]')).toHaveAttribute(
      'data-session-state',
      'carryover-only',
    )
    expect(screen.getByText('Open shift from an earlier day')).toBeInTheDocument()
    expect(screen.getByText('Close and reconcile it below.')).toBeInTheDocument()
    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Start shift' })).not.toBeInTheDocument()

    expect(screen.getByText('Register Front')).toBeInTheDocument()
    expect(screen.getByText(/Business day 2026-11-23/)).toBeInTheDocument()
    expect(screen.getByText(/1 day ago/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Close & reconcile' })).toHaveAttribute(
      'href',
      '/close?session=11',
    )
    expect(screen.getByText(/never close automatically at midnight/)).toBeInTheDocument()
    expectLabelAndCtaAgree()
  })

  it('derives the state from the lists even if the payload still says open:false', () => {
    // Older servers reported open:false for this state. The card must not fall
    // back to "No open shift" just because the summary flag is wrong.
    renderCard(
      payload({
        open: false,
        previous_day_sessions: [staleSession()],
        previous_day_count: 1,
      }),
    )

    expect(screen.getByText('Open shift from an earlier day')).toBeInTheDocument()
    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
    expectLabelAndCtaAgree()
  })

  it('pluralises multiple carryovers with one close link each', () => {
    renderCard(
      payload({
        open: true,
        previous_day_sessions: [
          staleSession({ session_id: 11, register_name: 'Front', business_day: '2026-11-22' }),
          staleSession({ session_id: 12, register_name: 'Back', business_day: '2026-11-23' }),
        ],
        previous_day_count: 2,
      }),
    )

    expect(screen.getByText('2 open shifts from earlier days')).toBeInTheDocument()
    expect(screen.getByText('Close and reconcile them below.')).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: 'Close & reconcile' })
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '/close?session=11',
      '/close?session=12',
    ])
    expect(screen.getByText(/2 days ago/)).toBeInTheDocument()
    expect(screen.getByText(/1 day ago/)).toBeInTheDocument()
    expectLabelAndCtaAgree()
  })
})

describe('SessionSummaryCard — today and an earlier-day carryover', () => {
  it('shows today’s shift plus the earlier-day list and both close links', () => {
    renderCard(
      payload({
        open: true,
        count: 1,
        sessions: [openSession()],
        previous_day_sessions: [staleSession()],
        previous_day_count: 1,
      }),
    )

    expect(screen.getByText(/Open since/)).toBeInTheDocument()
    // One heading for the carryover list, distinct from today's rows.
    expect(screen.getByText('Open shift from an earlier day')).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: 'Close & reconcile' })
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '/close?session=7',
      '/close?session=11',
    ])
    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
    expectLabelAndCtaAgree()
  })
})

describe('SessionSummaryCard — loading and error', () => {
  it('shows a busy skeleton while the first load is in flight', () => {
    const { container } = renderCard(null, { loading: true })

    expect(container.querySelector('[aria-busy="true"]')).not.toBeNull()
    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
  })

  it('shows the load error with a retry action', () => {
    renderCard(null, { error: 'Could not load the current session.' })

    expect(screen.getByText('Could not load the current session.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
  })
})
