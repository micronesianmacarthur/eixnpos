// @vitest-environment jsdom
/**
 * Component tests for the New / Edit customer form in CustomersPage
 * (frontend/src/CustomersPage.tsx).
 *
 * The network layer (`apiFetch`) and the auth context are mocked, so these
 * tests are deterministic and make no real requests. They cover the on-account
 * controls: no Balance Owed input, the On Account Limit field gated behind the
 * Allow On Account Charge toggle, the submit payload, and the client-side
 * validation messages.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '@testing-library/jest-dom/vitest'

import { ApiError, apiFetch } from '../../src/api'
import CustomersPage from '../../src/CustomersPage'

vi.mock('../../src/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../src/api')>()
  return { ...actual, apiFetch: vi.fn() }
})

vi.mock('../../src/authContext', () => ({
  useAuth: () => ({
    me: { user: { id: 1, username: 'maya', role: 'admin' } },
    setMe: () => {},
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
const BOB = customer({
  id: 2,
  name: 'Bob',
  phone: '555-0101',
  allow_on_account_charge: false,
  on_account_limit: '0.00',
})

type Init = RequestInit | undefined

function isMethod(init: Init, method: string): boolean {
  return (init?.method ?? 'GET').toUpperCase() === method
}

/**
 * Stateful fake for the customers API: GET list, POST create, PATCH update and
 * the per-customer transactions action. Every request is still recorded on the
 * `apiFetch` mock so payloads can be asserted.
 */
