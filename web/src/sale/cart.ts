/**
 * The cart, as the till holds it (PRD §4; frontend.md §6: "the cart is the Sale screen's context").
 *
 * Three rules shape this module:
 *
 * 1. **Everything decimal is a string.** A quantity is a 3dp string and a price, a discount and a
 *    total are 2dp strings; arithmetic goes through big.js and returns text, so no amount ever
 *    becomes a JS `number` (frontend.md §5, ADR 0013).
 * 2. **The totals here are display hints.** The footer shows what the operator is about to ring,
 *    but the authoritative figures are the ones completion returns and the receipt renders
 *    (frontend.md §5: "the client never computes a total that matters"). They happen to agree
 *    with the server's because a tax-inclusive line total is `qty × unit_price − discount`; the
 *    tax is extracted from that figure server-side and is not reproducible from a search hit.
 * 3. **A line is one product.** Adding a product already in the cart increases its quantity rather
 *    than growing a second row for the same item — the receipt would otherwise print the same
 *    product twice and the operator would see two prices to check.
 */

import Big from "big.js";

import { parseQuantity, QUANTITY_SCALE, toQuantitySubmission } from "../quantity/quantity";
import type { CustomerHit, SearchHit } from "./api";

/** A discount is one of the two shapes the server accepts, never both (validation.py). */
export type DiscountKind = "pct" | "amount";

export type Discount = { kind: DiscountKind; value: string } | null;

export type CartLine = {
  /** The product id as text: one line per product, so it is also the row's key. */
  key: string;
  productId: number;
  sku: string;
  name: string;
  kind: string;
  /** 3dp, as it will be submitted. */
  qty: string;
  /** 2dp catalogue price the line was added at. */
  unitPrice: string;
  discount: Discount;
};

export type CartState = {
  lines: CartLine[];
  /** `null` is the implicit Walk-in customer (PRD §5). */
  customer: CustomerHit | null;
};

export const EMPTY_CART: CartState = { lines: [], customer: null };

export type CartAction =
  | { type: "add"; product: SearchHit; qty: string }
  | { type: "setQty"; key: string; qty: string }
  | { type: "remove"; key: string }
  | { type: "setDiscount"; key: string; discount: Discount }
  | { type: "attachCustomer"; customer: CustomerHit | null }
  | { type: "clear" };

const ROUND_HALF_UP = Big.roundHalfUp;

function addQuantities(left: string, right: string): string {
  return parseQuantity(left)
    .plus(parseQuantity(right))
    .toFixed(QUANTITY_SCALE);
}

export function cartReducer(state: CartState, action: CartAction): CartState {
  switch (action.type) {
    case "add": {
      const qty = toQuantitySubmission(action.qty);
      const key = String(action.product.id);
      const existing = state.lines.find((line) => line.key === key);
      if (existing) {
        return {
          ...state,
          lines: state.lines.map((line) =>
            line.key === key ? { ...line, qty: addQuantities(line.qty, qty) } : line,
          ),
        };
      }
      const line: CartLine = {
        key,
        productId: action.product.id,
        sku: action.product.sku,
        name: action.product.name,
        kind: action.product.kind,
        qty,
        // `retail_price` is non-null whenever the screen lets the line be added at all.
        unitPrice: action.product.retail_price ?? "0.00",
        discount: null,
      };
      return { ...state, lines: [...state.lines, line] };
    }
    case "setQty": {
      return {
        ...state,
        lines: state.lines.map((line) =>
          line.key === action.key ? { ...line, qty: toQuantitySubmission(action.qty) } : line,
        ),
      };
    }
    case "remove":
      return { ...state, lines: state.lines.filter((line) => line.key !== action.key) };
    case "setDiscount":
      return {
        ...state,
        lines: state.lines.map((line) =>
          line.key === action.key ? { ...line, discount: action.discount } : line,
        ),
      };
    case "attachCustomer":
      return { ...state, customer: action.customer };
    case "clear":
      return EMPTY_CART;
  }
}

/** What one line comes to, before any tax is extracted: the figures the footer shows. */
export type LineTotals = { gross: string; discount: string; lineTotal: string };

function discountMoney(discount: Discount, gross: Big): Big {
  if (discount === null) {
    return new Big(0);
  }
  if (discount.kind === "pct") {
    // The server's own order: a percentage of the gross, rounded half-up to the cent.
    return gross.times(discount.value).div(100).round(2, ROUND_HALF_UP);
  }
  return new Big(discount.value);
}

export function lineTotals(line: CartLine): LineTotals {
  const gross = parseQuantity(line.qty).times(line.unitPrice).round(2, ROUND_HALF_UP);
  const discount = discountMoney(line.discount, gross);
  const lineTotal = gross.minus(discount).round(2, ROUND_HALF_UP);
  return {
    gross: gross.toFixed(2),
    discount: discount.toFixed(2),
    lineTotal: lineTotal.toFixed(2),
  };
}

export type CartTotals = {
  /** The sum of the lines' gross figures — a hint, not the receipt's net subtotal. */
  subtotal: string;
  discounts: string;
  total: string;
};

export function cartTotals(lines: readonly CartLine[]): CartTotals {
  let subtotal = new Big(0);
  let discounts = new Big(0);
  let total = new Big(0);
  for (const line of lines) {
    const lineTotal = lineTotals(line);
    subtotal = subtotal.plus(lineTotal.gross);
    discounts = discounts.plus(lineTotal.discount);
    total = total.plus(lineTotal.lineTotal);
  }
  return {
    subtotal: subtotal.round(2, ROUND_HALF_UP).toFixed(2),
    discounts: discounts.round(2, ROUND_HALF_UP).toFixed(2),
    total: total.round(2, ROUND_HALF_UP).toFixed(2),
  };
}

/**
 * How one cash payment settles the hinted total: what the operator took, and the change that
 * makes the arithmetic balance. Both are exact 2dp strings; `change_due` is only sent when it is
 * above zero, because a card or exact-cash line carries no change at all (PRD §6.1).
 */
export function cashSettlement(
  total: string,
  received: string,
): { amount: string; changeDue: string | null } {
  const tendered = new Big(received).round(2, ROUND_HALF_UP);
  const change = tendered.minus(new Big(total)).round(2, ROUND_HALF_UP);
  return {
    amount: tendered.toFixed(2),
    changeDue: change.gt(0) ? change.toFixed(2) : null,
  };
}

/** What a part-payment still owes: `total − received`, floored at zero. A display hint only. */
export function amountRemaining(total: string, received: string): string {
  const remaining = new Big(total).minus(new Big(received)).round(2, ROUND_HALF_UP);
  return remaining.gt(0) ? remaining.toFixed(2) : "0.00";
}
