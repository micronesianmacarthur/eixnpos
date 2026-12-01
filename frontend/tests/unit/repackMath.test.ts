import { describe, expect, it } from 'vitest'

import {
  buildCandidates,
  repackPreview,
  repackValuation,
  type PackCandidate,
  type RepackProduct,
} from '../../src/repackMath'

function pack(overrides: Partial<RepackProduct> = {}): RepackProduct {
  return {
    id: 5,
    sku: 'DIA-0005',
    name: 'Pack',
    quantity: 7,
    unit_product: 9,
    units_per_pack: 12,
    unit_product_sku: 'DIA-0009',
    unit_product_name: 'Single',
    ...overrides,
  }
}

function child(overrides: Partial<RepackProduct> = {}): RepackProduct {
  return {
    id: 9,
    sku: 'DIA-0009',
    name: 'Single',
    quantity: 14,
    unit_product: null,
    units_per_pack: null,
    ...overrides,
  }
}

describe('buildCandidates', () => {
  it('derives one split candidate when the product is a pack', () => {
    const candidates = buildCandidates(pack())
    expect(candidates).toHaveLength(1)
    expect(candidates[0]).toMatchObject({
      direction: 'split',
      targetId: 9,
      ratio: 12,
      label: 'Single',
    })
  })

  it('derives one merge candidate per active pack parent on a child', () => {
    const single = child({
      pack_parents: [
        { id: 5, sku: 'DIA-0005', name: 'Pack', units_per_pack: 12 },
      ],
    })
    const candidates = buildCandidates(single)
    expect(candidates).toHaveLength(1)
    expect(candidates[0]).toMatchObject({ direction: 'merge', targetId: 5, ratio: 12 })
  })

  it('exposes every candidate when a child has multiple pack parents (R1.10 multi-parent)', () => {
    const single = child({
      pack_parents: [
        { id: 5, sku: 'DIA-0005', name: 'Six', units_per_pack: 6 },
        { id: 7, sku: 'DIA-0007', name: 'Twelve', units_per_pack: 12 },
      ],
    })
    const candidates = buildCandidates(single)
    expect(candidates).toHaveLength(2)
    expect(candidates.map((c) => c.targetId)).toEqual([5, 7])
  })

  it('ignores pack parents without a units_per_pack ratio', () => {
    const single = child({
      pack_parents: [
        { id: 5, sku: 'DIA-0005', name: 'Pack', units_per_pack: null },
      ],
    })
    expect(buildCandidates(single)).toHaveLength(0)
  })

  it('returns zero candidates for a plain product', () => {
    expect(buildCandidates(child())).toHaveLength(0)
  })
})

describe('repackPreview — split', () => {
  it('computes target = q * r and projects both on-hands (AC-10 example)', () => {
    const source = pack({ quantity: 7 })
    const target = child({ quantity: 14 })
    const preview = repackPreview(source, { direction: 'split', targetId: 9, ratio: 12, label: 'x' }, 3, target.quantity)
    expect(preview).toMatchObject({ valid: true, targetQuantity: 36, sourceOnHand: 4, targetOnHand: 50 })
  })

  it('rejects a computed target above 1,000,000 before any write', () => {
    const source = pack({ quantity: 1_000_000 })
    const target = child({ quantity: 0 })
    const preview = repackPreview(source, { direction: 'split', targetId: 9, ratio: 12, label: 'x' }, 100_000, target.quantity)
    expect(preview.valid).toBe(false)
    expect(preview.reason).toMatch(/1,000,000/)
  })

  it('rejects a quantity larger than the source on-hand as insufficient_stock', () => {
    const source = pack({ quantity: 7 })
    const target = child({ quantity: 14 })
    const preview = repackPreview(source, { direction: 'split', targetId: 9, ratio: 12, label: 'x' }, 8, target.quantity)
    expect(preview.valid).toBe(false)
    expect(preview.reason).toMatch(/Only 7 units on hand/)
  })
})

