/**
 * Client-side mirror of `backend/products/pricing.py` plus the input rules for
 * the unit-cost field on the receive dialog.
 *
 * The receive dialog never submits a retail price: the backend derives
 * `Product.price` from the received unit cost and the product's markup margin
 * when a receipt is saved. This module exists so the dialog can *preview* the
 * same value read-only and so the unit-cost text can be validated before it is
 * sent. All arithmetic is done on scaled integers so the preview rounds
 * half-up exactly like the server's Decimal quantize.
 */

export const UNIT_COST_MAX = 9_999_999_999.99;
export const UNIT_COST_DECIMAL_PLACES = 2;

export const UNIT_COST_REQUIRED_ERROR = 'Enter the unit cost of the received stock.';
export const UNIT_COST_FORMAT_ERROR = 'Enter a unit cost (0 or greater).';
export const UNIT_COST_DECIMALS_ERROR = `Enter a unit cost with at most ${UNIT_COST_DECIMAL_PLACES} decimal places.`;
export const UNIT_COST_MAX_ERROR = 'Enter a unit cost of 9,999,999,999.99 or less.';

const CURRENCY_FORMATTER = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
});

/** Plain decimal literal — no exponents, sign, hex, percent or underscores. */
const DECIMAL_LITERAL = /^(?:\d+(?:\.\d*)?|\.\d+)$/;

export type UnitCostParseResult =
  | { ok: true; value: number }
  | { ok: false; error: string };

interface DecimalParts {
  whole: string;
  fraction: string;
}

function splitDecimal(text: string): DecimalParts | null {
  if (!DECIMAL_LITERAL.test(text)) return null;
  const [whole, fraction = ''] = text.split('.');
  return { whole: whole === '' ? '0' : whole, fraction };
}

/** Scale a decimal literal to an integer, or null when it is unusable. */
function toScaledInteger(value: string, decimalPlaces: number): bigint | null {
  const parts = splitDecimal(value.trim());
  if (!parts) return null;

  let fraction = parts.fraction;
  if (fraction.length > decimalPlaces) {
    // Trailing zeros do not add precision: 1.230 is 1.23.
    if (/[^0]/.test(fraction.slice(decimalPlaces))) return null;
    fraction = fraction.slice(0, decimalPlaces);
  }
  fraction = fraction.padEnd(decimalPlaces, '0');

  return (
    BigInt(parts.whole) * 10n ** BigInt(decimalPlaces) +
    BigInt(fraction === '' ? '0' : fraction)
  );
}

function formatCents(cents: bigint): string {
  const negative = cents < 0n;
  const absolute = negative ? -cents : cents;
  const whole = absolute / 100n;
  const fraction = String(absolute % 100n).padStart(2, '0');
  return `${negative ? '-' : ''}${whole}.${fraction}`;
}

/**
 * Validate a raw unit-cost input. Mirrors `ReceiveSerializer`:
 * required, plain decimal, `0 <= value <= 9_999_999_999.99`, at most 2
 * fraction digits. Exponents (`1e3`), hex (`0x10`), `15%` and negative
 * values are rejected before any request is made.
 */
export function parseUnitCost(raw: string): UnitCostParseResult {
  const text = raw.trim();
  if (!text) return { ok: false, error: UNIT_COST_REQUIRED_ERROR };
  if (!DECIMAL_LITERAL.test(text)) return { ok: false, error: UNIT_COST_FORMAT_ERROR };

  const value = Number(text);
  if (!Number.isFinite(value) || value < 0) {
    return { ok: false, error: UNIT_COST_FORMAT_ERROR };
  }
  if (value > UNIT_COST_MAX) {
    return { ok: false, error: UNIT_COST_MAX_ERROR };
  }

  const parts = splitDecimal(text)!;
  if (parts.fraction.replace(/0+$/, '').length > UNIT_COST_DECIMAL_PLACES) {
    return { ok: false, error: UNIT_COST_DECIMALS_ERROR };
  }
  return { ok: true, value };
}

/**
 * Derive the retail price in dollars as a 2dp decimal string:
 * `unit_cost / (1 - markup_margin / 100)`, rounded half-up to cents.
 * A margin outside `0 <= margin < 100` falls back to `unit_cost` (zero markup),
 * matching `products.pricing.price_from_cost`.
 */
export function deriveRetailPrice(unitCost: string, markupMargin: string): string {
  const costCents = toScaledInteger(unitCost, 2);
  if (costCents === null) return '0.00';

  const marginBasisPoints = toScaledInteger(markupMargin, 2);
  if (
    marginBasisPoints === null ||
    marginBasisPoints < 0n ||
    marginBasisPoints >= 10_000n
  ) {
    return formatCents(costCents);
  }

  const numerator = costCents * 10_000n;
  const denominator = 10_000n - marginBasisPoints;
  // Half-up (away from zero for non-negative values) without floating point.
  const roundedCents = (2n * numerator + denominator) / (2n * denominator);
  return formatCents(roundedCents);
}

/** Format a derived price for display: USD, en-US, 2 decimal places. */
export function formatRetailPrice(price: string | number): string {
  const value = typeof price === 'number' ? price : Number(price);
  return CURRENCY_FORMATTER.format(Number.isFinite(value) ? value : 0);
}
