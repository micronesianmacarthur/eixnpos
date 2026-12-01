import { describe, expect, it } from 'vitest';

import {
  deriveNickelPrice,
  deriveRetailPrice,
  formatRetailPrice,
  parseOptionalMoney,
  parseRetailPrice,
  parseUnitCost,
  RETAIL_PRICE_DECIMALS_ERROR,
  RETAIL_PRICE_FORMAT_ERROR,
  RETAIL_PRICE_MAX_ERROR,
  UNIT_COST_DECIMALS_ERROR,
  UNIT_COST_FORMAT_ERROR,
  UNIT_COST_MAX_ERROR,
  UNIT_COST_REQUIRED_ERROR,
} from '../../src/retailPrice';

describe('parseUnitCost', () => {
  it('accepts plain decimals with at most two fraction digits', () => {
    expect(parseUnitCost('0')).toEqual({ ok: true, value: 0 });
    expect(parseUnitCost(' 4.50 ')).toEqual({ ok: true, value: 4.5 });
    expect(parseUnitCost('.5')).toEqual({ ok: true, value: 0.5 });
    expect(parseUnitCost('9999999999.99')).toEqual({
      ok: true,
      value: 9_999_999_999.99,
    });
  });

  it('reports a required value for blank input', () => {
    expect(parseUnitCost('')).toEqual({ ok: false, error: UNIT_COST_REQUIRED_ERROR });
    expect(parseUnitCost('   ')).toEqual({ ok: false, error: UNIT_COST_REQUIRED_ERROR });
  });

  it('rejects exponents, hex, percent and negative values', () => {
    for (const raw of ['1e3', '0x10', '15%', '-1', 'abc', '1,50']) {
      expect(parseUnitCost(raw)).toEqual({ ok: false, error: UNIT_COST_FORMAT_ERROR });
    }
  });

  it('rejects more than two significant fraction digits', () => {
    expect(parseUnitCost('1.005')).toEqual({
      ok: false,
      error: UNIT_COST_DECIMALS_ERROR,
    });
    // Trailing zeros do not add precision.
    expect(parseUnitCost('1.230')).toEqual({ ok: true, value: 1.23 });
  });

  it('rejects values above the DecimalField(12,2) maximum', () => {
    expect(parseUnitCost('10000000000')).toEqual({
      ok: false,
      error: UNIT_COST_MAX_ERROR,
    });
  });
});

describe('parseRetailPrice', () => {
  it('treats blank input as "no price typed" (null), not zero', () => {
    expect(parseRetailPrice('')).toEqual({ ok: true, value: null });
    expect(parseRetailPrice('   ')).toEqual({ ok: true, value: null });
  });

  it('accepts decimals, 0 and values below the unit cost unchanged', () => {
    expect(parseRetailPrice('0')).toEqual({ ok: true, value: '0' });
    expect(parseRetailPrice('0.01')).toEqual({ ok: true, value: '0.01' });
    expect(parseRetailPrice(' 12.34 ')).toEqual({ ok: true, value: '12.34' });
    expect(parseRetailPrice('9999999999.99')).toEqual({
      ok: true,
      value: '9999999999.99',
    });
  });

  it('rejects exponents, hex, percent and negative values', () => {
    for (const raw of ['1e3', '0x10', '15%', '-1', 'abc', '1,50']) {
      expect(parseRetailPrice(raw)).toEqual({
        ok: false,
        error: RETAIL_PRICE_FORMAT_ERROR,
      });
    }
  });

  it('rejects any fraction longer than two digits, trailing zeros included', () => {
    // `ReceiveSerializer.price` is DecimalField(12, 2): '1.230' and '12.500' are
    // max_decimal_places errors server-side, so the UI must reject them too.
    for (const raw of ['1.005', '1.230', '12.500', '0.000']) {
      expect(parseRetailPrice(raw)).toEqual({
        ok: false,
        error: RETAIL_PRICE_DECIMALS_ERROR,
      });
    }
    expect(parseRetailPrice('12.50')).toEqual({ ok: true, value: '12.50' });
  });

  it('rejects values above the DecimalField(12,2) maximum', () => {
    expect(parseRetailPrice('10000000000')).toEqual({
      ok: false,
      error: RETAIL_PRICE_MAX_ERROR,
    });
  });
});

