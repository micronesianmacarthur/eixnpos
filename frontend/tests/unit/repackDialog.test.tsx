// @vitest-environment jsdom
/**
 * Component tests for the Repack dialog's multi-parent selection contract
 * (B2 / R1.10 / AC-44).
 *
 * A child product with two pack parents (6/pack and 12/pack) must NOT let the
 * operator confirm a repack until they have chosen a target — the old fallback
 * silently sent the POST to the first parent. These tests pin: Confirm is
 * disabled with two candidates and no selection, is enabled once a real
 * selection is made, and the POST body's ``target_product`` matches the chosen
 * candidate.
 */
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '@testing-library/jest-dom/vitest'

import { apiFetch, ApiError } from '../../src/api'
import RepackDialog from '../../src/RepackDialog'
import type { RepackProduct } from '../../src/repackMath'

// Keep the real `ApiError` class so the dialog's `instanceof ApiError` branch
// (which surfaces a DRF field-level 400 message) is exercised.
vi.mock('../../src/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../src/api')>()
  return { ...actual, apiFetch: vi.fn() }
})
const mockedFetch = vi.mocked(apiFetch)

function child(overrides: Partial<RepackProduct> = {}): RepackProduct {
  return {
    id: 9,
    sku: 'DIA-0009',
    name: 'Single',
    quantity: 26,
    unit_product: null,
    units_per_pack: null,
    cost: '1.00',
    markup_margin: '15',
    pack_parents: [
      { id: 5, sku: 'DIA-0005', name: 'Six', units_per_pack: 6 },
      { id: 7, sku: 'DIA-0007', name: 'Twelve', units_per_pack: 12 },
    ],
    ...overrides,
  }
}

function productsById(): Map<number, RepackProduct> {
  const m = new Map<number, RepackProduct>()
  m.set(9, child())
  m.set(5, {
    id: 5, sku: 'DIA-0005', name: 'Six', quantity: 10,
    unit_product: 9, units_per_pack: 6, cost: '6.00', markup_margin: '15',
  })
  m.set(7, {
    id: 7, sku: 'DIA-0007', name: 'Twelve', quantity: 3,
    unit_product: 9, units_per_pack: 12, cost: '12.00', markup_margin: '10',
  })
  return m
}

function renderDialog(onSuccess = vi.fn()) {
  const onClose = vi.fn()
  render(
    <RepackDialog
      product={child()}
      productsById={productsById()}
      onClose={onClose}
      onSuccess={onSuccess}
    />,
  )
  return { onClose, onSuccess }
}

async function typeQty(value: string) {
  await userEvent.type(screen.getByLabelText('Source quantity'), value)
}

async function chooseTarget(value: string) {
  await userEvent.selectOptions(screen.getByLabelText('Target pack'), value)
}

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('RepackDialog multi-parent selection (B2 / AC-44)', () => {
  it('keeps Confirm disabled with two candidates and no selection', async () => {
    renderDialog()
    // Two pack parents → the "— Select target —" chooser is shown.
    expect(screen.getByLabelText('Target pack')).toBeInTheDocument()
    const confirm = screen.getByRole('button', { name: 'Confirm repack' })
    expect(confirm).toBeDisabled()
    // Typing a quantity alone must not enable Confirm.
    await typeQty('12')
    expect(screen.getByRole('button', { name: 'Confirm repack' })).toBeDisabled()
    expect(mockedFetch).not.toHaveBeenCalled()
  })

  it('enables Confirm after a real selection and POSTs the chosen candidate', async () => {
    const { onSuccess } = renderDialog()
    await typeQty('12')
    await chooseTarget('7') // the <option value="7">Twelve…</option>
    const confirm = screen.getByRole('button', { name: 'Confirm repack' })
    expect(confirm).toBeEnabled()

    mockedFetch.mockResolvedValue({ reference: 'RP-XYZ' })
    await userEvent.click(confirm)

    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('RP-XYZ'))
    expect(mockedFetch).toHaveBeenCalledTimes(1)
    const [path, init] = mockedFetch.mock.calls[0]
    expect(path).toBe('/api/inventory/repack/')
    const body = JSON.parse(init.body as string)
    // Must hit the *chosen* parent (Twelve, id 7), never the first (Six, id 5).
    expect(body.target_product).toBe(7)
    expect(body.source_product).toBe(9)
    expect(body.source_quantity).toBe(12)
  })

  it('keeps auto-select only for the single-candidate case', async () => {
    const single = child({
      pack_parents: [{ id: 5, sku: 'DIA-0005', name: 'Six', units_per_pack: 6 }],
    })
    const onSuccess = vi.fn()
    render(
      <RepackDialog
        product={single}
        productsById={productsById()}
        onClose={vi.fn()}
        onSuccess={onSuccess}
      />,
    )
    // Single candidate → no chooser; a valid quantity pre-enables Confirm.
    expect(screen.queryByLabelText('Target pack')).not.toBeInTheDocument()
    await typeQty('6')
    expect(screen.getByRole('button', { name: 'Confirm repack' })).toBeEnabled()
    mockedFetch.mockResolvedValue({ reference: 'RP-SINGLE' })
    await userEvent.click(screen.getByRole('button', { name: 'Confirm repack' }))
    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('RP-SINGLE'))
    const body = JSON.parse(mockedFetch.mock.calls[0][1].body as string)
    expect(body.target_product).toBe(5)
  })
})

