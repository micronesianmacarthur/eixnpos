/**
 * Customer settings shared with the Settings > Customers tab.
 *
 * The backend stores a single global "On Account Limit" that pre-fills the
 * per-customer On Account Limit on the New Customer form. It is exposed at
 * GET/PATCH /api/settings/customers/ as
 * `{"default_on_account_limit": <number>}` (see `backend/business/services.py`).
 * This module owns the client-side parsing/formatting so the page and its tests
 * agree on the rules: a money amount between 0 and 9,999,999,999.99 inclusive,
 * with at most two fraction digits — the same bounds as the customer's own limit
 * field (`DecimalField(max_digits=12, decimal_places=2)`, `credit_limit` on this
 * branch, renamed to `on_account_limit` by T19's change set).
 * The backend enforces the same rules; the client check exists to block an
 * invalid value before it is sent, and to keep the stored default from ever
 * overflowing a customer row.
 */

/** Limit used by a fresh install and whenever no valid value is available. */
export const DEFAULT_ON_ACCOUNT_LIMIT = 0;

export const MIN_ON_ACCOUNT_LIMIT = 0;
/** 12 total digits with 2 decimals leaves 10 integer digits. */
export const MAX_ON_ACCOUNT_LIMIT = 9999999999.99;
export const ON_ACCOUNT_LIMIT_DECIMAL_PLACES = 2;

export const ON_ACCOUNT_LIMIT_RANGE_ERROR = `Enter an amount between ${MIN_ON_ACCOUNT_LIMIT} and ${MAX_ON_ACCOUNT_LIMIT}.`;
export const ON_ACCOUNT_LIMIT_DECIMALS_ERROR = `Enter an amount with at most ${ON_ACCOUNT_LIMIT_DECIMAL_PLACES} decimal places.`;

/** Shape returned by GET/PATCH /api/settings/customers/. */
export interface CustomerSettings {
  default_on_account_limit: number;
}

export type OnAccountLimitParseResult =
  | { ok: true; value: number }
  | { ok: false; error: string };

/** Plain decimal literal — no exponents, no hex, no underscores. */
const DECIMAL_LITERAL = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/;

function fractionDigits(text: string): number {
  const dot = text.indexOf('.');
  if (dot === -1) return 0;
  // Trailing zeros do not add precision: 500.500 is the same as 500.5.
  return text.slice(dot + 1).replace(/0+$/, '').length;
}

/** Validate a raw input value, returning the number to send or a user message. */
export function parseOnAccountLimit(raw: string): OnAccountLimitParseResult {
  const text = raw.trim();
  if (!text || !DECIMAL_LITERAL.test(text)) {
    return { ok: false, error: ON_ACCOUNT_LIMIT_RANGE_ERROR };
  }
  const value = Number(text);
  if (!Number.isFinite(value) || value < MIN_ON_ACCOUNT_LIMIT || value > MAX_ON_ACCOUNT_LIMIT) {
    return { ok: false, error: ON_ACCOUNT_LIMIT_RANGE_ERROR };
  }
  if (fractionDigits(text) > ON_ACCOUNT_LIMIT_DECIMAL_PLACES) {
    return { ok: false, error: ON_ACCOUNT_LIMIT_DECIMALS_ERROR };
  }
  return { ok: true, value };
}

/** Render a limit for the input, without trailing zeros. */
export function formatOnAccountLimit(value: number): string {
  return String(value);
}

/**
 * Read the limit out of an API payload, falling back to the default whenever
 * the payload is missing the field or carries an unusable value.
 */
export function onAccountLimitFromSettings(data: unknown): number {
  if (data && typeof data === 'object') {
    const raw = (data as Record<string, unknown>).default_on_account_limit;
    if (typeof raw === 'number' && Number.isFinite(raw)) {
      const parsed = parseOnAccountLimit(String(raw));
      if (parsed.ok) return parsed.value;
    }
    if (typeof raw === 'string') {
      const parsed = parseOnAccountLimit(raw);
      if (parsed.ok) return parsed.value;
    }
  }
  return DEFAULT_ON_ACCOUNT_LIMIT;
}
