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
  ReturnPreview,
  ReturnReversal,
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

/**
 * A posted sale that can still be partly returned: two tender methods, one line untouched and one
 * already fully back (sales PRD §10.3). The header the return screen renders read-only.
 */
export const RETURN_RECEIPT: Receipt = receipt({
  customer: "ANA KEPA",
  title: "INVOICE",
  lines: [
    {
      sku: "BEV-0001",
      name: "COFFEE",
      qty: "2.000",
      unit_price: "5.00",
      discount: "0.00",
      line_total: "10.00",
    },
    {
      sku: "BEV-0002",
      name: "TEA",
      qty: "1.000",
      unit_price: "4.00",
      discount: "0.00",
      line_total: "4.00",
    },
  ],
  total: "14.00",
  tenders: [
    { method: "CASH", label: "Cash", amount: "8.00", change_due: null },
    { method: "ON_ACCOUNT", label: "On account", amount: "6.00", change_due: null },
  ],
  change_due: "0.00",
  documents: [
    { title: "RECEIPT", total: "8.00" },
    { title: "INVOICE", total: "6.00" },
  ],
});

/**
 * `POST /api/sales/{number}/return/preview` — the whole remaining value (10.00 of a 14.00 sale)
 * split pro-rata over its tenders 8.00/6.00, and a TEA line that is already fully back.
 */
export const RETURN_PREVIEW: ReturnPreview = {
  sale_id: 1,
  sale_reference: "000123",
  session_id: 8,
  session_reference: "S-000013",
  lines: [
    {
      line_id: 1,
      product_id: 1,
      sku: "BEV-0001",
      name: "COFFEE",
      qty_sold: "2.000",
      qty_returned: "0.000",
      qty_remaining: "2.000",
      unit_price: "5.00",
      unit_cost: "2.50",
      remaining_value: "10.00",
    },
    {
      line_id: 2,
      product_id: 2,
      sku: "BEV-0002",
      name: "TEA",
      qty_sold: "1.000",
      qty_returned: "1.000",
      qty_remaining: "0.000",
      unit_price: "4.00",
      unit_cost: "1.50",
      remaining_value: "0.00",
    },
  ],
  returnable_value: "10.00",
  suggested_refunds: [
    { method: "CASH", amount: "5.71" },
    { method: "ON_ACCOUNT", amount: "4.29" },
  ],
};

/**
 * The posted `RET-` document for a one-coffee return: the on-account share the customer's balance
 * could not absorb came back as a cash line carrying PRD §10.4's own explanation.
 */
export const RETURN_REVERSAL: ReturnReversal = {
  id: 9,
  kind: "RETURN",
  number: 45,
  reference: "RET-000045",
  original_sale_id: 1,
  original_sale_reference: "000123",
  session_id: 8,
  session_reference: "S-000013",
  reason: "DAMAGED ON THE WAY HOME",
  actor_id: 2,
  approver_id: 2,
  refund_total: "5.00",
  at: "2026-12-12T10:05:00+11:00",
  lines: [
    {
      id: 3,
      sale_line_id: 1,
      sku: "BEV-0001",
      name: "COFFEE",
      qty: "1.000",
      unit_cost: "2.50",
      restock: true,
    },
  ],
  refunds: [
    {
      id: 1,
      method: "CASH",
      amount: "4.00",
      note: "Customer has no outstanding balance — this portion is refunded in cash.",
    },
    { id: 2, method: "ON_ACCOUNT", amount: "1.00", note: null },
  ],
};
