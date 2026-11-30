/**
 * Unit tests for the IANA timezone helpers shared by the onboarding form and
 * Settings > Store (task t_dfa2cde4).
 *
 * The contract invariants pinned here:
 *  - the select always offers `UTC` first and a populated IANA list;
 *  - a stored `''` displays as `UTC` and is saved back as `''`;
 *  - a stored alias the engine's list omits stays selectable;
 *  - invalid zones are rejected by the client-side check.
 */
import { afterEach, describe, expect, it } from 'vitest';

import {
  FALLBACK_TIMEZONES,
  UTC_TIMEZONE,
  canFormatInTimeZone,
  getTimeZoneOptions,
  normalizeTimeZone,
  timeZoneForApi,
  timeZoneFromBusinessInfo,
} from '../../src/timezones';

type MutableIntl = { supportedValuesOf?: (key: 'timeZone') => string[] };

const intl = Intl as MutableIntl;
const originalSupportedValuesOf = intl.supportedValuesOf;

function withoutSupportedValuesOf() {
  intl.supportedValuesOf = undefined;
}

afterEach(() => {
  intl.supportedValuesOf = originalSupportedValuesOf;
});

describe('getTimeZoneOptions', () => {
  it('offers a populated IANA list with UTC first and no duplicates', () => {
    const options = getTimeZoneOptions();

    expect(options.length).toBeGreaterThan(100);
    expect(options[0]).toBe(UTC_TIMEZONE);
    expect(new Set(options).size).toBe(options.length);
    expect(options).toContain('America/Los_Angeles');
    expect(options).toContain('Australia/Sydney');
    expect(options).not.toContain('');
  });

  it('sorts every zone after UTC alphabetically', () => {
    const rest = getTimeZoneOptions().slice(1);
    expect(rest).toEqual([...rest].sort((a, b) => a.localeCompare(b, 'en')));
  });

  it('falls back to the static list when Intl.supportedValuesOf is unavailable', () => {
    withoutSupportedValuesOf();

    const options = getTimeZoneOptions();

    expect(options[0]).toBe(UTC_TIMEZONE);
    expect(options).toContain('Pacific/Pohnpei');
    for (const zone of FALLBACK_TIMEZONES) {
      expect(options).toContain(zone);
    }
  });

  it('keeps a saved zone selectable when the engine list omits it', () => {
    withoutSupportedValuesOf();

    const options = getTimeZoneOptions('Asia/Calcutta');

    expect(options).toContain('Asia/Calcutta');
    expect(options[0]).toBe(UTC_TIMEZONE);
  });

  it('ignores blank or non-string extra values', () => {
    const plain = getTimeZoneOptions();
    expect(getTimeZoneOptions('')).toEqual(plain);
    expect(getTimeZoneOptions('   ')).toEqual(plain);
  });
});

describe('normalizeTimeZone / timeZoneForApi', () => {
  it('displays blank and missing values as UTC', () => {
    expect(normalizeTimeZone('')).toBe(UTC_TIMEZONE);
    expect(normalizeTimeZone('   ')).toBe(UTC_TIMEZONE);
    expect(normalizeTimeZone(null)).toBe(UTC_TIMEZONE);
    expect(normalizeTimeZone(undefined)).toBe(UTC_TIMEZONE);
    expect(normalizeTimeZone(42)).toBe(UTC_TIMEZONE);
  });

  it('trims a real zone without changing its case', () => {
    expect(normalizeTimeZone('  America/Los_Angeles  ')).toBe('America/Los_Angeles');
  });

  it('saves the UTC display label back as the empty-string invariant', () => {
    expect(timeZoneForApi(UTC_TIMEZONE)).toBe('');
    expect(timeZoneForApi('')).toBe('');
    expect(timeZoneForApi(null)).toBe('');
    expect(timeZoneForApi('Asia/Tokyo')).toBe('Asia/Tokyo');
  });
});

describe('canFormatInTimeZone', () => {
  it('accepts canonical IANA zones', () => {
    expect(canFormatInTimeZone('UTC')).toBe(true);
    expect(canFormatInTimeZone('America/New_York')).toBe(true);
    expect(canFormatInTimeZone('Pacific/Pohnpei')).toBe(true);
  });

  it('rejects typos, blanks, and non-strings', () => {
    expect(canFormatInTimeZone('Sydney')).toBe(false);
    expect(canFormatInTimeZone('America/Chikago')).toBe(false);
    expect(canFormatInTimeZone('GMT+2')).toBe(false);
    expect(canFormatInTimeZone('')).toBe(false);
    expect(canFormatInTimeZone(null)).toBe(false);
    expect(canFormatInTimeZone(7)).toBe(false);
  });
});

describe('timeZoneFromBusinessInfo', () => {
  it('reads the timezone from a business payload', () => {
    expect(timeZoneFromBusinessInfo({ timezone: 'Asia/Tokyo' })).toBe('Asia/Tokyo');
  });

  it('treats a missing, blank, or malformed field as UTC', () => {
    expect(timeZoneFromBusinessInfo({ company_name: 'Shop' })).toBe(UTC_TIMEZONE);
    expect(timeZoneFromBusinessInfo({ timezone: '' })).toBe(UTC_TIMEZONE);
    expect(timeZoneFromBusinessInfo({ timezone: 7 })).toBe(UTC_TIMEZONE);
    expect(timeZoneFromBusinessInfo(null)).toBe(UTC_TIMEZONE);
    expect(timeZoneFromBusinessInfo('Asia/Tokyo')).toBe(UTC_TIMEZONE);
  });
});
