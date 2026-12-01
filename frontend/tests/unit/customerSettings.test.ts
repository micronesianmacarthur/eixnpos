/**
 * Unit tests for the Customers tab's On Account Limit parsing/formatting.
 *
 * The client rules mirror the backend's and the `Customer.credit_limit` field
 * (`DecimalField(max_digits=12, decimal_places=2)`): an amount between 0 and
 * 9,999,999,999.99 inclusive with at most two fraction digits. Trailing zeros
 * are not extra precision (500.500 === 500.5), matching the backend Decimal
 * comparison.
 */
import { describe, expect, it } from 'vitest'

import {
  DEFAULT_ON_ACCOUNT_LIMIT,
  MAX_ON_ACCOUNT_LIMIT,
  ON_ACCOUNT_LIMIT_DECIMALS_ERROR,
  ON_ACCOUNT_LIMIT_RANGE_ERROR,
  formatOnAccountLimit,
  onAccountLimitFromSettings,
  parseOnAccountLimit,
} from '../../src/customerSettings'

describe('parseOnAccountLimit', () => {
  it.each([
    ['0', 0],
    ['500', 500],
    ['500.5', 500.5],
    ['0.01', 0.01],
    [' 1250.25 ', 1250.25],
    ['500.500', 500.5],
    ['.75', 0.75],
    ['9999999999.99', MAX_ON_ACCOUNT_LIMIT],
  ])('accepts %j as %d', (raw, expected) => {
    expect(parseOnAccountLimit(raw)).toEqual({ ok: true, value: expected })
  })

  it.each([
    '',
    '   ',
    'abc',
    '1e3',
    '0x10',
    '$500',
    '500 dollars',
    '-0.01',
    '-500',
    '10000000000',
    '9999999999.991',
    'Infinity',
    'NaN',
  ])('rejects %j with the range message', (raw) => {
    expect(parseOnAccountLimit(raw)).toEqual({ ok: false, error: ON_ACCOUNT_LIMIT_RANGE_ERROR })
  })

  it('rejects more than two fraction digits with a precision message', () => {
    expect(parseOnAccountLimit('500.555')).toEqual({
      ok: false,
      error: ON_ACCOUNT_LIMIT_DECIMALS_ERROR,
    })
    expect(parseOnAccountLimit('0.001')).toEqual({
      ok: false,
      error: ON_ACCOUNT_LIMIT_DECIMALS_ERROR,
    })
  })

  it('says where the boundary is', () => {
    expect(ON_ACCOUNT_LIMIT_RANGE_ERROR).toBe('Enter an amount between 0 and 9999999999.99.')
  })
})

describe('onAccountLimitFromSettings', () => {
  it('reads the configured number', () => {
    expect(onAccountLimitFromSettings({ default_on_account_limit: 1250.5 })).toBe(1250.5)
  })

  it('reads zero as a real value, not as "unset"', () => {
    expect(onAccountLimitFromSettings({ default_on_account_limit: 0 })).toBe(0)
  })

  it('falls back to 0 when the value is absent or unusable', () => {
    expect(DEFAULT_ON_ACCOUNT_LIMIT).toBe(0)
    expect(onAccountLimitFromSettings({})).toBe(0)
    expect(onAccountLimitFromSettings(null)).toBe(0)
    expect(onAccountLimitFromSettings(undefined)).toBe(0)
    expect(onAccountLimitFromSettings({ default_on_account_limit: 'nope' })).toBe(0)
    expect(onAccountLimitFromSettings({ default_on_account_limit: -1 })).toBe(0)
    expect(onAccountLimitFromSettings({ default_on_account_limit: 1e10 })).toBe(0)
    expect(onAccountLimitFromSettings({ default_on_account_limit: Number.NaN })).toBe(0)
  })

  it('accepts a numeric string from a lenient server', () => {
    expect(onAccountLimitFromSettings({ default_on_account_limit: '500.00' })).toBe(500)
  })
})

describe('formatOnAccountLimit', () => {
  it('renders without trailing zeros', () => {
    expect(formatOnAccountLimit(0)).toBe('0')
    expect(formatOnAccountLimit(500)).toBe('500')
    expect(formatOnAccountLimit(1250.5)).toBe('1250.5')
  })
})
