/**
 * Fixtures shaped exactly as the server's serializers emit them (frontend.md §9: "MSW fixtures of
 * the real serializers"). Money is a 2dp string, quantities are 3dp strings, and every timestamp
 * carries the shop offset — the client must render these as-is, so a fixture that used a number or
 * a `Date` would hide the bug the tests exist to catch.
 */

import type {
  CustomerHit,
  Handoff,
  Page,
  Productish,
  Receipt,
  Sale,
  TradingSession,
  VoidReversal,
} from "../sale/api";

export const OPEN_SESSION: TradingSession = {
  id: 7,
  number: 12,
  ref: "S-000012",
  state: "OPEN",
  opened_by_id: 2,
  opened_by: "Mary Manager",
  opened_at: "2026-12-11T06:12:00+11:00",
  age_minutes: 312,
  opening_float: "200.00",
};

export function product(overrides: Partial<Productish> = {}): Productish {
  return {
    id: 1,
    sku: "BEV-0001",
    name: "COFFEE",
    retail_price: "5.00",
    on_hand_qty: "12.000",
    kind: "STOCKED",
    ...overrides,
  };
}

export function customer(overrides: Partial<CustomerHit> = {}): CustomerHit {
  return {
    id: 4,
    name: "ANA KEPA",
    contact: "ana@example.test",
    credit_enabled: true,
    credit_balance: "20.00",
    available_credit: "80.00",
    ...overrides,
  };
}

export function page<T>(results: T[], overrides: Partial<Page<T>> = {}): Page<T> {
  return {
    count: results.length,
    page: 1,
    page_size: 25,
    pages: 1,
    results,
    ...overrides,
  };
}

export const RECEIPT: Receipt = {
  number: "000123",
  at: "2026-12-11T09:41:00+11:00",
  session_ref: "S-000012",
  cashier: "Carl Cashier",
  customer: null,
  title: "RECEIPT",
  lines: [
    {
      sku: "BEV-0001",
      name: "COFFEE",
      qty: "2.000",
      unit_price: "5.00",
      discount: "0.00",
      line_total: "10.00",
    },
  ],
  subtotal: "8.93",
  tax_included: "1.07",
  discounts: "0.00",
  total: "10.00",
  tenders: [
    { method: "CASH", label: "Cash", amount: "20.00", change_due: "10.00" },
  ],
  change_due: "10.00",
  documents: [{ title: "RECEIPT", total: "10.00" }],
  voided: null,
};

export const SALE: Sale = {
  id: 1,
  number: 123,
  reference: "000123",
  session_id: 7,
  session_reference: "S-000012",
  customer_id: null,
  cashier_id: 3,
  state: "COMPLETED",
  subtotal: "8.93",
  discount_total: "0.00",
  tax_total: "1.07",
  total: "10.00",
  completed_at: "2026-12-11T09:41:00+11:00",
  lines: [
    {
      id: 1,
      product_id: 1,
      sku: "BEV-0001",
      name: "COFFEE",
      qty: "2.000",
      unit_price: "5.00",
      discount_pct: null,
      discount_amount: "0.00",
      line_total: "10.00",
      tax_category_id: 1,
      tax_rate_applied: "12.00",
      unit_cost: "2.50",
    },
  ],
  tenders: [
    {
      id: 1,
      method: "CASH",
      amount: "20.00",
      change_due: "10.00",
      at: "2026-12-11T09:41:00+11:00",
      cashier_id: 3,
    },
  ],
  approvals: [],
};

/** The receipt payload, with whatever a test needs changed (a mixed sale, a void marker). */
export function receipt(overrides: Partial<Receipt> = {}): Receipt {
  return { ...RECEIPT, ...overrides };
}

/**
 * A sale taken partly on account: the till's void preview has a credit portion to release and two
 * tenders to reverse (sales PRD §9.3).
 */
export const CREDIT_RECEIPT: Receipt = receipt({
  customer: "ANA KEPA",
  title: "INVOICE",
  total: "15.00",
  tenders: [
    { method: "CASH", label: "Cash", amount: "10.00", change_due: null },
    { method: "ON_ACCOUNT", label: "On account", amount: "5.00", change_due: null },
  ],
  change_due: "0.00",
  documents: [
    { title: "RECEIPT", total: "10.00" },
    { title: "INVOICE", total: "5.00" },
  ],
});

/** The hand-off Sales manager answers for a voidable sale (sales-manager spec §5.5). */
export const HANDOFF_VOID: Handoff = {
  action: "VOID",
  url: "/sale?mode=void&sale=000123",
  reason: null,
};

/** The reversal document `POST /api/sales/{number}/void` answers with. */
export const VOID_REVERSAL: VoidReversal = {
  id: 5,
  kind: "VOID",
  number: null,
  reference: null,
  original_sale_reference: "000123",
  session_reference: "S-000012",
  reason: "RANG TWICE",
  refund_total: "15.00",
  at: "2026-12-11T09:55:00+11:00",
  lines: [
    {
      id: 1,
      sale_line_id: 1,
      sku: "BEV-0001",
      name: "COFFEE",
      qty: "2.000",
      unit_cost: "2.50",
      restock: true,
    },
  ],
  refunds: [{ id: 1, method: "CASH", amount: "10.00", note: null }],
};

/** The same sale after its void: the receipt carries the marker (sales PRD §9.4). */
export const VOIDED_RECEIPT: Receipt = receipt({
  voided: { at: "2026-12-11T09:55:00+11:00", by: "Mary Manager", reason: "RANG TWICE" },
});
