// @vitest-environment jsdom
/**
 * QE regression matrix for the dashboard Session card state/CTA contract.
 *
 * This file pins the FULL state matrix — every state from the canonical
 * lifecycle (no session, shift open today pending close, earlier-day
 * carryover, today + carryover, closed shift, loading, error) — and asserts
 * for each state BOTH the rendered status label AND the presence/absence of
 * the two call-to-actions:
 *
 *   - "No open shift" may ONLY appear together with "Start shift".
 *   - "Close & reconcile" may ONLY appear when "No open shift" does NOT.
 *
 * The contradiction these tests trap: an unclosed earlier-day shift rendered
 * "No open shift" above its own "Close & reconcile" link, because the card
 * asked the today-scoped `open` flag while Sales/Close treat a carried-over
 * shift as open via `GET /api/sessions/current/`. Every state below asserts
 * both halves of that contract so it cannot come back on either side.
 */
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '@testing-library/jest-dom/vitest'

import { apiFetch } from '../../src/api'
import { RequireOpenSession } from '../../src/RequireOpenSession'
import { SessionSummaryCard } from '../../src/SessionSummaryCard'
import { currentSession } from '../../src/session'
import type { DashboardOpenSession, DashboardSession } from '../../src/DashboardTypes'

vi.mock('../../src/authContext', () => ({
  useAuth: () => ({
    me: {
      user: { id: 3, username: 'jane', role: 'cashier' },
      business_timezone: 'Pacific/Noumea',
    },
    setMe: () => {},
    loading: false,
  }),
}))

vi.mock('../../src/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../src/api')>()
  return { ...actual, apiFetch: vi.fn() }
})

const mockedFetch = vi.mocked(apiFetch)

afterEach(() => {
  cleanup()
  mockedFetch.mockReset()
})

/** One unclosed shift row, the shape the dashboard payload carries. */
function openSession(
  overrides: Partial<DashboardOpenSession> = {},
): DashboardOpenSession {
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

/** A shift left open on an earlier business day — the bug's fixture. */
function carryoverSession(
  overrides: Partial<DashboardOpenSession> = {},
): DashboardOpenSession {
  return openSession({
    session_id: 11,
    business_day: '2026-11-23',
    opened_at: '2026-11-23T22:00:00+11:00',
    opened_at_local: '2026-11-23T22:00:00+11:00',
    ...overrides,
  })
}

function payload(
  overrides: Partial<DashboardSession> = {},
): DashboardSession {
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
 * The invariant: label and CTA can never contradict each other.
 * Each matrix row calls this after its specific assertions.
 */
function expectNeverContradictory() {
  const saysNoShift = screen.queryByText('No open shift') !== null
  const startCta = screen.queryByRole('link', { name: 'Start shift' })
  const closeCtas = screen.queryAllByRole('link', { name: 'Close & reconcile' })

  expect(saysNoShift && closeCtas.length > 0, '"No open shift" and "Close & reconcile" rendered together').toBe(false)
  if (saysNoShift) {
    expect(startCta, '"No open shift" must always come with a Start shift CTA').not.toBeNull()
    expect(closeCtas, '"No open shift" must not come with close links').toHaveLength(0)
  } else {
    expect(startCta, 'an open state must never offer to start a second shift').toBeNull()
    expect(closeCtas.length, 'an open state must offer to close the shift').toBeGreaterThan(0)
  }
}

describe('Session card state/CTA matrix', () => {
  it('state "no-session": "No open shift" label with the Start shift CTA and no close CTA', () => {
    renderCard(payload())

    expect(screen.getByText('No open shift')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Start shift' })).toHaveAttribute('href', '/sales')
    expect(screen.queryByRole('link', { name: 'Close & reconcile' })).not.toBeInTheDocument()
    expectNeverContradictory()
  })

  it('state "closed": a shift closed after opening renders exactly like no-session', () => {
    // After a manual close nothing is open anywhere: both lists are empty.
    renderCard(payload({ open: false, count: 0 }))

    expect(screen.getByText('No open shift')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Start shift' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Close & reconcile' })).not.toBeInTheDocument()
    expectNeverContradictory()
  })

  it('state "open-current" (pending close): "Open since" label with Close & reconcile and no Start CTA', () => {
    renderCard(payload({ open: true, count: 1, sessions: [openSession()] }))

    expect(screen.getByText(/Open since/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Close & reconcile' })).toHaveAttribute(
      'href',
      '/close?session=7',
    )
    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Start shift' })).not.toBeInTheDocument()
    expectNeverContradictory()
  })

  it('state "carryover-only": an active carryover shift renders "Open shift from an earlier day" with Close & reconcile and never "No open shift"', () => {
    // BUG FIXTURE: a shift left open yesterday, unclosed. This exact render
    // used to print "No open shift" above the shift's own close link.
    renderCard(
      payload({
        open: true,
        count: 0,
        previous_day_sessions: [carryoverSession()],
        previous_day_count: 1,
      }),
    )

    expect(screen.getByText('Open shift from an earlier day')).toBeInTheDocument()
    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Start shift' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Close & reconcile' })).toHaveAttribute(
      'href',
      '/close?session=11',
    )
    expectNeverContradictory()
  })

  it('state "carryover-only" survives a legacy payload whose today-scoped open flag is stale false', () => {
    // The server used to summarize this state with open:false. The card must
    // derive from the unclosed lists, not the summary flag.
    renderCard(
      payload({
        open: false,
        previous_day_sessions: [carryoverSession()],
        previous_day_count: 1,
      }),
    )

    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Close & reconcile' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Start shift' })).not.toBeInTheDocument()
    expectNeverContradictory()
  })

  it('state "open-current + carryover": today\'s shift and an earlier-day shift both get close links and no "No open shift"', () => {
    renderCard(
      payload({
        open: true,
        count: 1,
        sessions: [openSession()],
        previous_day_sessions: [carryoverSession()],
        previous_day_count: 1,
      }),
    )

    expect(screen.getByText(/Open since/)).toBeInTheDocument()
    expect(screen.getByText('Open shift from an earlier day')).toBeInTheDocument()
    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Start shift' })).not.toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: 'Close & reconcile' })
    expect(links.map((l) => l.getAttribute('href'))).toEqual([
      '/close?session=7',
      '/close?session=11',
    ])
    expectNeverContradictory()
  })

  it('state "loading": the skeleton renders neither label nor either CTA', () => {
    renderCard(null, { loading: true })

    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Start shift' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Close & reconcile' })).not.toBeInTheDocument()
  })

  it('state "error": the retry error state renders neither label nor either CTA', () => {
    renderCard(null, { error: 'Could not load the current session.' })

    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Start shift' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Close & reconcile' })).not.toBeInTheDocument()
  })
})

