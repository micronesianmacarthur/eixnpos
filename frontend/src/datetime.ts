/**
 * Shared timestamp formatting for the business/store timezone.
 *
 * Every instant in the API is UTC (Django `USE_TZ=True`). Displays must show
 * the store's configured IANA zone (`BusinessInfo.timezone`, echoed as
 * `business_timezone` by `/api/auth/me/`) rather than the viewer's browser
 * zone, so a receipt printed in `Pacific/Pohnpei` reads the same on any
 * machine.
 *
 * Fallback rules mirror the backend `business_tzinfo()` helper: an empty,
 * missing, or invalid zone means UTC. A bad zone must never make a timestamp
 * disappear or throw — it degrades to UTC.
 */

/** Zone used when the business has not configured one (backend invariant). */
export const DEFAULT_TIME_ZONE = 'UTC';

/** Zones already proven valid by `Intl`, so repeat calls skip the try/catch. */
const knownZones = new Set<string>([DEFAULT_TIME_ZONE]);

const dateTimeFormatters = new Map<string, Intl.DateTimeFormat>();
const dateFormatters = new Map<string, Intl.DateTimeFormat>();

/**
 * Canonical zone for display: the trimmed input when `Intl` accepts it as an
 * IANA identifier, otherwise UTC. Never throws.
 */
export function resolveTimeZone(value?: string | null): string {
  const candidate = typeof value === 'string' ? value.trim() : '';
  if (!candidate) return DEFAULT_TIME_ZONE;
  if (knownZones.has(candidate)) return candidate;
  try {
    // Constructing the formatter is what validates the identifier; `format`
    // forces the engine to resolve the zone (jsdom is lazy about this).
    new Intl.DateTimeFormat('en-US', { timeZone: candidate }).format(0);
    knownZones.add(candidate);
    return candidate;
  } catch {
    return DEFAULT_TIME_ZONE;
  }
}

function dateTimeFormatter(timeZone: string): Intl.DateTimeFormat {
  let formatter = dateTimeFormatters.get(timeZone);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat('en-US', {
      dateStyle: 'medium',
      timeStyle: 'short',
      timeZone,
    });
    dateTimeFormatters.set(timeZone, formatter);
  }
  return formatter;
}

function dateFormatter(timeZone: string): Intl.DateTimeFormat {
  let formatter = dateFormatters.get(timeZone);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat('en-US', {
      dateStyle: 'medium',
      timeZone,
    });
    dateFormatters.set(timeZone, formatter);
  }
  return formatter;
}

function toDate(value: string | Date): Date | null {
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

/**
 * Format an instant as a readable date + time in `timeZone`
 * (e.g. `Nov 30, 2026, 7:00 AM`).
 *
 * - Missing/empty value → `''`.
 * - Unparseable text → returned verbatim (it is probably already a label).
 * - Missing/invalid zone → UTC.
 */
export function formatDateTime(
  value: string | Date | null | undefined,
  timeZone?: string | null,
): string {
  if (value == null || value === '') return '';
  const date = toDate(value);
  if (!date) return typeof value === 'string' ? value : '';
  return dateTimeFormatter(resolveTimeZone(timeZone)).format(date);
}

/**
 * Format an instant as a calendar date in `timeZone`
 * (e.g. `Nov 30, 2026`), for columns where the time of day is noise.
 * Same fallback rules as `formatDateTime`.
 */
export function formatDate(
  value: string | Date | null | undefined,
  timeZone?: string | null,
): string {
  if (value == null || value === '') return '';
  const date = toDate(value);
  if (!date) return typeof value === 'string' ? value : '';
  return dateFormatter(resolveTimeZone(timeZone)).format(date);
}
