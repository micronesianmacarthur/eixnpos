// @vitest-environment jsdom
/**
 * Acceptance tests for non-stock pricing on the catalog product form.
 *
 * Requirement (T23): a non-stock product exposes an optional **Unit Cost** and
 * an explicit **Selling Price**. Blank cost round-trips as null ("not
 * recorded"), blank/non-stock price saves as $0.00, zero is a real value, and
 * invalid money (negative / more than 2 decimals) shows an inline error and
 * blocks the save. The stock form keeps its derived read-only pricing and never
 * submits cost/price.
 *
 * `apiFetch` and the auth context are mocked; no network is touched.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '@testing-library/jest-dom/vitest'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { apiFetch } from '../../src/api'
import ProductPage from '../../src/ProductPage'

vi.mock('../../src/api', () => ({
  apiFetch: vi.fn(),
  ApiError: class ApiError extends Error {
    status = 0
    data: unknown = null
  },
}))
const mockedFetch = vi.mocked(apiFetch)

vi.mock('../../src/authContext', () => ({
  useAuth: () => ({
    me: {
      user: { role: 'admin', username: 'maya' },
      business_info_complete: true,
    },
    setMe: () => {},
    loading: false,
    refresh: vi.fn(),
  }),
}))

const STOCK_PRODUCT = {
  id: 7,
  name: 'Ethiopia Yirgacheffe',
  sku: 'COF-ETH-001',
  category: 1,
  category_name: 'Drinks',
  description: 'Drinks',
  price: '18.50',
  cost: '9.25',
  markup_margin: '10.00',
  min_stock: 10,
  active: true,
  non_stock: false,
  unit_product: null,
  units_per_pack: null,
  unit_product_sku: null,
  unit_product_name: null,
  created_at: '2026-01-05T09:00:00Z',
  updated_at: '2026-01-06T09:00:00Z',
  quantity: 24,
  is_low_stock: false,
}

const NON_STOCK_PRODUCT = {
  ...STOCK_PRODUCT,
  id: 9,
  sku: 'TOKEN-5',
  name: 'Utility token (meter 42)',
  non_stock: true,
  quantity: 0,
  cost: '5.00',
  price: '5.00',
}

async function waitForHeading(name: string) {
  await screen.findByRole('heading', { level: 1, name })
}

type Handler = (url: string, init?: RequestInit) => unknown | Promise<unknown>
function routeApi(handlers: Record<string, Handler>) {
  mockedFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const match = Object.keys(handlers).find((key) => url.startsWith(key))
    if (!match) throw new Error(`Unexpected apiFetch in test: ${url}`)
    return handlers[match](url, init)
  })
}

function baseHandlers(overrides: Record<string, Handler> = {}): Record<string, Handler> {
  return {
    '/api/settings/pricing/': () => ({ default_target_margin_percent: 15 }),
    '/api/categories/': () => [{ id: 1, name: 'Drinks', active: true }],
    '/api/products/9/': () => NON_STOCK_PRODUCT,
    '/api/products/7/': () => STOCK_PRODUCT,
    '/api/products/': () => [],
    '/api/inventory/': () => [],
    ...overrides,
  }
}

function renderRoute(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/inventory/new" element={<ProductPage />} />
        <Route path="/inventory/product/:id" element={<ProductPage />} />
        <Route path="/inventory" element={<div>Inventory</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

const nonStockCheckbox = () =>
  screen.getByRole('checkbox', { name: /Non-stock product/ })
const costField = () => screen.getByRole('spinbutton', { name: 'Unit Cost' })
const priceField = () => screen.getByRole('spinbutton', { name: 'Selling Price' })
const marginField = () =>
  screen.getByRole('spinbutton', { name: 'Markup margin (%)' })

/** Fill the fields every product needs, leaving pricing to the caller. */
async function fillCatalogBasics(name = 'Utility token (meter 42)') {
  await userEvent.type(screen.getByRole('textbox', { name: 'Name' }), name)
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Category' }), '1')
}

async function openNonStockCreate() {
  renderRoute('/inventory/new')
  await waitForHeading('New product')
  await userEvent.click(nonStockCheckbox())
}

