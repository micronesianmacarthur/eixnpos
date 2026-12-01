/**
 * Unit tests for the dashboard Session card's single state selector.
 *
 * These pin the derivation itself (not the markup): one state per payload, and
 * an unclosed earlier-day shift makes the state an OPEN one. The component
 * derives both its label and its call-to-action from `kind`, so a wrong state
 * here is exactly how the "No open shift" + "Close & reconcile" contradiction
 * comes back.
 */
import { describe, expect, it } from 'vitest'

import { deriveSessionCardState, hasOpenShift } from '../../src/sessionState'
import type { DashboardOpenSession, DashboardSession } from '../../src/DashboardTypes'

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

const derive = (session: DashboardSession | null, loading = false, error: string | null = null) =>
  deriveSessionCardState({ session, loading, error })

describe('deriveSessionCardState', () => {
  it('has no session when both lists are empty', () => {
    const state = derive(payload())
    expect(state.kind).toBe('no-session')
    expect(hasOpenShift(state)).toBe(false)
  })

  it("treats an earlier-day unclosed shift as open (never 'no-session')", () => {
    const state = derive(payload({ previous_day_sessions: [openSession()] }))
    expect(state.kind).toBe('carryover-only')
    expect(hasOpenShift(state)).toBe(true)
  })

  it('keeps today’s shift and the carryover list together', () => {
    const state = derive(
      payload({
        open: true,
        sessions: [openSession()],
        previous_day_sessions: [openSession({ session_id: 11 })],
      }),
    )
    expect(state.kind).toBe('open-current')
    if (state.kind !== 'open-current') throw new Error('unreachable')
    expect(state.sessions).toHaveLength(1)
    expect(state.previousDaySessions).toHaveLength(1)
  })

  it('ignores the legacy today-only `open` flag when deriving', () => {
    // A stale payload may still say open:false for a carried-over shift.
    expect(derive(payload({ open: false, previous_day_sessions: [openSession()] })).kind)
      .toBe('carryover-only')
    expect(derive(payload({ open: true, sessions: [openSession()] })).kind)
      .toBe('open-current')
  })

  it('reports an error only when there is no usable payload', () => {
    expect(derive(null, false, 'boom').kind).toBe('error')
    // With data already on screen a refresh error must not blank the card.
    expect(derive(payload(), false, 'boom').kind).toBe('no-session')
  })

  it('shows the loading skeleton while a load is in flight', () => {
    expect(derive(null, true).kind).toBe('loading')
    expect(derive(payload({ open: true, sessions: [openSession()] }), true).kind).toBe('loading')
  })
})
