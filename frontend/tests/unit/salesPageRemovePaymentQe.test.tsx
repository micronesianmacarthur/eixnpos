// @vitest-environment jsdom
/**
 * QE gap tests for the recorded-payment remove control (complements
 * salesPageRemovePayment.test.tsx):
 *
 * - while a removal is in flight every remove control is disabled, so a
 *   double-click cannot fire two DELETEs against the same tender set;
 * - a sale that is no longer open renders no remove control at all (the
 *   backend 403/400s it, but the UI must not offer the action).
 *
 * Network and auth are mocked exactly like the parent module.
 */
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '@testing-library/jest-dom/vitest'

import { ApiError, apiFetch } from '../../src/api'
import SalesPage from '../../src/SalesPage'

vi.mock('../../src/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../src/api')>()
  return { ...actual, apiFetch: vi.fn() }
})

const currentRole = vi.hoisted(() => ({ value: 'cashier' as string }))
vi.mock('../../src/authContext', () => ({
  useAuth: () => ({
    me: { user: { role: currentRole.value, username: 'jane' }, business_timezone: 'UTC' },
    setMe: () => {},
  }),
}))

const mockedFetch = vi.mocked(apiFetch)

const PRODUCT = {
  id: 3,
  name: 'Widget',
  price: '10.00',
  quantity: 50,
  is_low_stock: false,
  non_stock: false,
  active: true,
}

type TestPayment = {
  id: number
  method: string
  amount: string
  tendered: string | null
  change_due: string
  manager_approved: boolean
  voided?: boolean
}

function makeSale(payments: TestPayment[], status = 'open') {
  return {
    id: 55,
    number: 2001,
    cashier: 1,
    cashier_username: 'jane',
    customer: null,
    status,
    subtotal: '20.00',
    discount_total: '0.00',
    total: '20.00',
    lines: [
      {
        id: 71,
        product: PRODUCT.id,
        product_name: PRODUCT.name,
        quantity: 2,
        unit_price: '10.00',
        discount_type: 'none',
        discount_value: '0.00',
        discount_amount: '0.00',
        line_total: '20.00',
      },
    ],
    payments,
    note: '',
    needs_review: false,
    created_at: '2026-01-01T10:00:00Z',
    completed_at: null,
  }
}

const CASH_10: TestPayment = {
  id: 1, method: 'cash', amount: '10.00', tendered: '10.00',
  change_due: '0.00', manager_approved: false,
}
const CARD_10: TestPayment = {
  id: 2, method: 'card', amount: '10.00', tendered: null,
  change_due: '0.00', manager_approved: false,
}

const UNROUTED = 500

/**
 * Route apiFetch by `METHOD path`. When `gateDelete` is set the DELETE handler
 * parks on a deferred promise the test resolves manually, so the in-flight
 * state can be observed.
 */
function installApi(opts: { payments?: TestPayment[]; status?: string } = {}) {
  const deleteCalls: { url: string; resolve: (sale: ReturnType<typeof makeSale>) => void }[] = []

  mockedFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
    const method = (init?.method ?? 'GET').toUpperCase()
    const key = `${method} ${url}`

    if (key === 'GET /api/products/') return [PRODUCT]
    if (key === 'GET /api/customers/') return []
    if (key === 'GET /api/business/') return {}
    if (key === 'POST /api/sales/') return makeSale(opts.payments ?? [CASH_10, CARD_10], opts.status)
    if (key === 'GET /api/sales/55/') return makeSale(opts.payments ?? [CASH_10, CARD_10], opts.status)
    if (method === 'PATCH' && url.startsWith('/api/sales/55/lines/')) return {}
    if (method === 'DELETE' && url.startsWith('/api/sales/55/payments/')) {
      return new Promise((resolve) => {
        deleteCalls.push({
          url,
          resolve: () => {
            const paymentId = Number(url.split('/').filter(Boolean).pop())
            const sale = makeSale(
              (opts.payments ?? [CASH_10, CARD_10]).map((p) =>
                p.id === paymentId ? { ...p, voided: true } : p,
              ),
            )
            resolve(sale)
          },
        })
      })
    }

    throw new ApiError(`unrouted request in test: ${key}`, UNROUTED)
  })

  return { deleteCalls }
}

async function renderWithSale() {
  render(
    <MemoryRouter>
      <SalesPage />
    </MemoryRouter>,
  )
  const user = userEvent.setup()
  const productCard = (await screen.findAllByRole('button', { name: new RegExp(PRODUCT.name) }))
    .find((btn) => btn.querySelector('.product-name')?.textContent === PRODUCT.name)!
  await user.click(productCard)
  await screen.findByText('Recorded payments')
  return { user }
}

beforeEach(() => {
  currentRole.value = 'cashier'
  mockedFetch.mockReset()
})

afterEach(() => {
  cleanup()
})

describe('SalesPage — remove control in-flight and state gating', () => {
  it('disables every remove control while a removal is in flight', async () => {
    const api = installApi()
    const { user } = await renderWithSale()

    await user.click(screen.getByRole('button', { name: 'Remove cash payment of $10.00' }))

    // The clicked control shows the in-flight marker; the other one is
    // disabled so a second click cannot fire a concurrent DELETE.
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Remove cash payment of $10.00' })).toHaveTextContent('…'),
    )
    expect(screen.getByRole('button', { name: 'Remove card payment of $10.00' })).toBeDisabled()
    expect(api.deleteCalls).toHaveLength(1)

    api.deleteCalls[0].resolve()

    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Remove card payment of $10.00' })).toBeEnabled(),
    )
  })

  it('offers no remove control once the sale is no longer open', async () => {
    installApi({ payments: [CASH_10, CARD_10], status: 'completed' })
    await renderWithSale()

    expect(screen.queryByRole('button', { name: /^Remove .* payment of/ })).not.toBeInTheDocument()
  })
})
