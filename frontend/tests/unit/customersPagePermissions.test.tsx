// @vitest-environment jsdom
/**
 * Role-gating tests for CustomersPage (frontend/src/CustomersPage.tsx).
 *
 * The page has to mirror the backend customer permission gates: manager-tier
 * roles (manager, admin) may create a customer and set the on-account policy
 * fields, admin alone may delete, and anything else only reads. The network
 * layer and the auth context are mocked; no real requests are made.
 */
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '@testing-library/jest-dom/vitest'

import { ApiError, apiFetch } from '../../src/api'
import CustomersPage from '../../src/CustomersPage'
import { hasAdminRole, hasManagerRole } from '../../src/roles'

vi.mock('../../src/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../src/api')>()
  return { ...actual, apiFetch: vi.fn() }
})

// Mutable so each test can render the page as a different role.
const auth = vi.hoisted(() => ({ role: 'admin' as 'cashier' | 'manager' | 'admin' }))

vi.mock('../../src/authContext', () => ({
  useAuth: () => ({
    me: {
      user: { id: 1, username: 'maya', role: auth.role },
      must_change_password: false,
      business_info_complete: true,
    },
    loading: false,
    error: '',
    refresh: () => {},
  }),
}))

const mockedFetch = vi.mocked(apiFetch)

interface Customer {
  id: number
  name: string
  phone: string
  balance: string
  allow_on_account_charge: boolean
  on_account_limit: string
  notes: string
  created_at: string
  updated_at: string
}

