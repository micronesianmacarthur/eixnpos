/**
 * Money on screen, from the shop's own currency (frontend.md §5).
 *
 * Two ways in, both backed by the one helper in `money.ts`: `<Money amount="1234.50" />` for a cell
 * in a table or a total, and `useMoney()` for text a screen assembles itself (`Total: ${format(…)}`).
 * Neither takes a currency from the caller: the code comes from App Settings, once.
 */

import type { ReactNode } from "react";

import { useShopCurrency } from "../settings/shopSettings";
import { formatMoney } from "./money";

/** Shown for the instant between the screen painting and its settings arriving. */
const PENDING: ReactNode = "…";

export function Money({ amount }: { amount: string }): ReactNode {
  const currency = useShopCurrency();
  if (currency === null) {
    return (
      <span aria-busy="true" title="Waiting for the shop's currency">
        {PENDING}
      </span>
    );
  }
  return <>{formatMoney(amount, currency)}</>;
}

/**
 * The formatter, bound to the shop's currency. `format` is `null` until the settings arrive, so a
 * caller cannot accidentally render an amount with no currency at all.
 */
export function useMoney(): { format: ((amount: string) => string) | null; currency: string | null } {
  const currency = useShopCurrency();
  return {
    currency,
    format: currency === null ? null : (amount: string) => formatMoney(amount, currency),
  };
}