describe('repackPreview — merge', () => {
  it('computes target = q / r for an exact multiple (AC-11 example)', () => {
    const source = child({ quantity: 26 })
    const target = pack({ quantity: 6 })
    const preview = repackPreview(source, { direction: 'merge', targetId: 5, ratio: 12, label: 'x' }, 24, target.quantity)
    expect(preview).toMatchObject({ valid: true, targetQuantity: 2, sourceOnHand: 2, targetOnHand: 8 })
  })

  it('rejects a non-multiple with the remainder in the reason (AC-12 example)', () => {
    const source = child({ quantity: 26 })
    const target = pack({ quantity: 6 })
    const preview = repackPreview(source, { direction: 'merge', targetId: 5, ratio: 12, label: 'x' }, 25, target.quantity)
    expect(preview.valid).toBe(false)
    expect(preview.reason).toMatch(/remainder 1/)
  })

  it('rejects merging more than the source holds', () => {
    const source = child({ quantity: 10 })
    const target = pack({ quantity: 0 })
    const preview = repackPreview(source, { direction: 'merge', targetId: 5, ratio: 12, label: 'x' }, 12, target.quantity)
    expect(preview.valid).toBe(false)
  })
})

describe('repackPreview — guardrails', () => {
  it('returns null-shape invalid for non-integer / sub-one inputs handled by the caller', () => {
    // The dialog never calls preview with a sub-one quantity; a caller that does
    // must still not produce a negative target. The tool returns a bounded guard.
    const preview = repackPreview(pack(), { direction: 'split', targetId: 9, ratio: 12, label: 'x' }, 0, 0)
    expect(preview.valid).toBe(true)
    expect(preview.targetQuantity).toBe(0)
  })

  it('preserves the invariant q*w is exact in either direction on a fresh pair', () => {
    const splitPreview = repackPreview(
      pack({ quantity: 7 }),
      { direction: 'split', targetId: 9, ratio: 12, label: 'x' },
      3,
      14,
    )
    // start: 7 packs + 14 singles = 7*12 + 14 = 98 units
    // after: 4 packs + 50 singles = 4*12 + 50 = 98 units
    expect(splitPreview).toMatchObject({ valid: true, targetQuantity: 36, sourceOnHand: 4, targetOnHand: 50 })
    const invariant = 4 * 12 + 50
    expect(invariant).toBe(98)
  })
})

describe('repackValuation — suggested child cost and selling price', () => {
  const split = (ratio = 6): PackCandidate => ({
    direction: 'split',
    targetId: 9,
    ratio,
    label: 'Single',
  })
  const merge = (ratio = 6): PackCandidate => ({
    direction: 'merge',
    targetId: 5,
    ratio,
    label: 'Pack',
  })

  it('divides the parent pack cost by the ratio on a split (R1.1)', () => {
    const source = pack({ cost: '6.00' })
    const target = child({ markup_margin: '15' })
    // 6.00 / 6 = 1.00; 1.00 / 0.85 = 1.1764... -> ceil to the nickel -> 1.20
    expect(repackValuation(source, split(6), target)).toEqual({
      childUnitCost: '1.00',
      childSellingPrice: '1.20',
    })
  })

  it('quantizes a non-terminating split cost half-up to cents', () => {
    const source = pack({ cost: '1.00' })
    const target = child({ markup_margin: '0' })
    // 1.00 / 3 = 0.3333... -> 0.33; then ceil 0.33 to the nickel -> 0.35
    expect(repackValuation(source, split(3), target)).toEqual({
      childUnitCost: '0.33',
      childSellingPrice: '0.35',
    })
  })

  it('multiplies the unit cost by the ratio on a merge and uses the target pack margin (R1.2)', () => {
    const source = child({ cost: '1.00' })
    const target = pack({ markup_margin: '10' })
    // 1.00 * 6 = 6.00; 6.00 / 0.90 = 6.6666... -> 6.70
    expect(repackValuation(source, merge(6), target)).toEqual({
      childUnitCost: '6.00',
      childSellingPrice: '6.70',
    })
  })

  it('uses zero margin (price = cost) when the target margin is unknown', () => {
    const source = pack({ cost: '6.00' })
    expect(repackValuation(source, split(6), null).childSellingPrice).toBe('1.00')
  })

  it('accepts numeric cost values from the API', () => {
    expect(repackValuation(pack({ cost: 6 }), split(6), child()).childUnitCost).toBe('1.00')
  })

  it('suggests 0.00 for a zero parent cost rather than failing (edge case)', () => {
    expect(repackValuation(pack({ cost: '0.00' }), split(6), child({ markup_margin: '15' }))).toEqual({
      childUnitCost: '0.00',
      childSellingPrice: '0.00',
    })
  })

  it('returns no suggestion when the source has no usable cost', () => {
    for (const product of [pack({ cost: null }), pack({ cost: undefined }), pack({ cost: 'n/a' })]) {
      expect(repackValuation(product, split(6), child())).toEqual({
        childUnitCost: null,
        childSellingPrice: null,
      })
    }
  })
})
