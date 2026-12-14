/**
 * Money, in the browser (frontend.md §5, ADR 0013).
 *
 * The API sends and accepts a 2dp **string** (`"1234.50"`). This module parses it with big.js and
 * formats it without ever letting an amount become a JS `number`: no `parseFloat`, no `Number(...)`,
 * no arithmetic. The client never computes a total that matters — sale totals, expected cash,
 * variance and stock value come from the server (§5) — so the only operations here are parse and
 * render.
 */

import Big from "big.js";

/**
 * At most 10 integer digits and 2 decimals, and the integer part may be omitted when a fraction is
 * present: `.10` is the amount `0.10` (base.md "Money conventions", frontend.md §5). Constants and
 * the trailing dot stay invalid — only a leading-dot *fraction* is accepted.
 */
const MONEY_PATTERN = /^-?(?:\d{1,10}(?:\.\d{1,2})?|\.\d{1,2})$/;

export class InvalidMoneyError extends Error {
  constructor(readonly value: string) {
    super(`Not a money string: ${JSON.stringify(value)}`);
    this.name = "InvalidMoneyError";
  }
}

/** An ISO 4217 code as App Settings stores it (`char(3)`). */
const CURRENCY_PATTERN = /^[A-Z]{3}$/;

/**
 * One locale for every amount the app renders. The shop is a single install with a single
 * currency; pinning the locale means the same total never renders with different separators on two
 * staff machines, and it is what makes the formatter's output testable.
 */
export const MONEY_LOCALE = "en";

/** Is `value` a string the API would accept as money? Used to validate inputs as strings (§7). */
export function isMoneyString(value: string): boolean {
  return MONEY_PATTERN.test(value.trim());
}

/** The exact decimal value of a money string. Throws rather than guessing at junk. */
export function parseMoney(amount: string): Big {
  const trimmed = amount.trim();
  if (!MONEY_PATTERN.test(trimmed)) {
    throw new InvalidMoneyError(amount);
  }
  return new Big(trimmed);
}

const symbolFormatters = new Map<string, Intl.NumberFormat>();
const groupingFormatter = new Intl.NumberFormat(MONEY_LOCALE, {
  useGrouping: true,
  maximumFractionDigits: 0,
});

function currencySymbol(currency: string): string {
  if (!CURRENCY_PATTERN.test(currency)) {
    throw new Error(`Not an ISO 4217 currency code: ${currency}`);
  }
  let formatter = symbolFormatters.get(currency);
  if (!formatter) {
    formatter = new Intl.NumberFormat(MONEY_LOCALE, {
      style: "currency",
      currency,
      currencyDisplay: "narrowSymbol",
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    symbolFormatters.set(currency, formatter);
  }
  // Intl supplies the symbol (and, for a code with no symbol, the code) from its own currency data.
  const symbol = formatter.formatToParts(0).find((part) => part.type === "currency");
  return symbol?.value ?? currency;
}

/**
 * `"1234.50"` + `"USD"` → `"$1,234.50"`. `"1234.50"` survives parse and format exactly.
 *
 * Intl does the grouping and names the currency, but it is handed a `BigInt` for the integer digits
 * and the fraction comes from the parsed decimal as text — never `formatter.format(number)`, which
 * would coerce the amount through a double and quietly break ADR 0013's rule.
 */
export function formatMoney(amount: string, currency: string): string {
  const fixed = parseMoney(amount).toFixed(2);
  const negative = fixed.startsWith("-");
  const [whole = "0", fraction = "00"] = (negative ? fixed.slice(1) : fixed).split(".");
  const grouped = groupingFormatter.format(BigInt(whole));
  return `${negative ? "-" : ""}${currencySymbol(currency)}${grouped}.${fraction}`;
}