describe('deriveRetailPrice', () => {
  it('matches the backend worked examples', () => {
    // backend/products/tests.py: price_from_cost assertions
    expect(deriveRetailPrice('100', '15')).toBe('117.65');
    expect(deriveRetailPrice('100.00', '15.00')).toBe('117.65');
    expect(deriveRetailPrice('8.00', '25.00')).toBe('10.67');
    expect(deriveRetailPrice('10.00', '10.00')).toBe('11.11');
    expect(deriveRetailPrice('1.00', '12.50')).toBe('1.14');
    expect(deriveRetailPrice('7.25', '0')).toBe('7.25');
    expect(deriveRetailPrice('0', '20')).toBe('0.00');
  });

  it('falls back to the unit cost when the margin is outside 0 <= m < 100', () => {
    expect(deriveRetailPrice('100.00', '100')).toBe('100.00');
    expect(deriveRetailPrice('12.34', '-5')).toBe('12.34');
    expect(deriveRetailPrice('12.34', '150')).toBe('12.34');
  });

  it('rounds half up on cents', () => {
    // 1 / 0.875 = 1.142857... -> 1.14
    expect(deriveRetailPrice('1', '12.5')).toBe('1.14');
    // 1 / 0.8 = 1.25 exactly
    expect(deriveRetailPrice('1', '20')).toBe('1.25');
  });

  it('returns 0.00 for unusable input instead of NaN', () => {
    expect(deriveRetailPrice('', '15')).toBe('0.00');
    expect(deriveRetailPrice('abc', '15')).toBe('0.00');
  });
});

describe('formatRetailPrice', () => {
  it('formats USD with en-US currency minor units', () => {
    expect(formatRetailPrice('117.65')).toBe('$117.65');
    expect(formatRetailPrice('0')).toBe('$0.00');
  });

  it('falls back to $0.00 for a non-numeric value', () => {
    expect(formatRetailPrice('not-a-price')).toBe('$0.00');
  });
});

describe('deriveNickelPrice (repack suggested selling price)', () => {
  it('applies the margin, then ceils up to the next nickel (spec AC-3)', () => {
    // 0.21 / 0.85 = 0.24705... -> 0.25
    expect(deriveNickelPrice('0.21', '15')).toBe('0.25');
    // 3.08 / 0.9 = 3.4222... -> 3.45
    expect(deriveNickelPrice('3.08', '10')).toBe('3.45');
    // 1.00 / 0.85 = 1.1764... -> 1.20
    expect(deriveNickelPrice('1.00', '15')).toBe('1.20');
  });

  it('leaves an exact nickel alone and ceils anything above it', () => {
    expect(deriveNickelPrice('0.25', '0')).toBe('0.25');
    expect(deriveNickelPrice('0.20', '0')).toBe('0.20');
    // A single cent above a nickel must reach the next one, not round down.
    expect(deriveNickelPrice('0.21', '0')).toBe('0.25');
    expect(deriveNickelPrice('0.01', '0')).toBe('0.05');
  });

  it('ceils the unrounded price in one step (no half-up-then-ceil double rounding)', () => {
    // raw = 0.25 / 0.99 = 0.252525..., i.e. above the nickel 0.25 but below
    // 0.255: rounding to cents first would stop at 0.25.
    expect(deriveNickelPrice('0.25', '1')).toBe('0.30');
  });

  it('prices at cost when the margin is outside 0 <= m < 100, then ceils', () => {
    expect(deriveNickelPrice('1.23', '100')).toBe('1.25');
    expect(deriveNickelPrice('1.20', '-5')).toBe('1.20');
    expect(deriveNickelPrice('12.34', '150')).toBe('12.35');
  });

  it('returns 0.00 for a zero or unusable cost instead of NaN', () => {
    expect(deriveNickelPrice('0', '20')).toBe('0.00');
    expect(deriveNickelPrice('', '15')).toBe('0.00');
    expect(deriveNickelPrice('abc', '15')).toBe('0.00');
  });
});

describe('parseOptionalMoney', () => {
  it('treats a blank field as "let the server derive it" (null)', () => {
    expect(parseOptionalMoney('', 'child unit cost')).toEqual({ ok: true, value: null });
    expect(parseOptionalMoney('   ', 'child selling price')).toEqual({ ok: true, value: null });
  });

  it('accepts a plain 2dp decimal and returns the typed text unchanged', () => {
    expect(parseOptionalMoney('0', 'child unit cost')).toEqual({ ok: true, value: '0' });
    expect(parseOptionalMoney(' 1.20 ', 'child unit cost')).toEqual({
      ok: true,
      value: '1.20',
    });
    expect(parseOptionalMoney('9999999999.99', 'child selling price')).toEqual({
      ok: true,
      value: '9999999999.99',
    });
  });

  it('names the field in each error and rejects negatives, junk and 3dp values', () => {
    const label = 'child unit cost';
    expect(parseOptionalMoney('-1', label)).toEqual({
      ok: false,
      error: 'Enter a child unit cost (0 or greater), or leave it blank.',
    });
    for (const raw of ['1e3', '0x10', '15%', 'abc', '1,50', '-0.01']) {
      expect(parseOptionalMoney(raw, label)).toEqual({
        ok: false,
        error: 'Enter a child unit cost (0 or greater), or leave it blank.',
      });
    }
    for (const raw of ['1.005', '1.230']) {
      expect(parseOptionalMoney(raw, label)).toEqual({
        ok: false,
        error: 'Enter a child unit cost with at most 2 decimal places, or leave it blank.',
      });
    }
    expect(parseOptionalMoney('10000000000', label)).toEqual({
      ok: false,
      error: 'Enter a child unit cost of 9,999,999,999.99 or less.',
    });
  });
});
