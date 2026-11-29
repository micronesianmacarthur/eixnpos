// @vitest-environment jsdom
/**
 * Behavioural tests for the suggested_price helper text requirement.
 *
 * Requirement: the calculated `suggested_price` is shown as READ-ONLY HELPER
 * TEXT directly beneath the Retail Price input — not as a separate form
 * input. These tests pin that contract; they are expected to stay RED until
 * the implementation (suggested_price helper text under Retail Price) lands.
 *
 * The pure formula is covered in `suggestedPrice.test.ts` and the current
 * read-only *input* wiring in `productSuggestedPrice.test.tsx`; the latter
 * must be updated once the helper-text UI replaces the separate field.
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

type Handler = (url: string, init?: RequestInit) => unknown | Promise<unknown>

/** Install an apiFetch stub; unmatched URLs fail loudly. */
function routeApi(handlers: Record<string, Handler>) {
  mockedFetch.mockImplementation(async (url: string) => {
    const match = Object.keys(handlers).find((key) => url.startsWith(key))
    if (!match) throw new Error(`Unexpected apiFetch in test: ${url}`)
    return handlers[match](url)
  })
}

/** Default handlers for rendering the New product form. */
function baseHandlers(pricing: Handler): Record<string, Handler> {
  return {
    '/api/settings/pricing/': pricing,
    '/api/suppliers/': () => [],
    '/api/categories/': () => [],
    '/api/products/': () => [],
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

const retailField = () => screen.getByRole('spinbutton', { name: 'Retail price' })
const costField = () => screen.getByRole('spinbutton', { name: 'Cost' })

/**
 * Resolve the suggested-price helper element: the node pointed at by the
 * Retail price input's aria-describedby, falling back to text search.
 */
function helperElement(container: HTMLElement): HTMLElement {
  const describedBy = retailField().getAttribute('aria-describedby')
  if (describedBy) {
    for (const id of describedBy.split(/\s+/).filter(Boolean)) {
      const el = container.querySelector<HTMLElement>(`#${CSS.escape(id)}`)
      if (el?.textContent?.startsWith('Suggested price:')) return el
    }
  }
  const byText = screen.queryByText(/117\.65|235\.29/)
  if (!byText) {
    throw new Error(
      'No suggested-price helper text found: neither aria-describedby of ' +
        'the Retail price input nor visible text "117.65" / "235.29" matched',
    )
  }
  return byText
}

const isFormControl = (el: Element) =>
  el.tagName === 'INPUT' || el.tagName === 'SELECT' || el.tagName === 'TEXTAREA'

describe('ProductPage suggested price helper text', () => {
  beforeEach(() => {
    mockedFetch.mockReset()
  })

  afterEach(() => {
    cleanup()
  })

  it('renders helper text directly beneath the Retail price input', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 15 })))
    const { container } = renderCreateForm()
    // Initial gate: the helper span exists once the form has rendered
    // (initial cost 0.00 => "Suggested price: 0.00 (15% gross margin)").
    await waitFor(() =>
      expect(screen.getByText(/^Suggested price:/)).toBeInTheDocument(),
    )

    await userEvent.clear(costField())
    await userEvent.type(costField(), '100')

    const retail = retailField()
    const helper = helperElement(container)

    // Same field group: the helper lives inside the Retail price field's
    // container, immediately after the input (no other form control between).
    const retailContainer = retail.closest('.mm-field') ?? retail.parentElement
    expect(retailContainer).not.toBeNull()
    expect(retailContainer!.contains(helper)).toBe(true)

    const siblings = Array.from(retailContainer!.children)
    const between = siblings.slice(
      siblings.indexOf(retail) + 1,
      siblings.indexOf(helper),
    )
    expect(between.filter(isFormControl)).toEqual([])
    expect(siblings.indexOf(helper)).toBeGreaterThan(siblings.indexOf(retail))
  })

  it('displays the calculated suggested_price value', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 15 })))
    const { container } = renderCreateForm()
    // Initial gate: the helper span exists once the form has rendered
    // (initial cost 0.00 => "Suggested price: 0.00 (15% gross margin)").
    await waitFor(() =>
      expect(screen.getByText(/^Suggested price:/)).toBeInTheDocument(),
    )

    await userEvent.clear(costField())
    await userEvent.type(costField(), '100')

    // 100 / (1 - 15/100) = 117.65 (gross margin, rounded to cents)
    expect(helperElement(container).textContent).toContain('117.65')
  })

  it('is read-only: the helper is not an editable form input', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 15 })))
    const { container } = renderCreateForm()
    // Initial gate: the helper span exists once the form has rendered
    // (initial cost 0.00 => "Suggested price: 0.00 (15% gross margin)").
    await waitFor(() =>
      expect(screen.getByText(/^Suggested price:/)).toBeInTheDocument(),
    )

    await userEvent.clear(costField())
    await userEvent.type(costField(), '100')

    expect(isFormControl(helperElement(container))).toBe(false)
  })

  it('does not render a separate suggested_price form input', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 15 })))
    const { container } = renderCreateForm()
    // Initial gate: the helper span exists once the form has rendered
    // (initial cost 0.00 => "Suggested price: 0.00 (15% gross margin)").
    await waitFor(() =>
      expect(screen.getByText(/^Suggested price:/)).toBeInTheDocument(),
    )

    // No textbox/spinbutton is labelled as the suggested price.
    expect(
      screen.queryByRole('textbox', { name: /suggested price/i }),
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole('spinbutton', { name: /suggested price/i }),
    ).not.toBeInTheDocument()
    expect(
      container.querySelector('input[aria-label="Suggested price"]'),
    ).toBeNull()
  })

  it('updates when the pricing inputs change', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 15 })))
    const { container } = renderCreateForm()
    // Initial gate: the helper span exists once the form has rendered
    // (initial cost 0.00 => "Suggested price: 0.00 (15% gross margin)").
    await waitFor(() =>
      expect(screen.getByText(/^Suggested price:/)).toBeInTheDocument(),
    )

    await userEvent.clear(costField())
    await userEvent.type(costField(), '100')
    expect(helperElement(container).textContent).toContain('117.65')

    await userEvent.clear(costField())
    await userEvent.type(costField(), '200')
    // 200 / (1 - 15/100) = 235.29
    expect(helperElement(container).textContent).toContain('235.29')

    // Empty cost: nothing to calculate, no stale value shown.
    await userEvent.clear(costField())
    expect(helperElement(container).textContent).not.toContain('235.29')
  })

  it('associates the helper text with the Retail price input for accessibility', async () => {
    routeApi(baseHandlers(() => ({ default_target_margin_percent: 15 })))
    const { container } = renderCreateForm()
    // Initial gate: the helper span exists once the form has rendered
    // (initial cost 0.00 => "Suggested price: 0.00 (15% gross margin)").
    await waitFor(() =>
      expect(screen.getByText(/^Suggested price:/)).toBeInTheDocument(),
    )

    await userEvent.clear(costField())
    await userEvent.type(costField(), '100')

    const describedBy = retailField().getAttribute('aria-describedby')
    expect(describedBy).not.toBeNull()
    for (const id of describedBy!.split(/\s+/).filter(Boolean)) {
      expect(
        container.querySelector(`#${CSS.escape(id)}`),
        `aria-describedby references missing id "${id}"`,
      ).not.toBeNull()
    }
    // At least one described-by target carries the calculated value.
    const targets = describedBy!
      .split(/\s+/)
      .filter(Boolean)
      .map((id) => container.querySelector(`#${CSS.escape(id)}`))
      .filter((el): el is HTMLElement => el !== null)
    expect(targets.some((el) => el.textContent?.includes('117.65'))).toBe(true)
  })
})
