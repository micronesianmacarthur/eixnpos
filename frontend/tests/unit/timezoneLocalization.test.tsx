// @vitest-environment jsdom
/**
 * Timestamp localization: a timestamp fetched by the API must render in the
 * business's configured IANA timezone, not the browser's zone.
 *
 * The unit suite pins the shared formatter directly; this component test pins
 * the wiring — the page reads `me.business_timezone` and both the sales table
 * tooltip and the receipt's "Date / Time" row switch zones with it.
 */
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '@testing-library/jest-dom/vitest'

import SalesManagerPage, { type Sale } from '../../src/SalesManagerPage'

// Auth is provided via context in the app; for component tests we stub the hook.
const currentTimezone = vi.hoisted(() => ({ value: 'UTC' as string }))
vi.mock('../../src/authContext', () => ({
  useAuth: () => ({
    me: {
      user: { id: 1, username: 'maya', role: 'admin' },
      business_timezone: currentTimezone.value,
    },
    setMe: () => {},
  }),
}))

// 2026-11-30T02:00:00Z is Nov 29 18:00 in America/Los_Angeles, Nov 30 02:00 UTC.
const INSTANT = '2026-11-30T02:00:00Z'

function sale(overrides: Partial<Sale> = {}): Sale {
  return {
    id: 1,
    number: 1001,
    cashier: 1,
    cashier_username: 'jane',
    customer: null,
    status: 'completed',
    subtotal: '50.00',
    discount_total: '0.00',
    total: '50.00',
    lines: [
      {
        id: 11,
        product: 1,
        product_name: 'Widget',
        quantity: 5,
        unit_price: '10.00',
        discount_type: 'none',
        discount_value: '0.00',
        discount_amount: '0.00',
        discount_authorizer: null,
        line_total: '50.00',
      },
    ],
    payments: [],
    note: '',
    needs_review: false,
    created_at: INSTANT,
    completed_at: INSTANT,
    ...overrides,
  }
}

function renderPage(initialSales: Sale[]) {
  return render(
    <MemoryRouter initialEntries={['/sales-manager']}>
      <SalesManagerPage initialSales={initialSales} />
    </MemoryRouter>,
  )
}

afterEach(() => {
  cleanup()
  currentTimezone.value = 'UTC'
})

describe('SalesManagerPage — timestamp localization', () => {
  it('renders the sales-table tooltip in the configured zone', () => {
    currentTimezone.value = 'America/Los_Angeles'
    const { container } = renderPage([sale()])

    const cell = container.querySelector('.sales-manager-created')
    expect(cell).not.toBeNull()
    expect(cell).toHaveAttribute('title', 'Nov 29, 2026, 6:00 PM')
  })

  it('falls back to UTC when the business has no usable zone', () => {
    currentTimezone.value = 'Mars/Olympus_Mons'
    const { container } = renderPage([sale()])

    expect(container.querySelector('.sales-manager-created')).toHaveAttribute(
      'title',
      'Nov 30, 2026, 2:00 AM',
    )
  })

  it('renders the receipt Date / Time row in the configured zone', async () => {
    currentTimezone.value = 'America/Los_Angeles'
    const user = userEvent.setup()
    renderPage([sale()])

    await user.click(screen.getByRole('button', { name: 'View details for sale 1001' }))
    const drawer = screen.getByTestId('sale-drawer')
    await user.click(within(drawer).getByRole('tab', { name: 'Receipt' }))

    expect(within(drawer).getByText('Nov 29, 2026, 6:00 PM')).toBeInTheDocument()
  })
})
