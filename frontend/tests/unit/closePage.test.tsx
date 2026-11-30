// @vitest-environment jsdom
/**
 * Component tests for ClosePage's session resolution.
 *
 * `/close?session=<id>` targets one specific shift (the dashboard's per-shift
 * "Close & reconcile" links); without the param the page must keep resolving
 * the caller's default register/day via `GET /api/sessions/current/`. These
 * tests pin that split, the close POST target, and the failure path for a
 * shift the caller may not operate — all through the mocked network layer, so
 * they assert exactly which endpoints the page talks to.
 */
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '@testing-library/jest-dom/vitest'

import { ApiError, apiFetch } from '../../src/api'
import ClosePage from '../../src/ClosePage'

// ClosePage formats the closed timestamp in the business zone; auth is
// provided by context in the app, so stub the hook for this render.
vi.mock('../../src/authContext', () => ({
  useAuth: () => ({
    me: {
      user: { id: 3, username: 'jane', role: 'cashier' },
      business_timezone: 'Pacific/Noumea',
    },
    setMe: () => {},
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

/** Wire shape of `GET /api/sessions/<id>/` (the fields ClosePage reads). */
function sessionDetail(overrides: Record<string, unknown> = {}) {
  return {
    id: 42,
    cashier: 3,
    starting_cash: '100.00',
    status: 'open',
    opened_at: '2026-11-23T08:00:00+11:00',
    closed_at: null,
    business_day: '2026-11-23',
    cash_counts: {},
    cash_removed: '0.00',
    expected_cash: '0.00',
    counted_cash: '0.00',
    variance: '0.00',
    sales_total: '0.00',
    notes: '',
    ...overrides,
  }
}

/** Minimal `GET /api/sessions/<id>/summary/` payload. */
function sessionSummary(id: number) {
  return {
    session: {
      id,
      cashier: 'jane',
      status: 'open',
      opened_at: '2026-11-23T08:00:00+11:00',
      closed_at: null,
    },
    summary: {
      sale_count: 0,
      item_count: 0,
      gross_sales: '0.00',
      discounts: '0.00',
      tax_total: '0.00',
      revenue: '0.00',
      cost_of_goods: '0.00',
      profit_loss: '0.00',
      profit_margin: null,
      by_payment: { cash: '0.00' },
      by_category: {},
    },
    warnings: {},
  }
}

// Route requests by "METHOD url", like the real backend would.
function routeFetch(routes: Record<string, unknown | (() => unknown)>) {
  mockedFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
    const method = (init?.method ?? 'GET').toUpperCase()
    const key = `${method} ${url}`
    if (!(key in routes)) {
      throw new ApiError(`unrouted request in test: ${key}`, 500, undefined)
    }
    const handler = routes[key]
    return typeof handler === 'function' ? (handler as () => unknown)() : handler
  })
}

function renderPage(entry: string) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <ClosePage />
    </MemoryRouter>,
  )
}

describe('ClosePage — ?session=<id> resolution', () => {
  it('resolves the clicked shift by id and never asks for the default register', async () => {
    routeFetch({
      'GET /api/sessions/42/': sessionDetail(),
      'GET /api/sessions/42/summary/': sessionSummary(42),
    })
    renderPage('/close?session=42')

    expect(await screen.findByRole('heading', { name: 'Count cash' })).toBeInTheDocument()
    // The drawer opens on the clicked shift's own business day.
    expect(screen.getByText(/business day 2026-11-23/)).toBeInTheDocument()
    expect(mockedFetch).toHaveBeenCalledWith('/api/sessions/42/')
    expect(mockedFetch.mock.calls.map(([path]) => path)).not.toContain(
      '/api/sessions/current/',
    )
  })

  it('keeps the current-session default-register resolution without the param', async () => {
    routeFetch({
      'GET /api/sessions/current/': { open: true, sessionId: '7' },
      'GET /api/sessions/7/': sessionDetail({ id: 7, business_day: '2026-11-24' }),
      'GET /api/sessions/7/summary/': sessionSummary(7),
    })
    renderPage('/close')

    expect(await screen.findByRole('heading', { name: 'Count cash' })).toBeInTheDocument()
    expect(mockedFetch).toHaveBeenCalledWith('/api/sessions/current/')
    expect(mockedFetch).toHaveBeenCalledWith('/api/sessions/7/')
  })

  it('shows the empty state when the default register has no open shift', async () => {
    routeFetch({
      'GET /api/sessions/current/': { open: false },
    })
    renderPage('/close')

    expect(await screen.findByText('No session to close')).toBeInTheDocument()
    expect(mockedFetch.mock.calls.map(([path]) => path)).toEqual(['/api/sessions/current/'])
  })
})

describe('ClosePage — close action target', () => {
  it('POSTs to the clicked shift’s close endpoint with the entered counts', async () => {
    const user = userEvent.setup()
    routeFetch({
      'GET /api/sessions/42/': sessionDetail(),
      'GET /api/sessions/42/summary/': sessionSummary(42),
      'POST /api/sessions/42/close/': sessionDetail({ status: 'closed' }),
    })
    renderPage('/close?session=42')

    await screen.findByRole('heading', { name: 'Count cash' })
    const ones = screen.getByLabelText('Ones')
    await user.clear(ones)
    await user.type(ones, '3')

    await user.click(screen.getByRole('button', { name: 'Continue to Summary' }))
    await user.click(screen.getByRole('button', { name: 'Continue to Close & Backup' }))
    await user.click(
      screen.getByRole('button', { name: 'Close Session & Print Z-Report' }),
    )

    expect(await screen.findByText(/Session closed\./)).toBeInTheDocument()

    const closeCall = mockedFetch.mock.calls.find(
      ([path, init]) =>
        path === '/api/sessions/42/close/' && (init?.method ?? 'GET') === 'POST',
    )
    expect(closeCall).toBeDefined()
    const body = JSON.parse(String(closeCall?.[1]?.body)) as {
      counts: Record<string, number>
    }
    // The counts object is unchanged in shape: every denomination is present
    // and only the one the user edited is non-zero.
    expect(Object.keys(body.counts)).toHaveLength(14)
    expect(body.counts.ones).toBe(3)
    expect(body.counts.pennies).toBe(0)
    expect(body.counts.hundreds).toBe(0)
  })
})

describe('ClosePage — forbidden / invalid target', () => {
  it('shows a clean error when the targeted shift is not available to the caller', async () => {
    routeFetch({
      'GET /api/sessions/99/': () => {
        throw new ApiError('No Session matches the given query.', 404, undefined)
      },
    })
    renderPage('/close?session=99')

    expect(
      await screen.findByRole('heading', { name: 'Could not load the session' }),
    ).toBeInTheDocument()
    expect(
      screen.queryByRole('button', { name: 'Close Session & Print Z-Report' }),
    ).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to dashboard' })).toHaveAttribute(
      'href',
      '/',
    )
  })

  it('rejects a non-numeric session param without calling the API', async () => {
    renderPage('/close?session=not-a-number')

    expect(
      await screen.findByRole('heading', { name: 'Could not load the session' }),
    ).toBeInTheDocument()
    expect(screen.getByText(/not valid/)).toBeInTheDocument()
    expect(mockedFetch).not.toHaveBeenCalled()
  })
})