function mockCustomerApi(seed: Customer[]) {
  let list = [...seed]

  mockedFetch.mockImplementation((async (path: string, init?: Init) => {
    if (path === '/api/customers/' && isMethod(init, 'GET')) {
      return list
    }
    if (path === '/api/customers/' && isMethod(init, 'POST')) {
      const body = JSON.parse(String(init?.body)) as Partial<Customer>
      const created: Customer = {
        ...customer(),
        ...body,
        id: 99,
        balance: '0.00',
      }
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

function postCalls(): number {
  return mockedFetch.mock.calls.filter(([, init]) => isMethod(init, 'POST')).length
}

async function renderPage(seed: Customer[] = [ALICE, BOB]) {
  mockCustomerApi(seed)
  render(<CustomersPage />)
  await screen.findByRole('option', { name: /Alice/ })
  return userEvent.setup()
}

async function openCreate(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: /\+ New customer/i }))
  return screen.getByRole('dialog')
}

beforeEach(() => {
  mockedFetch.mockReset()
})

afterEach(() => {
  cleanup()
})

describe('CustomersPage — New customer form on-account controls', () => {
  it('has no Balance Owed input and no editable balance in the form', async () => {
    const user = await renderPage()
    const dialog = await openCreate(user)

    expect(within(dialog).queryByLabelText(/balance owed/i)).not.toBeInTheDocument()
    expect(within(dialog).queryByLabelText(/balance/i)).not.toBeInTheDocument()
    // Balance stays a read-only ledger figure on the detail panel only.
    expect(within(dialog).queryByRole('spinbutton', { name: /balance/i })).toBeNull()
  })

  it('labels the ceiling On Account Limit and leaves it disabled while charging is off', async () => {
    const user = await renderPage()
    const dialog = await openCreate(user)

    const toggle = within(dialog).getByLabelText('Allow On Account Charge')
    const limit = within(dialog).getByLabelText('On Account Limit')

    expect(toggle).not.toBeChecked()
    expect(limit).toBeDisabled()
    expect(limit).not.toBeRequired()
    expect(limit).toHaveValue(null)
    expect(limit).toHaveAttribute('min', '0')
    expect(
      within(dialog).getByText('Turn on Allow On Account Charge to set a limit.'),
    ).toBeInTheDocument()
  })

  it('enables and requires the limit input when the toggle is turned on', async () => {
    const user = await renderPage()
    const dialog = await openCreate(user)

    const toggle = within(dialog).getByLabelText('Allow On Account Charge')
    const limit = within(dialog).getByLabelText('On Account Limit')

    await user.click(toggle)

    expect(toggle).toBeChecked()
    expect(limit).toBeEnabled()
    expect(limit).toBeRequired()
    expect(limit).toHaveValue(0)
    expect(
      within(dialog).getByText(
        'Maximum this customer may owe on account at one time.',
      ),
    ).toBeInTheDocument()
  })

  it('clears and disables the limit again when the toggle is turned off', async () => {
    const user = await renderPage()
    const dialog = await openCreate(user)

    const toggle = within(dialog).getByLabelText('Allow On Account Charge')
    const limit = within(dialog).getByLabelText('On Account Limit')

    await user.click(toggle)
    await user.clear(limit)
    await user.type(limit, '250')
    expect(limit).toHaveValue(250)

    await user.click(toggle)

    expect(toggle).not.toBeChecked()
    expect(limit).toBeDisabled()
    expect(limit).not.toBeRequired()
    expect(limit).toHaveValue(null)
  })

  it('submits the toggle and limit, and never sends balance or credit_limit', async () => {
    const user = await renderPage()
    const dialog = await openCreate(user)

    await user.type(within(dialog).getByLabelText('Name'), 'Charging Customer')
    await user.click(within(dialog).getByLabelText('Allow On Account Charge'))
    const limit = within(dialog).getByLabelText('On Account Limit')
    await user.clear(limit)
    await user.type(limit, '250.50')
    await user.click(within(dialog).getByRole('button', { name: 'Create customer' }))

    await waitFor(() => expect(postedBody()).not.toBeNull())
    const body = postedBody()!
    expect(body).toEqual({
      name: 'Charging Customer',
      phone: '',
      allow_on_account_charge: true,
      on_account_limit: '250.5',
      notes: '',
    })
    expect(body).not.toHaveProperty('balance')
    expect(body).not.toHaveProperty('credit_limit')
  })

  it('submits allow_on_account_charge=false with a cleared limit when the toggle is off', async () => {
    const user = await renderPage()
    const dialog = await openCreate(user)

    await user.type(within(dialog).getByLabelText('Name'), 'Cash Only')
    await user.click(within(dialog).getByRole('button', { name: 'Create customer' }))

    await waitFor(() => expect(postedBody()).not.toBeNull())
    expect(postedBody()).toEqual({
      name: 'Cash Only',
      phone: '',
      allow_on_account_charge: false,
      on_account_limit: '0',
      notes: '',
    })
  })

  it('rejects a negative On Account Limit before calling the API', async () => {
    const user = await renderPage()
    const dialog = await openCreate(user)

    await user.type(within(dialog).getByLabelText('Name'), 'Negative Limit')
    await user.click(within(dialog).getByLabelText('Allow On Account Charge'))
    const limit = within(dialog).getByLabelText('On Account Limit')
    await user.clear(limit)
    fireEvent.input(limit, { target: { value: '-5' } })

    fireEvent.submit(dialog.querySelector('form')!)

    expect(
      await within(dialog).findByRole('alert'),
    ).toHaveTextContent('On Account Limit cannot be negative.')
    expect(postCalls()).toBe(0)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('requires a value for the On Account Limit when charging is allowed', async () => {
    const user = await renderPage()
    const dialog = await openCreate(user)

    await user.type(within(dialog).getByLabelText('Name'), 'Missing Limit')
    await user.click(within(dialog).getByLabelText('Allow On Account Charge'))
    const limit = within(dialog).getByLabelText('On Account Limit')
    expect(limit).toBeRequired()
    await user.clear(limit)

    fireEvent.submit(dialog.querySelector('form')!)

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'On Account Limit is required when Allow On Account Charge is on.',
    )
    expect(postCalls()).toBe(0)
  })

  it('surfaces a server error inside the modal and keeps it open', async () => {
    const user = await renderPage()
    mockCustomerApi([ALICE, BOB])
    mockedFetch.mockImplementation((async (path: string, init?: Init) => {
      if (path === '/api/customers/' && isMethod(init, 'POST')) {
        throw new ApiError('On account limit cannot be negative.', 400, undefined)
      }
      if (path.endsWith('/transactions/')) {
        return { sales: [], pay_on_account: [] }
      }
      return [ALICE, BOB]
    }) as unknown as typeof apiFetch)

    const dialog = await openCreate(user)
    await user.type(within(dialog).getByLabelText('Name'), 'Rejected')
    await user.click(within(dialog).getByRole('button', { name: 'Create customer' }))

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'On account limit cannot be negative.',
    )
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})

describe('CustomersPage — editing on-account controls', () => {
  it('prefills an allowed customer with an enabled limit and PATCHes the new value', async () => {
    const user = await renderPage()
    await user.click(screen.getByRole('button', { name: 'Edit' }))
    const dialog = screen.getByRole('dialog')

    const toggle = within(dialog).getByLabelText('Allow On Account Charge')
    const limit = within(dialog).getByLabelText('On Account Limit')
    expect(toggle).toBeChecked()
    expect(limit).toBeEnabled()
    expect(limit).toBeRequired()
    expect(limit).toHaveValue(100)

    await user.clear(limit)
    await user.type(limit, '75')
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(patchedBody()).not.toBeNull())
    expect(patchedBody()).toEqual({
      name: 'Alice',
      phone: '555-0100',
      allow_on_account_charge: true,
      on_account_limit: '75',
      notes: '',
    })
  })

  it('prefills a customer that may not charge with a cleared, disabled limit', async () => {
    const user = await renderPage()
    await user.click(screen.getByRole('option', { name: /Bob/ }))
    await user.click(screen.getByRole('button', { name: 'Edit' }))
    const dialog = screen.getByRole('dialog')

    expect(within(dialog).getByLabelText('Allow On Account Charge')).not.toBeChecked()
    const limit = within(dialog).getByLabelText('On Account Limit')
    expect(limit).toBeDisabled()
    expect(limit).toHaveValue(null)
  })

  it('clears the limit and submits 0 when charging is turned off on an allowed customer', async () => {
    const user = await renderPage()
    await user.click(screen.getByRole('button', { name: 'Edit' }))
    const dialog = screen.getByRole('dialog')

    await user.click(within(dialog).getByLabelText('Allow On Account Charge'))
    const limit = within(dialog).getByLabelText('On Account Limit')
    expect(limit).toBeDisabled()
    expect(limit).toHaveValue(null)

    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(patchedBody()).not.toBeNull())
    expect(patchedBody()).toMatchObject({
      allow_on_account_charge: false,
      on_account_limit: '0',
    })
  })
})

describe('CustomersPage — detail panel terminology', () => {
  it('shows On Account Limit for a customer that may charge on account', async () => {
    await renderPage()
    expect(screen.getByText('On Account Limit')).toBeInTheDocument()
    expect(screen.getByText('10% used')).toBeInTheDocument()
    expect(screen.queryByText(/credit limit/i)).not.toBeInTheDocument()
  })

  it('shows charging as disabled for a customer that may not charge', async () => {
    const user = await renderPage()
    await user.click(screen.getByRole('option', { name: /Bob/ }))
    expect(screen.getByText('Charging not enabled')).toBeInTheDocument()
    expect(screen.getByText('On-account charging is off')).toBeInTheDocument()
    expect(screen.queryByText(/credit limit/i)).not.toBeInTheDocument()
  })
})
