/**
 * Quantities (frontend.md §5, spec/README §3): `DECIMAL(10,3)` — three decimal places.
 *
 * The display rule and the submission rule are deliberately different functions. Trailing zeros
 * are trimmed for the operator's eye (`2.100` reads as `2.1`); they are never trimmed on the way
 * to the server, which is told the quantity at the precision its column holds (`2.100`).
 */

import Big from "big.js";

/** DECIMAL(10,3): at most 7 integer digits and 3 decimals. */
const QUANTITY_PATTERN = /^-?\d{1,7}(?:\.\d{1,3})?$/;

export class InvalidQuantityError extends Error {
  constructor(readonly value: string) {
    super(`Not a quantity: ${JSON.stringify(value)}`);
    this.name = "InvalidQuantityError";
  }
}

/** Three decimal places, never more, never fewer. */
export const QUANTITY_SCALE = 3;

export function isQuantityString(value: string): boolean {
  return QUANTITY_PATTERN.test(value.trim());
}

/** The exact decimal value of a quantity string. Throws rather than guessing at junk. */
export function parseQuantity(value: string): Big {
  const trimmed = value.trim();
  if (!QUANTITY_PATTERN.test(trimmed)) {
    throw new InvalidQuantityError(value);
  }
  return new Big(trimmed);
}

/** What goes to the API: the quantity at 3dp, `"2.1"` → `"2.100"`. */
export function toQuantitySubmission(value: string): string {
  return parseQuantity(value).toFixed(QUANTITY_SCALE);
}

/**
 * What the operator reads: the same quantity with trailing zeros trimmed, `"2.100"` → `"2.1"`,
 * `"3.000"` → `"3"`. Display only — never send this string.
 */
export function formatQuantity(value: string): string {
  const fixed = parseQuantity(value).toFixed(QUANTITY_SCALE);
  return fixed.includes(".") ? fixed.replace(/\.?0+$/, "") : fixed;
}
