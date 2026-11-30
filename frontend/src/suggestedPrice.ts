/**
 * Margin-percentage helpers shared by the product form.
 *
 * The configured default target margin (Settings → Pricing, stored by the
 * backend at `GET /api/settings/pricing/`) seeds a new product's markup-margin
 * input. The value is advisory: a missing, malformed, or out-of-range value
 * falls back to {@link DEFAULT_TARGET_MARGIN_PERCENT} rather than blocking the
 * form.
 *
 * Retail price is no longer entered or suggested on the product form: it is a
 * derived value maintained by the receiving flow from the received unit cost
 * and the product's markup margin (see
 * `docs/designs/catalog-receiving-fifo-design.md`).
 */

/** Fallback target margin, in percent, when the configured value is unusable. */
export const DEFAULT_TARGET_MARGIN_PERCENT = 15;

/**
 * Parse a gross-margin percentage, returning `null` when it is unusable.
 *
 * Accepts a JSON number or a numeric string (form inputs and older or proxied
 * settings responses may both hand us strings). Anything else — missing,
 * blank, non-numeric, NaN/Infinity, negative, or 100 and above — is unusable.
 */
export function parseMarginPercent(raw: unknown): number | null {
  let parsed: number;
  if (typeof raw === 'number') {
    parsed = raw;
  } else if (typeof raw === 'string' && raw.trim() !== '') {
    parsed = Number(raw);
  } else {
    return null;
  }

  if (!Number.isFinite(parsed) || parsed < 0 || parsed >= 100) {
    return null;
  }
  return parsed;
}

/**
 * Coerce the `default_target_margin_percent` value returned by the settings
 * API into a usable margin percentage, falling back to
 * {@link DEFAULT_TARGET_MARGIN_PERCENT} when it is unusable.
 */
export function resolveTargetMarginPercent(raw: unknown): number {
  return parseMarginPercent(raw) ?? DEFAULT_TARGET_MARGIN_PERCENT;
}