describe('RepackDialog child unit cost and selling price', () => {
  /** A 6-pack at $6.00 splitting into single units that carry a 15% margin. */
  function pack(overrides: Partial<RepackProduct> = {}): RepackProduct {
    return {
      id: 5,
      sku: 'PK-6',
      name: 'Six pack',
      quantity: 10,
      unit_product: 9,
      units_per_pack: 6,
      unit_product_sku: 'UNIT-1',
      unit_product_name: 'Single bottle',
      cost: '6.00',
      markup_margin: '15',
      ...overrides,
    }
  }

  function renderSplit(onSuccess = vi.fn()) {
    const products = new Map<number, RepackProduct>()
    products.set(5, pack())
    products.set(9, child())
    render(
      <RepackDialog
        product={pack()}
        productsById={products}
        onClose={vi.fn()}
        onSuccess={onSuccess}
      />,
    )
    return { onSuccess }
  }

  const costField = () =>
    screen.getByLabelText('Child unit cost') as HTMLInputElement
  const priceField = () =>
    screen.getByLabelText('Child selling price') as HTMLInputElement
  const confirm = () => screen.getByRole('button', { name: 'Confirm repack' })

  function postedBody(): Record<string, unknown> {
    const init = mockedFetch.mock.calls[0]?.[1]
    return JSON.parse(String(init?.body))
  }

  async function submitQty(value: string) {
    await typeQty(value)
    await userEvent.click(confirm())
  }

  it('prefills the cost from the parent cost ÷ ratio and the price from the target margin', () => {
    renderSplit()
    // 6.00 / 6 = 1.00; 1.00 / 0.85 = 1.176… → ceil to the nickel → 1.20
    expect(costField()).toHaveValue('1.00')
    expect(priceField()).toHaveValue('1.20')
    expect(screen.getByText(/Suggested \$1\.00/)).toBeInTheDocument()
    expect(screen.getByText(/15% margin/)).toBeInTheDocument()
  })

  it('re-derives the selling price when the child unit cost is edited', async () => {
    renderSplit()
    await userEvent.clear(costField())
    await userEvent.type(costField(), '3.00')
    // 3.00 / 0.85 = 3.529… → 3.55
    expect(priceField()).toHaveValue('3.55')
  })

  it('keeps an explicitly typed selling price when the cost changes afterwards', async () => {
    renderSplit()
    await userEvent.clear(priceField())
    await userEvent.type(priceField(), '4.00')
    await userEvent.clear(costField())
    await userEvent.type(costField(), '3.00')
    expect(priceField()).toHaveValue('4.00')
  })

  it('shows a field error and blocks submission for a negative cost', async () => {
    renderSplit()
    await typeQty('2')
    await userEvent.clear(costField())
    await userEvent.type(costField(), '-1')

    expect(
      await screen.findByText('Enter a child unit cost (0 or greater), or leave it blank.'),
    ).toBeInTheDocument()
    expect(costField()).toHaveAttribute('aria-invalid', 'true')
    expect(confirm()).toBeDisabled()
    expect(mockedFetch).not.toHaveBeenCalled()
  })

  it('rejects a selling price with more than two decimal places', async () => {
    renderSplit()
    await typeQty('2')
    await userEvent.clear(priceField())
    await userEvent.type(priceField(), '1.005')

    expect(
      await screen.findByText(
        'Enter a child selling price with at most 2 decimal places, or leave it blank.',
      ),
    ).toBeInTheDocument()
    expect(confirm()).toBeDisabled()
  })

  it('submits both values with the repack request', async () => {
    const { onSuccess } = renderSplit()
    mockedFetch.mockResolvedValue({ reference: 'RP-COST' })
    await submitQty('2')

    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('RP-COST'))
    const body = postedBody()
    expect(body).toMatchObject({
      source_product: 5,
      target_product: 9,
      source_quantity: 2,
      child_unit_cost: '1.00',
      child_selling_price: '1.20',
    })
  })

  it('submits an operator override verbatim', async () => {
    renderSplit()
    mockedFetch.mockResolvedValue({ reference: 'RP-OVERRIDE' })
    await userEvent.clear(costField())
    await userEvent.type(costField(), '2.50')
    await userEvent.clear(priceField())
    await userEvent.type(priceField(), '5.00')
    await submitQty('2')

    const body = postedBody()
    expect(body.child_unit_cost).toBe('2.50')
    expect(body.child_selling_price).toBe('5.00')
  })

  it('omits cleared fields so the server derives its own defaults', async () => {
    const { onSuccess } = renderSplit()
    mockedFetch.mockResolvedValue({ reference: 'RP-BLANK' })
    await userEvent.clear(costField())
    await userEvent.clear(priceField())
    await submitQty('2')

    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('RP-BLANK'))
    const body = postedBody()
    expect(body).not.toHaveProperty('child_unit_cost')
    expect(body).not.toHaveProperty('child_selling_price')
    expect(body).toMatchObject({ source_product: 5, target_product: 9, source_quantity: 2 })
  })

  it('restores the suggested values after an override', async () => {
    renderSplit()
    await userEvent.clear(costField())
    await userEvent.type(costField(), '3.00')
    await userEvent.click(screen.getByRole('button', { name: 'Restore suggested values' }))

    expect(costField()).toHaveValue('1.00')
    expect(priceField()).toHaveValue('1.20')
    expect(
      screen.queryByRole('button', { name: 'Restore suggested values' }),
    ).not.toBeInTheDocument()
  })

  it('surfaces a backend field error and keeps the dialog open', async () => {
    renderSplit()
    mockedFetch.mockRejectedValue(
      new ApiError('Enter a child unit cost (0 or greater), or leave it blank.', 400, {
        child_unit_cost: ['Enter a child unit cost (0 or greater), or leave it blank.'],
      }),
    )
    await submitQty('2')

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Enter a child unit cost (0 or greater), or leave it blank.',
    )
    expect(screen.getByRole('dialog', { name: 'Repack stock' })).toBeInTheDocument()
    await waitFor(() => expect(confirm()).toBeEnabled())
  })
})
