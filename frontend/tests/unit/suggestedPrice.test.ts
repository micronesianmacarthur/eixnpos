/**
 * Unit tests for the product form's markup-margin helpers.
 *
 * Retail price is no longer suggested or entered on the product form (price is
 * derived by the receiving flow), so this module only covers the margin value
 * that seeds a new product's markup-margin input: the 15% fallback and the
 * range/numeric rules.
 */
import { describe, expect, it } from 'vitest'

import {
  DEFAULT_TARGET_MARGIN_PERCENT,
  resolveTargetMarginPercent,
} from '../../src/suggestedPrice'

describe('resolveTargetMarginPercent', () => {
  it('defaults to 15 percent', () => {
    expect(DEFAULT_TARGET_MARGIN_PERCENT).toBe(15)
  })

  it('keeps valid configured margins, including boundaries', () => {
    expect(resolveTargetMarginPercent(15)).toBe(15)
    expect(resolveTargetMarginPercent(18.5)).toBe(18.5)
    expect(resolveTargetMarginPercent(0)).toBe(0)
    // 100 is storable in Settings but unusable as a prefilled margin here.
    expect(resolveTargetMarginPercent(99.99)).toBe(99.99)
  })

  it('accepts a numeric string from the settings API', () => {
    expect(resolveTargetMarginPercent('18.5')).toBe(18.5)
    expect(resolveTargetMarginPercent(' 15 ')).toBe(15)
  })

  it('falls back to 15 when the value is missing', () => {
    expect(resolveTargetMarginPercent(undefined)).toBe(15)
    expect(resolveTargetMarginPercent(null)).toBe(15)
    expect(resolveTargetMarginPercent('')).toBe(15)
    expect(resolveTargetMarginPercent('   ')).toBe(15)
  })

  it('falls back to 15 when the value is not a usable percentage', () => {
    expect(resolveTargetMarginPercent('abc')).toBe(15)
    expect(resolveTargetMarginPercent(Number.NaN)).toBe(15)
    expect(resolveTargetMarginPercent(Number.POSITIVE_INFINITY)).toBe(15)
    expect(resolveTargetMarginPercent(-1)).toBe(15)
    expect(resolveTargetMarginPercent(100.01)).toBe(15)
    expect(resolveTargetMarginPercent(true)).toBe(15)
    expect(resolveTargetMarginPercent({})).toBe(15)
    expect(resolveTargetMarginPercent([])).toBe(15)
  })

  it('treats the storable 100% margin as unusable', () => {
    // Settings accepts 0-100 inclusive; the form's prefill treats 100 as
    // unusable and falls back rather than seeding a 100% markup.
    expect(resolveTargetMarginPercent(100)).toBe(15)
    expect(resolveTargetMarginPercent('100')).toBe(15)
  })
})
