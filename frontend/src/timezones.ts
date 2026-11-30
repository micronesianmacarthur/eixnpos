/**
 * IANA timezone options shared by the first-run Business Information form and
 * the Settings > Store tab.
 *
 * The API stores the canonical IANA name and treats an empty string as UTC (see
 * `research/timezone-data-model-api-ux-contract.md`). The select therefore
 * always displays `UTC` — also for a stored `''` — and saves `UTC` back as `''`
 * so the blank-means-UTC invariant is preserved on the server.
 */

export const UTC_TIMEZONE = 'UTC';

/**
 * Small, real-IANA subset used when `Intl.supportedValuesOf` is unavailable
 * (older engines). Every entry is a canonical `zoneinfo` name, so the backend
 * accepts it as-is.
 */
export const FALLBACK_TIMEZONES: readonly string[] = [
  'UTC',
  'Africa/Johannesburg',
  'Africa/Lagos',
  'America/Anchorage',
  'America/Chicago',
  'America/Denver',
  'America/Los_Angeles',
  'America/Mexico_City',
  'America/New_York',
  'America/Phoenix',
  'America/Sao_Paulo',
  'America/Toronto',
  'Asia/Dubai',
  'Asia/Hong_Kong',
  'Asia/Jakarta',
  'Asia/Kolkata',
  'Asia/Manila',
  'Asia/Seoul',
  'Asia/Shanghai',
  'Asia/Singapore',
  'Asia/Tokyo',
  'Australia/Adelaide',
  'Australia/Brisbane',
  'Australia/Melbourne',
  'Australia/Perth',
  'Australia/Sydney',
  'Europe/Amsterdam',
  'Europe/Berlin',
  'Europe/Lisbon',
  'Europe/London',
  'Europe/Madrid',
  'Europe/Paris',
  'Europe/Rome',
  'Europe/Warsaw',
  'Pacific/Auckland',
  'Pacific/Fiji',
  'Pacific/Honolulu',
  'Pacific/Pohnpei',
];

/**
 * Enumerate the engine's IANA zones. Returns null when the platform does not
 * implement `Intl.supportedValuesOf` or throws for the 'timeZone' key.
 */
function supportedTimeZones(): string[] | null {
  const intl = Intl as typeof Intl & {
    supportedValuesOf?: (key: 'timeZone') => string[];
  };
  if (typeof intl.supportedValuesOf !== 'function') return null;
  try {
    const zones = intl.supportedValuesOf('timeZone');
    return Array.isArray(zones) && zones.length > 0 ? zones : null;
  } catch {
    return null;
  }
}

/**
 * Every selectable IANA zone, alphabetically, with `UTC` pinned first.
 *
 * `extra` keeps a stored value selectable even when this engine's list omits
 * it (for example an older alias such as `Asia/Calcutta`), so the control never
 * renders blank for a zone the API accepted.
 */
export function getTimeZoneOptions(extra?: string): string[] {
  const source = supportedTimeZones() ?? FALLBACK_TIMEZONES;
  const zones = new Set<string>();
  for (const zone of source) {
    if (typeof zone === 'string' && zone.trim()) zones.add(zone.trim());
  }
  if (typeof extra === 'string' && extra.trim()) zones.add(extra.trim());
  zones.add(UTC_TIMEZONE);

  const rest = [...zones]
    .filter((zone) => zone !== UTC_TIMEZONE)
    .sort((a, b) => a.localeCompare(b, 'en'));
  return [UTC_TIMEZONE, ...rest];
}

/**
 * Display label for a stored value. A missing, non-string, or blank timezone
 * means UTC, matching `business_tzinfo()` on the backend.
 */
export function normalizeTimeZone(value: unknown): string {
  if (typeof value !== 'string') return UTC_TIMEZONE;
  const trimmed = value.trim();
  return trimmed === '' ? UTC_TIMEZONE : trimmed;
}

/**
 * Value to send to the API. The displayed UTC option maps back to the stored
 * `''` (the blank-means-UTC invariant); every other zone is sent unchanged.
 */
export function timeZoneForApi(value: unknown): string {
  const display = normalizeTimeZone(value);
  return display === UTC_TIMEZONE ? '' : display;
}

/** True when the browser can format a date with this zone. */
export function canFormatInTimeZone(value: unknown): boolean {
  if (typeof value !== 'string') return false;
  const zone = value.trim();
  if (!zone) return false;
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: zone });
    return true;
  } catch {
    return false;
  }
}

/** Read the timezone out of a `/api/business/` payload, defaulting to UTC. */
export function timeZoneFromBusinessInfo(data: unknown): string {
  if (data && typeof data === 'object') {
    const raw = (data as Record<string, unknown>).timezone;
    if (typeof raw === 'string') return normalizeTimeZone(raw);
  }
  return UTC_TIMEZONE;
}