describe('non-stock pricing form', () => {
  beforeEach(() => {
    mockedFetch.mockReset()
  })

  afterEach(() => {
    cleanup()
  })

  it('reveals Unit Cost and Selling Price and hides the stock margin fields', async () => {
    routeApi(baseHandlers())
    renderRoute('/inventory/new')
    await waitForHeading('New product')

    // Stock products have no cost/price catalog inputs.
    expect(screen.queryByRole('spinbutton', { name: 'Unit Cost' })).toBeNull()
    expect(screen.queryByRole('spinbutton', { name: 'Selling Price' })).toBeNull()
    expect(marginField()).toBeInTheDocument()

    await userEvent.click(nonStockCheckbox())

    expect(costField()).toBeInTheDocument()
    expect(priceField()).toBeInTheDocument()
    expect(priceField()).toHaveValue(0)
    expect(screen.queryByRole('spinbutton', { name: 'Markup margin (%)' })).toBeNull()
    expect(screen.queryByRole('spinbutton', { name: 'Min stock' })).toBeNull()
    expect(screen.queryByText(/recorded when stock is received/)).toBeNull()
    expect(screen.getByText(/Price is set directly, not derived from cost/)).toBeInTheDocument()
    expect(screen.getByText(/zero markup/)).toBeInTheDocument()
    expect(screen.getByText(/separate product for a service fee/)).toBeInTheDocument()

    // Unchecking restores the stock layout.
    await userEvent.click(nonStockCheckbox())
    expect(screen.queryByRole('spinbutton', { name: 'Unit Cost' })).toBeNull()
    expect(screen.queryByRole('spinbutton', { name: 'Selling Price' })).toBeNull()
    expect(marginField()).toBeInTheDocument()
    expect(screen.getByText(/recorded when stock is received/)).toBeInTheDocument()
  })

  it('creates a non-stock product with a blank cost and blank price', async () => {
    const posts: Array<Record<string, unknown>> = []
    routeApi(
      baseHandlers({
        '/api/products/': (_url, init) => {
          if (init?.method === 'POST') {
            posts.push(JSON.parse(String(init.body)))
            return NON_STOCK_PRODUCT
          }
          return []
        },
      }),
    )
    await openNonStockCreate()
    await fillCatalogBasics()

    await userEvent.clear(priceField())
    await userEvent.click(screen.getByRole('button', { name: 'Create product' }))

    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0]).toMatchObject({
      name: 'Utility token (meter 42)',
      category: 1,
      non_stock: true,
      cost: null,
      price: '0.00',
    })
    await screen.findByText('Inventory')
  })

  it('persists explicit zero cost and zero price', async () => {
    const posts: Array<Record<string, unknown>> = []
    routeApi(
      baseHandlers({
        '/api/products/': (_url, init) => {
          if (init?.method === 'POST') {
            posts.push(JSON.parse(String(init.body)))
            return NON_STOCK_PRODUCT
          }
          return []
        },
      }),
    )
    await openNonStockCreate()
    await fillCatalogBasics()

    await userEvent.clear(costField())
    await userEvent.type(costField(), '0')
    await userEvent.clear(priceField())
    await userEvent.type(priceField(), '0')
    await userEvent.click(screen.getByRole('button', { name: 'Create product' }))

    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0]).toMatchObject({ cost: '0.00', price: '0.00', non_stock: true })
  })

  it('submits populated prices as 2dp currency for a zero-markup item', async () => {
    const posts: Array<Record<string, unknown>> = []
    routeApi(
      baseHandlers({
        '/api/products/': (_url, init) => {
          if (init?.method === 'POST') {
            posts.push(JSON.parse(String(init.body)))
            return NON_STOCK_PRODUCT
          }
          return []
        },
      }),
    )
    await openNonStockCreate()
    await fillCatalogBasics()

    await userEvent.clear(costField())
    await userEvent.type(costField(), '5')
    await userEvent.clear(priceField())
    await userEvent.type(priceField(), '5')
    await userEvent.click(screen.getByRole('button', { name: 'Create product' }))

    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0]).toMatchObject({ cost: '5.00', price: '5.00', non_stock: true })
  })

  it('shows an inline error and blocks save for a negative unit cost', async () => {
    const posts: Array<Record<string, unknown>> = []
    routeApi(
      baseHandlers({
        '/api/products/': (_url, init) => {
          if (init?.method === 'POST') {
            posts.push(JSON.parse(String(init.body)))
            return NON_STOCK_PRODUCT
          }
          return []
        },
      }),
    )
    await openNonStockCreate()
    await fillCatalogBasics()

    await userEvent.clear(costField())
    // Number inputs sanitise a lone "-" keystroke away, so set the negative
    // value the way a paste commits it.
    fireEvent.change(costField(), { target: { value: '-2' } })

    expect(
      await screen.findByText(/Enter a unit cost \(0 or greater\), or leave it blank\./),
    ).toBeInTheDocument()
    expect(costField()).toHaveAttribute('aria-invalid', 'true')

    // Native constraint validation blocks a real click; the app-level guard
    // must also block when submission reaches the handler.
    fireEvent.submit(costField().closest('form')!)
    expect(
      screen.getByText('Fix the highlighted pricing fields before saving.'),
    ).toBeInTheDocument()
    expect(posts).toHaveLength(0)
  })

  it('shows an inline error and blocks save for more than 2 decimals', async () => {
    const posts: Array<Record<string, unknown>> = []
    routeApi(
      baseHandlers({
        '/api/products/': (_url, init) => {
          if (init?.method === 'POST') {
            posts.push(JSON.parse(String(init.body)))
            return NON_STOCK_PRODUCT
          }
          return []
        },
      }),
    )
    await openNonStockCreate()
    await fillCatalogBasics()

    await userEvent.clear(priceField())
    await userEvent.type(priceField(), '1.234')

    expect(
      screen.getByText(
        /Enter a selling price with at most 2 decimal places, or leave it blank\./,
      ),
    ).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Create product' }))
    expect(posts).toHaveLength(0)
  })

  it('loads a saved non-stock product and PATCHes edited pricing', async () => {
    const patches: Array<Record<string, unknown>> = []
    routeApi(
      baseHandlers({
        '/api/products/9/': (_url, init) => {
          if (init?.method === 'PATCH') {
            patches.push(JSON.parse(String(init.body)))
          }
          return NON_STOCK_PRODUCT
        },
      }),
    )
    renderRoute('/inventory/product/9')
    await waitForHeading('Edit product')

    await waitFor(() => expect(costField()).toHaveValue(5))
    expect(priceField()).toHaveValue(5)
    expect(screen.getByRole('checkbox', { name: /Non-stock product/ })).toBeChecked()

    await userEvent.clear(priceField())
    await userEvent.type(priceField(), '6.5')
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(patches).toHaveLength(1))
    expect(patches[0]).toMatchObject({
      non_stock: true,
      cost: '5.00',
      price: '6.50',
    })
  })

  it('round-trips a blank saved cost as null when editing', async () => {
    const patches: Array<Record<string, unknown>> = []
    routeApi(
      baseHandlers({
        '/api/products/9/': (_url, init) => {
          if (init?.method === 'PATCH') {
            patches.push(JSON.parse(String(init.body)))
          }
          return { ...NON_STOCK_PRODUCT, cost: null, price: '1.00' }
        },
      }),
    )
    renderRoute('/inventory/product/9')
    await waitForHeading('Edit product')

    await waitFor(() => expect(costField()).toHaveValue(null))
    expect(priceField()).toHaveValue(1)

    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(patches).toHaveLength(1))
    expect(patches[0]).toMatchObject({ cost: null, price: '1.00', non_stock: true })
  })

  it('does not submit cost or price for a stock product', async () => {
    const patches: Array<Record<string, unknown>> = []
    routeApi(
      baseHandlers({
        '/api/products/7/': (_url, init) => {
          if (init?.method === 'PATCH') {
            patches.push(JSON.parse(String(init.body)))
          }
          return STOCK_PRODUCT
        },
      }),
    )
    renderRoute('/inventory/product/7')
    await waitForHeading('Edit product')
    await waitFor(() => expect(marginField()).toHaveValue(10))

    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(patches).toHaveLength(1))
    expect(patches[0]).not.toHaveProperty('cost')
    expect(patches[0]).not.toHaveProperty('price')
  })

  it('does not show a service-fee field on the pricing form', async () => {
    routeApi(baseHandlers())
    await openNonStockCreate()

    expect(screen.queryByRole('spinbutton', { name: /service fee/i })).toBeNull()
    expect(screen.queryByRole('textbox', { name: /service fee/i })).toBeNull()
  })

  it('formats a valid amount to 2dp when leaving the field', async () => {
    routeApi(baseHandlers())
    await openNonStockCreate()

    await userEvent.clear(costField())
    await userEvent.type(costField(), '5')
    await userEvent.tab()

    expect((costField() as HTMLInputElement).value).toBe('5.00')
    expect((priceField() as HTMLInputElement).value).toBe('0.00')
  })

  it('treats the default blank-cost / $0.00-price state as valid', async () => {
    routeApi(baseHandlers())
    await openNonStockCreate()

    // Defaults (blank cost, $0.00 price) are valid, so no error is shown.
    expect(screen.queryByText(/Enter a unit cost/)).toBeNull()
    expect(screen.queryByText(/Enter a selling price/)).toBeNull()
  })
})