describe('Dashboard card and Sales/Close derive the same state from the same fixture', () => {
  /**
   * ONE fixture, two consumers: the dashboard payload the card renders and
   * the `GET /api/sessions/current/` response the Sales guard and Close
   * screen resolve. Both must answer "is a shift open?" identically for the
   * same shift row — that agreement is what the fix restored.
   */
  function bugFixture(): { dashboard: DashboardSession; current: unknown } {
    const shift = carryoverSession()
    return {
      dashboard: payload({
        open: true,
        count: 0,
        previous_day_sessions: [shift],
        previous_day_count: 1,
      }),
      current: {
        open: true,
        sessionId: String(shift.session_id),
        startedAt: shift.opened_at,
        startingCash: shift.starting_cash,
        day: shift.business_day,
        carriedOver: true,
      },
    }
  }

  it('a carried-over fixture that shows the close link on the dashboard resolves open:true from /api/sessions/current/', async () => {
    const { dashboard, current } = bugFixture()

    mockedFetch.mockResolvedValue(current)
    const resolved = await currentSession()

    expect(mockedFetch).toHaveBeenCalledWith('/api/sessions/current/')
    expect(resolved.open).toBe(true)
    expect(resolved.carriedOver).toBe(true)
    expect(resolved.sessionId).toBe('11')

    // Same fixture through the card: the open state with the close link.
    renderCard(dashboard)
    expect(screen.queryByText('No open shift')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Close & reconcile' })).toBeInTheDocument()
    expectNeverContradictory()
  })

  it('the Sales guard renders the guarded screen, not the start-shift dialog, for the same carryover fixture', async () => {
    const { current } = bugFixture()
    mockedFetch.mockResolvedValue(current)

    render(
      <MemoryRouter initialEntries={['/sales']}>
        <Routes>
          <Route element={<RequireOpenSession />}>
            <Route path="/sales" element={<div>SALES SCREEN</div>} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )

    await waitFor(() => {
      expect(screen.getByText('SALES SCREEN')).toBeInTheDocument()
    })
    // No open shift would have offered the starting-cash dialog instead.
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByText('Start your shift')).not.toBeInTheDocument()
  })

  it('an empty fixture yields no-session on the card and open:false from /api/sessions/current/', async () => {
    const empty: DashboardSession = payload()
    mockedFetch.mockResolvedValue({ open: false })

    const resolved = await currentSession()
    expect(resolved.open).toBe(false)

    renderCard(empty)
    expect(screen.getByText('No open shift')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Start shift' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Close & reconcile' })).not.toBeInTheDocument()
    expectNeverContradictory()
  })
})
