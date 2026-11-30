// @vitest-environment jsdom
/**
 * Acceptance tests for the catalog-only product creation form.
 *
 * Requirement: product creation keeps only catalog definition fields — Name,
 * Category, Markup margin, Min stock, Pack mapping, Active and Non-stock —
 * and no longer shows or submits Supplier, Cost, Retail price, Initial stock,
 * or the Suggested price helper label. Price/cost/supplier belong to the
 * receiving flow now (see `docs/designs/catalog-receiving-fifo-design.md`).
 *
 * `apiFetch` and the auth context are mocked; no network is touched.
 */
import { cleanup, render, screen, waitFor } from '@testing-library/react'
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

const PRODUCT = {
  id: 7,
  name: 'Ethiopia Yirgacheffe',
  sku: 'COF-ETH-001',
  category: 1,
  category_name: 'Drinks',
  description: '',
  markup_margin: '12.50',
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
    '/api/products/7/': () => PRODUCT,
    '/api/products/': () => [],
    '/api/inventory/': () => [],
    ...overrides,
  }
}

function renderCreateForm() {
  return render(
    <MemoryRouter initialEntries={['/inventory/new']}>
      <Routes>
        <Route path="/inventory/new" element={<ProductPage />} />
        <Route path="/inventory" element={<div>Inventory</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

function renderEditForm() {
  return render(
    <MemoryRouter initialEntries={['/inventory/product/7']}>
      <Routes>
        <Route path="/inventory/product/:id" element={<ProductPage />} />
        <Route path="/inventory" element={<div>Inventory</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

/** Removed catalog fields must not be visible as form controls or labels. */
function expectRemovedFieldsAbsent() {
  expect(screen.queryByRole('combobox', { name: 'Supplier' })).toBeNull()
  for (const name of ['Cost', 'Retail price', 'Initial stock']) {
    expect(screen.queryByRole('spinbutton', { name })).toBeNull()
  }
  expect(screen.queryByText(/^Suggested price:/)).toBeNull()
}

const nameField = () => screen.getByRole('textbox', { name: 'Name' })
const categoryField = () => screen.getByRole('combobox', { name: 'Category' })
const marginField = () =>
  screen.getByRole('spinbutton', { name: 'Markup margin (%)' })
const minStockField = () =>
  screen.getByRole('spinbutton', { name: 'Min stock' })

describe('catalog-only product form', () => {
  beforeEach(() => {
    mockedFetch.mockReset()
  })

  afterEach(() => {
    cleanup()
  })

  it('create form shows only catalog definition fields', async () => {
    routeApi(baseHandlers())
    renderCreateForm()

    await screen.findByRole('heading', { level: 1, name: 'New product' })

    expect(nameField()).toBeInTheDocument()
    expect(categoryField()).toBeInTheDocument()
    expect(marginField()).toBeInTheDocument()
    expect(minStockField()).toBeInTheDocument()
    expect(
      screen.getByRole('checkbox', { name: /Active \(visible in sale screen\)/ }),
    ).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /Non-stock product/ })).toBeInTheDocument()
    expectRemovedFieldsAbsent();
  })

  it('creates a product with a catalog-only payload and no initial stock', async () => {
    const posts: Array<Record<string, unknown>> = []
    routeApi(
      baseHandlers({
        '/api/products/': (_url, init) => {
          if (init?.method === 'POST') {
            posts.push(JSON.parse(String(init.body)))
            return PRODUCT
          }
          return []
        },
      }),
    )
    renderCreateForm()

    await screen.findByRole('heading', { level: 1, name: 'New product' })
    await userEvent.type(nameField(), 'House Blend')
    await userEvent.selectOptions(categoryField(), '1')
    await userEvent.clear(marginField())
    await userEvent.type(marginField(), '20')
    await userEvent.clear(minStockField())
    await userEvent.type(minStockField(), '8')
    await userEvent.click(
      screen.getByRole('button', { name: 'Create product' }),
    )

    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0]).toEqual({
      name: 'House Blend',
      category: 1,
      description: '',
      markup_margin: '20',
      min_stock: 8,
      active: true,
      non_stock: false,
      // Pack mapping is sent as explicit nulls for a standard product.
      unit_product: null,
      units_per_pack: null,
    })
    // No removed field may leak into the creation payload.
    expect(posts[0]).not.toHaveProperty('price')
    expect(posts[0]).not.toHaveProperty('cost')
    expect(posts[0]).not.toHaveProperty('supplier')
    expect(posts[0]).not.toHaveProperty('initial_stock')
    // Creation must not open a receiving transaction either.
    expect(
      mockedFetch.mock.calls.some(([url]) => String(url).includes('/receive/')),
    ).toBe(false)
  })

  it('edit form keeps catalog fields and hides the removed ones', async () => {
    routeApi(baseHandlers())
    renderEditForm()

    await screen.findByRole('heading', { level: 1, name: 'Edit product' })

    await waitFor(() => expect(marginField()).toHaveValue(12.5))
    expect(nameField()).toHaveValue(PRODUCT.name)
    expect(minStockField()).toHaveValue(10)
    expectRemovedFieldsAbsent();
  })

  it('edit payload does not resubmit removed fields', async () => {
    const patches: Array<Record<string, unknown>> = []
    routeApi(
      baseHandlers({
        '/api/products/7/': (_url, init) => {
          if (init?.method === 'PATCH') {
            patches.push(JSON.parse(String(init.body)))
          }
          return PRODUCT
        },
      }),
    )
    renderEditForm()

    await screen.findByRole('heading', { level: 1, name: 'Edit product' })
    await waitFor(() => expect(minStockField()).toHaveValue(10))
    await userEvent.clear(minStockField())
    await userEvent.type(minStockField(), '6')
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(patches).toHaveLength(1))
    expect(patches[0]).toMatchObject({ min_stock: 6 })
    expect(patches[0]).not.toHaveProperty('price')
    expect(patches[0]).not.toHaveProperty('cost')
    expect(patches[0]).not.toHaveProperty('supplier')
  })
})
