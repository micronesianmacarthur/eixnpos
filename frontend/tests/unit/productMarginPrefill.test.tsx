// @vitest-environment jsdom
/**
 * Behavioural tests for the product form's default-margin prefill and the
 * live binding between the Margin input and the Suggested price hint.
 *
 * Requirement (T12):
 *  - the **Margin** input starts at the default margin configured in Settings
 *    (Settings → Pricing, `default_target_margin_percent`);
 *  - the hint is driven only by the live form values — the cost input and the
 *    margin input — so editing either recalculates immediately;
 *  - a late settings response never overwrites what the user typed;
 *  - an unusable default (request failure, corrupt value, 100%) falls back to
 *    the documented 15% rather than blocking the form.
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
  price: '18.50',
  cost: '9.25',
  markup_margin: '10.00',
  min_stock: 10,
  supplier: 2,
  supplier_name: 'Highland Roasters',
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
    '/api/suppliers/': () => [],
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
const costField = () => screen.getByRole('spinbutton', { name: 'Cost' })
const suggestedHint = () => screen.getByText(/^Suggested price:/)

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
    // The hint is computed from that same live value, never from a second
    // copy of the setting.
    expect(suggestedHint()).toHaveTextContent(
      'Suggested price: 0.00 (22.5% gross margin)',
    )
  })

  it('falls back to 15 when the settings request fails', async () => {
    routeApi(
      baseHandlers(() => {
        throw new Error('settings unavailable')
      }),
    )
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(15))
    expect(suggestedHint()).toHaveTextContent('15% gross margin')
  })

  it('falls back to 15 when the configured margin is unusable', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 100 })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(15))
    expect(suggestedHint()).not.toHaveTextContent('Infinity')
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
    expect(suggestedHint()).toHaveTextContent('30% gross margin')
  })

  it('keeps a user override after the prefill', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 20 })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(20))
    await userEvent.clear(marginField())
    await userEvent.type(marginField(), '35')

    expect(marginField()).toHaveValue(35)
    expect(suggestedHint()).toHaveTextContent('35% gross margin')
  })

  it('recalculates the suggestion from the live cost and margin', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 20 })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(20))
    await userEvent.clear(costField())
    await userEvent.type(costField(), '100')
    // 100 / (1 - 20/100) = 125.00
    expect(suggestedHint()).toHaveTextContent(
      'Suggested price: 125.00 (20% gross margin)',
    )

    await userEvent.clear(marginField())
    await userEvent.type(marginField(), '25')
    // 100 / (1 - 25/100) = 133.33
    expect(suggestedHint()).toHaveTextContent(
      'Suggested price: 133.33 (25% gross margin)',
    )
  })

  it('drops the suggestion for an unusable live margin instead of dividing by zero', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 20 })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(20))
    await userEvent.clear(costField())
    await userEvent.type(costField(), '100')

    await userEvent.clear(marginField())
    await userEvent.type(marginField(), '100')
    expect(suggestedHint()).not.toHaveTextContent('Infinity')
    expect(suggestedHint()).toHaveTextContent('none yet')

    await userEvent.clear(marginField())
    await userEvent.type(marginField(), '50')
    // 100 / (1 - 50/100) = 200.00
    expect(suggestedHint()).toHaveTextContent(
      'Suggested price: 200.00 (50% gross margin)',
    )
  })

  it('falls back to 15 when the settings response omits the value', async () => {
    routeApi(baseHandlers(() => ({})))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(15))
    await userEvent.clear(costField())
    await userEvent.type(costField(), '100')
    // 100 / (1 - 15/100) = 117.647... -> 117.65
    expect(suggestedHint()).toHaveTextContent(
      'Suggested price: 117.65 (15% gross margin)',
    )
  })

  it('falls back to 15 when the configured margin is negative', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: -10 })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(15))
    expect(suggestedHint()).not.toHaveTextContent('-')
  })

  it('accepts a string-valued margin from the settings API', async () => {
    // Proxied/older responses may serialize the percentage as a string; the
    // form must prefill it, not fall back.
    routeApi(baseHandlers(() => ({ default_target_margin_percent: '22.5' })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(22.5))
    expect(suggestedHint()).toHaveTextContent('22.5% gross margin')
  })

  it('rounds the live suggestion to the currency minor unit', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 12 })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(12))
    await userEvent.clear(costField())
    await userEvent.type(costField(), '2.53')
    expect(suggestedHint()).toHaveTextContent('Suggested price: 2.88 (12%')

    // A plain non-terminating result still shows exactly two decimals.
    await userEvent.clear(costField())
    await userEvent.type(costField(), '9.25')
    await userEvent.clear(marginField())
    await userEvent.type(marginField(), '15')
    // 9.25 / 0.85 = 10.8823... -> 10.88
    expect(suggestedHint()).toHaveTextContent('Suggested price: 10.88 (15%')
  })

  it('asks for a cost when the cost field is empty instead of showing a price', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 20 })))
    renderCreateForm()

    await waitFor(() => expect(marginField()).toHaveValue(20))
    await userEvent.clear(costField())
    await userEvent.clear(marginField())
    await userEvent.type(marginField(), '25')
    expect(suggestedHint()).toHaveTextContent(
      'Suggested price: none yet — enter a cost to see the 25% gross-margin price',
    )
  })

  it('keeps the product margin on the edit form and suggests from it', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 20 })))
    renderProductRoute('/inventory/product/7')

    await screen.findByRole('heading', { level: 1, name: 'Edit product' })
    // The product's saved margin is authoritative in edit mode; the settings
    // default must not replace it.
    await waitFor(() => expect(marginField()).toHaveValue(10))
    // 9.25 / (1 - 10/100) = 10.28
    expect(suggestedHint()).toHaveTextContent(
      'Suggested price: 10.28 (10% gross margin)',
    )
  })
})
