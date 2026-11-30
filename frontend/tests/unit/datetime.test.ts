import { describe, expect, it } from 'vitest'

import {
  DEFAULT_TIME_ZONE,
  formatDate,
  formatDateTime,
  resolveTimeZone,
} from '../../src/datetime'

// Same instant, different business zones: 2026-11-30T02:00Z is Nov 29 18:00 in
// Los Angeles (PST), Nov 30 07:30 in Kolkata, Nov 30 16:00 in Kiritimati.
const INSTANT = '2026-11-30T02:00:00Z'

describe('resolveTimeZone', () => {
  it('treats missing, empty, and whitespace-only values as UTC', () => {
    expect(DEFAULT_TIME_ZONE).toBe('UTC')
    expect(resolveTimeZone()).toBe('UTC')
    expect(resolveTimeZone(null)).toBe('UTC')
    expect(resolveTimeZone('')).toBe('UTC')
    expect(resolveTimeZone('   ')).toBe('UTC')
  })

  it('keeps a valid IANA name and trims surrounding whitespace', () => {
    expect(resolveTimeZone('America/Los_Angeles')).toBe('America/Los_Angeles')
    expect(resolveTimeZone('  America/New_York  ')).toBe('America/New_York')
  })

  it('falls back to UTC for unknown or non-IANA values', () => {
    expect(resolveTimeZone('Mars/Olympus_Mons')).toBe('UTC')
    expect(resolveTimeZone('America/Chikago')).toBe('UTC')
    expect(resolveTimeZone('Not a timezone')).toBe('UTC')
  })
})

describe('formatDateTime', () => {
  it('renders the same instant in each configured zone', () => {
    expect(formatDateTime(INSTANT, 'UTC')).toBe('Nov 30, 2026, 2:00 AM')
    expect(formatDateTime(INSTANT, 'America/Los_Angeles')).toBe('Nov 29, 2026, 6:00 PM')
    expect(formatDateTime(INSTANT, 'Asia/Kolkata')).toBe('Nov 30, 2026, 7:30 AM')
    expect(formatDateTime(INSTANT, 'Pacific/Kiritimati')).toBe('Nov 30, 2026, 4:00 PM')
  })

  it('falls back to UTC when the zone is missing or invalid', () => {
    expect(formatDateTime(INSTANT)).toBe('Nov 30, 2026, 2:00 AM')
    expect(formatDateTime(INSTANT, '')).toBe('Nov 30, 2026, 2:00 AM')
    expect(formatDateTime(INSTANT, null)).toBe('Nov 30, 2026, 2:00 AM')
    expect(formatDateTime(INSTANT, 'Not/AZone')).toBe('Nov 30, 2026, 2:00 AM')
  })

  it('honours the DST offset of the instant, not a fixed offset', () => {
    // Los Angeles is PST (-8) in January and PDT (-7) in July.
    expect(formatDateTime('2026-01-15T09:30:00Z', 'America/Los_Angeles')).toBe(
      'Jan 15, 2026, 1:30 AM',
    )
    expect(formatDateTime('2026-07-01T09:30:00Z', 'America/Los_Angeles')).toBe(
      'Jul 1, 2026, 2:30 AM',
    )
  })

  it('returns empty output for missing values', () => {
    expect(formatDateTime(undefined)).toBe('')
    expect(formatDateTime(null)).toBe('')
    expect(formatDateTime('')).toBe('')
  })

  it('passes unparseable text through unchanged', () => {
    expect(formatDateTime('not-a-date', 'UTC')).toBe('not-a-date')
  })

  it('accepts Date objects', () => {
    expect(formatDateTime(new Date(INSTANT), 'America/Los_Angeles')).toBe(
      'Nov 29, 2026, 6:00 PM',
    )
  })
})

describe('formatDate', () => {
  it('renders the calendar date in the configured zone', () => {
    expect(formatDate(INSTANT, 'UTC')).toBe('Nov 30, 2026')
    expect(formatDate(INSTANT, 'America/Los_Angeles')).toBe('Nov 29, 2026')
    expect(formatDate(INSTANT, 'Pacific/Kiritimati')).toBe('Nov 30, 2026')
  })

  it('uses the same missing/invalid fallbacks as formatDateTime', () => {
    expect(formatDate(undefined, 'America/Los_Angeles')).toBe('')
    expect(formatDate('not-a-date', 'America/Los_Angeles')).toBe('not-a-date')
    expect(formatDate(INSTANT, 'Not/AZone')).toBe('Nov 30, 2026')
  })
})