function customer(overrides: Partial<Customer> = {}): Customer {
  return {
    id: 1,
    name: 'Alice',
    phone: '555-0100',
    balance: '0.00',
    allow_on_account_charge: true,
    on_account_limit: '100.00',
    notes: '',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

const ALICE = customer({ balance: '10.00' })

type Init = RequestInit | undefined

function isMethod(init: Init, method: string): boolean {
  return (init?.method ?? 'GET').toUpperCase() === method
}

/** Routes the list, transactions, store-default and (optionally) create call. */
function mockCustomerApi(
  options: { createError?: ApiError; list?: Customer[] } = {},
) {
  let list = [...(options.list ?? [ALICE])]

  mockedFetch.mockImplementation((async (path: string, init?: Init) => {
    if (path === '/api/customers/' && isMethod(init, 'GET')) {
      return list
    }
    if (path === '/api/settings/customers/') {
      return { default_on_account_limit: 100 }
    }
    if (path === '/api/customers/' && isMethod(init, 'POST')) {
      if (options.createError) {
        throw options.createError
      }
      const body = JSON.parse(String(init?.body)) as Partial<Customer>
      const created: Customer = { ...customer(), ...body, id: 99, balance: '0.00' }
      list = [...list, created]
      return created
    }
    const detail = path.match(/^\/api\/customers\/(\d+)\/$/)
    if (detail && isMethod(init, 'PATCH')) {
      const id = Number(detail[1])
      const body = JSON.parse(String(init?.body)) as Partial<Customer>
      list = list.map((row) => (row.id === id ? { ...row, ...body } : row))
      return list.find((row) => row.id === id)
    }
    if (path.endsWith('/transactions/')) {
      return { sales: [], pay_on_account: [] }
    }
    throw new Error(`unrouted request: ${init?.method ?? 'GET'} ${path}`)
  }) as unknown as typeof apiFetch)
}

function postedBody(): Record<string, unknown> | null {
  const call = mockedFetch.mock.calls.find(([, init]) => isMethod(init, 'POST'))
  return call ? (JSON.parse(String(call[1]?.body)) as Record<string, unknown>) : null
}

function patchedBody(): Record<string, unknown> | null {
  const call = mockedFetch.mock.calls.find(([, init]) => isMethod(init, 'PATCH'))
  return call ? (JSON.parse(String(call[1]?.body)) as Record<string, unknown>) : null
}

async function renderAs(role: 'cashier' | 'manager' | 'admin') {
  auth.role = role
  mockCustomerApi()
  render(<CustomersPage />)
  await screen.findByRole('option', { name: /Alice/ })
  return userEvent.setup()
}

beforeEach(() => {
  mockedFetch.mockReset()
  auth.role = 'admin'
})

afterEach(() => {
  cleanup()
})

describe('CustomersPage — customer write controls by role', () => {
  it('keeps every control available to an admin', async () => {
    await renderAs('admin')

    expect(screen.getByRole('button', { name: /\+ New customer/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument()
  })

  it('shows a manager the customer creation and on-account controls, not delete', async () => {
    const user = await renderAs('manager')

    const newCustomer = screen.getByRole('button', { name: /\+ New customer/i })
    expect(newCustomer).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit' })).toBeInTheDocument()
    // Deleting a customer stays admin-tier backend-side, so the button is not
    // offered rather than failing with a 403 when pressed.
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()

    await user.click(newCustomer)
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByLabelText('Allow On Account Charge')).toBeEnabled()
    expect(within(dialog).getByLabelText('On Account Limit')).toBeDisabled()
  })

  it('hides the customer write controls from a cashier', async () => {
    await renderAs('cashier')

    expect(screen.queryByRole('button', { name: /\+ New customer/i })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()
    expect(screen.queryByRole('dialog')).toBeNull()
    // Reading the customer account stays available to everyone authenticated.
    expect(screen.getByText('On Account Limit')).toBeInTheDocument()
  })
})

describe('CustomersPage — manager submissions carry the on-account fields', () => {
  it('creates a customer with Allow On Account Charge and the limit', async () => {
    const user = await renderAs('manager')
    await user.click(screen.getByRole('button', { name: /\+ New customer/i }))
    const dialog = screen.getByRole('dialog')

    await user.type(within(dialog).getByLabelText('Name'), 'Charging Customer')
    await user.click(within(dialog).getByLabelText('Allow On Account Charge'))
    const limit = within(dialog).getByLabelText('On Account Limit')
    await user.clear(limit)
    await user.type(limit, '250.50')
    await user.click(within(dialog).getByRole('button', { name: 'Create customer' }))

    await waitFor(() => expect(postedBody()).not.toBeNull())
    expect(postedBody()).toEqual({
      name: 'Charging Customer',
      phone: '',
      allow_on_account_charge: true,
      on_account_limit: '250.5',
      notes: '',
    })
  })

  it('updates a customer on-account limit as a manager', async () => {
    const user = await renderAs('manager')
    await user.click(screen.getByRole('button', { name: 'Edit' }))
    const dialog = screen.getByRole('dialog')

    const limit = within(dialog).getByLabelText('On Account Limit')
    await user.clear(limit)
    await user.type(limit, '75')
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(patchedBody()).not.toBeNull())
    expect(patchedBody()).toMatchObject({
      allow_on_account_charge: true,
      on_account_limit: '75',
    })
  })

  it('shows a backend authorization error in the modal and keeps it open', async () => {
    auth.role = 'manager'
    mockCustomerApi({
      createError: new ApiError(
        'Managing customers (create/update) requires manager authority.',
        403,
        undefined,
      ),
    })
    const user = userEvent.setup()
    render(<CustomersPage />)
    await screen.findByRole('option', { name: /Alice/ })

    await user.click(screen.getByRole('button', { name: /\+ New customer/i }))
    const dialog = screen.getByRole('dialog')
    await user.type(within(dialog).getByLabelText('Name'), 'Not Allowed')
    await user.click(within(dialog).getByRole('button', { name: 'Create customer' }))

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'requires manager authority.',
    )
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})

describe('role predicates mirror backend MANAGER_ROLES / ADMIN_ROLE', () => {
  it('treats manager and admin as manager-tier', () => {
    expect(hasManagerRole('manager')).toBe(true)
    expect(hasManagerRole('admin')).toBe(true)
    expect(hasManagerRole('cashier')).toBe(false)
    expect(hasManagerRole(undefined)).toBe(false)
    expect(hasManagerRole(null)).toBe(false)
  })

  it('reserves admin-tier for admin alone', () => {
    expect(hasAdminRole('admin')).toBe(true)
    expect(hasAdminRole('manager')).toBe(false)
    expect(hasAdminRole('cashier')).toBe(false)
    expect(hasAdminRole(undefined)).toBe(false)
  })
})
