// @vitest-environment jsdom
/**
 * Component tests for removing a recorded payment from the cart panel
 * (frontend/src/SalesPage.tsx).
 *
 * Each recorded-payment row carries an `x` button. Cashier, manager and admin
 * all see it and can use it while the sale is open; the row disappears and the
 * recorded / remaining-balance / change figures recompute from the refreshed
 * sale the backend returns. The network layer and auth context are mocked, so
 * these tests are deterministic and make no real requests.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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

function makeSale(payments: TestPayment[]) {
  return {
    id: 55,
    number: 2001,
    cashier: 1,
    cashier_username: 'jane',
    customer: null,
    status: 'open',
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
 * Route apiFetch by `METHOD path`, serving a mutable sale object that the DELETE
 * handler rewrites exactly like the backend (row kept, flagged `voided`).
 */
function installApi(opts: { payments?: TestPayment[]; deleteError?: ApiError } = {}) {
  let sale = makeSale(opts.payments ?? [CASH_10, CARD_10])
  const deleteCalls: string[] = []

  mockedFetch.mockImplementation(async (url: string, init?: { method?: string }) => {
    const method = (init?.method ?? 'GET').toUpperCase()
    const key = `${method} ${url}`

    if (opts.deleteError && method === 'DELETE') throw opts.deleteError

    if (key === 'GET /api/products/') return [PRODUCT]
    if (key === 'GET /api/customers/') return []
    if (key === 'GET /api/business/') return {}
    if (key === 'POST /api/sales/') return sale
    if (key === 'GET /api/sales/55/') return sale
    if (method === 'PATCH' && url.startsWith('/api/sales/55/lines/')) return {}
    if (method === 'DELETE' && url.startsWith('/api/sales/55/payments/')) {
      deleteCalls.push(url)
      const paymentId = Number(url.split('/').filter(Boolean).pop())
      sale = {
        ...sale,
        payments: sale.payments.map((p) =>
          p.id === paymentId ? { ...p, voided: true } : p,
        ),
      }
      return sale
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
  // The cart shows the sale's line and its recorded payments.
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

describe('SalesPage — recorded payment removal control', () => {
  it('renders a remove button on every recorded-payment row for a cashier', async () => {
    installApi()
    await renderWithSale()

    const removeButtons = screen.getAllByRole('button', { name: /^Remove .* payment of/ })
    expect(removeButtons).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Remove cash payment of $10.00' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove card payment of $10.00' })).toBeInTheDocument()
  })

  it.each(['cashier', 'manager', 'admin'])('%s sees and can use the remove control', async (role) => {
    currentRole.value = role
    const api = installApi()
    const { user } = await renderWithSale()

    const button = screen.getByRole('button', { name: 'Remove cash payment of $10.00' })
    expect(button).toBeEnabled()
    await user.click(button)

    await waitFor(() => expect(api.deleteCalls).toEqual(['/api/sales/55/payments/1/']))
    await waitFor(() => expect(screen.getAllByRole('button', { name: /^Remove .* payment of/ })).toHaveLength(1))
  })

  it('hides the remove control from an authenticated user outside the POS roles', async () => {
    // The endpoint 403s any role outside cashier/manager/admin
    // (backend/sales/test_payment_removal.py: role='stock'). The UI must not
    // offer a control whose only possible outcome is that 403.
    currentRole.value = 'stock'
    installApi()
    await renderWithSale()

    expect(screen.getByText('Recorded payments')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Remove .* payment of/ })).not.toBeInTheDocument()
  })

  it('removes the row and recalculates the recorded total and remaining balance', async () => {
    installApi()
    const { user } = await renderWithSale()

    expect(screen.getByTestId('remaining-balance')).toHaveTextContent('$0.00')

    await user.click(screen.getByRole('button', { name: 'Remove cash payment of $10.00' }))

    await waitFor(() => expect(screen.queryByRole('button', { name: 'Remove cash payment of $10.00' })).not.toBeInTheDocument())
    expect(screen.getByRole('button', { name: 'Remove card payment of $10.00' })).toBeInTheDocument()
    expect(screen.getByTestId('remaining-balance')).toHaveTextContent('$10.00')
    expect(screen.getByRole('button', { name: 'Complete sale' })).toBeDisabled()
  })

  it('removing the last payment re-opens the full balance and refills the tender field', async () => {
    installApi()
    const { user } = await renderWithSale()

    await user.click(screen.getByRole('button', { name: 'Remove cash payment of $10.00' }))
    await waitFor(() => expect(screen.getByTestId('remaining-balance')).toHaveTextContent('$10.00'))
    await user.click(screen.getByRole('button', { name: 'Remove card payment of $10.00' }))

    await waitFor(() => expect(screen.queryByText('Recorded payments')).not.toBeInTheDocument())
    expect(screen.getByTestId('remaining-balance')).toHaveTextContent('$20.00')
    const complete = screen.getByRole('button', { name: 'Complete sale' })
    expect(complete).toBeDisabled()
    // Guards the zero-live-tender path: Complete stays disabled, so clicking it
    // can never fire the auto-cash set_payment or the completion request.
    fireEvent.click(complete)
    const requests = mockedFetch.mock.calls.map(
      ([url, init]) => `${(init?.method ?? 'GET').toUpperCase()} ${url}`,
    )
    expect(
      requests.some((r) => r.includes('/set_payment/') || r.includes('/complete/')),
    ).toBe(false)
  })

  it('hides payments the backend already neutralised and excludes them from totals', async () => {
    installApi({ payments: [CASH_10, { ...CARD_10, voided: true }] })
    await renderWithSale()

    const removeButtons = screen.getAllByRole('button', { name: /^Remove .* payment of/ })
    expect(removeButtons).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Remove card payment of $10.00' })).not.toBeInTheDocument()
    expect(screen.getByTestId('remaining-balance')).toHaveTextContent('$10.00')
  })

  it('recomputes change due from live tenders after a removal', async () => {
    const CASH_15: TestPayment = {
      id: 3, method: 'cash', amount: '15.00', tendered: '15.00',
      // Stored when only $10 was still owed; stale once the first cash row goes.
      change_due: '5.00', manager_approved: false,
    }
    installApi({ payments: [CASH_10, CASH_15] })
    const { user } = await renderWithSale()

    expect(screen.getByTestId('pending-change')).toHaveTextContent('$5.00')

    await user.click(screen.getByRole('button', { name: 'Remove cash payment of $10.00' }))

    await waitFor(() => expect(screen.queryByTestId('pending-change')).not.toBeInTheDocument())
    expect(screen.getByTestId('remaining-balance')).toHaveTextContent('$5.00')
  })

  it('surfaces a refused removal and keeps the row on screen', async () => {
    installApi({ deleteError: new ApiError('Sale is finalized; recorded payments cannot be removed.', 400, {}) })
    const { user } = await renderWithSale()

    await user.click(screen.getByRole('button', { name: 'Remove cash payment of $10.00' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Sale is finalized; recorded payments cannot be removed.',
    )
    expect(screen.getByRole('button', { name: 'Remove cash payment of $10.00' })).toBeInTheDocument()
    expect(screen.getByTestId('remaining-balance')).toHaveTextContent('$0.00')
  })
})
