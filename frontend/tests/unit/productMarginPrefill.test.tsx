// @vitest-environment jsdom
/**
 * Behavioural tests for the product form's default-margin prefill.
 *
 * Requirement (T12, retained after the catalog cleanup):
 *  - the **Margin** input starts at the default margin configured in Settings
 *    (Settings → Pricing, `default_target_margin_percent`);
 *  - a late settings response never overwrites what the user typed;
 *  - an unusable default (request failure, corrupt value, 100%) falls back to
 *    the documented 15% rather than blocking the form;
 *  - edit mode keeps the product's own saved margin.
 *
 * Pricing itself is derived at receive time; the catalog form deliberately has
 * no cost or retail-price inputs (see `backend/products/pricing.py`), so these
 * tests only assert the margin input itself.
 *
 * `apiFetch` and the auth context are mocked; no network is touched.
 */
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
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
  description: 'Drinks',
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

type Handler = (url: string, init?: RequestInit) => unknown | Promise<unknown>

/** Install an apiFetch stub; unmatched URLs fail loudly. */
function routeApi(handlers: Record<string, Handler>) {
  mockedFetch.mockImplementation(async (url: string) => {
    const match = Object.keys(handlers).find((key) => url.startsWith(key))
    if (!match) throw new Error(`Unexpected apiFetch in test: ${url}`)
    return handlers[match](url)
  })
}

/** Default handlers for the New product form (edit routes are opt-in). */
function baseHandlers(pricing: Handler): Record<string, Handler> {
  return {
    '/api/settings/pricing/': pricing,
    '/api/categories/': () => [],
    '/api/products/7/': () => PRODUCT,
    '/api/products/': () => [],
    '/api/inventory/': () => [],
  }
}

function renderProductRoute(path: string) {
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

const renderCreateForm = () => renderProductRoute('/inventory/new')

const marginField = () =>
  screen.getByRole('spinbutton', { name: 'Markup margin (%)' })

/** A promise whose settlement the test controls. */
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

describe('product form default margin prefill', () => {
  beforeEach(() => {
    mockedFetch.mockReset()
  })

  afterEach(() => {
    cleanup()
  })

  it('prefills the Margin input with the margin configured in Settings', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 22.5 })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(22.5))
  })

  it('falls back to 15 when the settings request fails', async () => {
    routeApi(
      baseHandlers(() => {
        throw new Error('settings unavailable')
      }),
    )
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(15))
  })

  it('falls back to 15 when the configured margin is unusable', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 'abc' })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(15))
  })

  it('does not overwrite a margin the user typed before settings loaded', async () => {
    const settings = deferred<{ default_target_margin_percent: number }>()
    routeApi(baseHandlers(() => settings.promise))
    renderCreateForm()

    await screen.findByRole('spinbutton', { name: 'Markup margin (%)' })
    await userEvent.clear(marginField())
    await userEvent.type(marginField(), '30')

    await act(async () => {
      settings.resolve({ default_target_margin_percent: 22.5 })
    })

    expect(marginField()).toHaveValue(30)
  })

  it('keeps a user override after the prefill', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 20 })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(20))
    await userEvent.clear(marginField())
    await userEvent.type(marginField(), '35')

    expect(marginField()).toHaveValue(35)
  })

  it('falls back to 15 when the settings response omits the value', async () => {
    routeApi(baseHandlers(() => ({})))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(15))
  })

  it('falls back to 15 when the configured margin is negative', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: -10 })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(15))
  })

  it('accepts a string-valued margin from the settings API', async () => {
    // Proxied/older responses may serialize the percentage as a string; the
    // form must prefill it, not fall back.
    routeApi(baseHandlers(() => ({ default_target_margin_percent: '22.5' })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(22.5))
  })

  it('keeps the product margin on the edit form', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 20 })))
    renderProductRoute('/inventory/product/7')

    await screen.findByRole('heading', { level: 1, name: 'Edit product' })
    // The product's saved margin is authoritative in edit mode; the settings
    // default must not replace it.
    await waitFor(() => expect(marginField()).toHaveValue(10))
  })

  it('has no cost or retail-price inputs on the catalog form', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 20 })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(20))
    expect(screen.queryByRole('spinbutton', { name: 'Cost' })).toBeNull()
    expect(screen.queryByRole('spinbutton', { name: 'Retail price' })).toBeNull()
    expect(screen.queryByRole('spinbutton', { name: 'Initial stock' })).toBeNull()
    expect(screen.queryByText(/^Suggested price:/)).toBeNull()
  })
})
