/**
 * Fixtures for the Sales manager's tests, shaped exactly as the serializers emit them.
 *
 * Money is a 2dp string, quantities are 3dp strings and every timestamp carries the shop offset
 * (frontend.md §9: "MSW fixtures of the real serializers"). A fixture that used a number or a
 * `Date` would hide the very bug the screen's tests exist to catch, so none does.
 */

import type { CloseRegister } from "../close/api";
import type { Handoff, Receipt } from "../sale/api";
import type {
  LedgerPage,
  LedgerRow,
  LedgerTotals,
  ReturnDetail,
  SaleDetail,
  SessionOption,
} from "../salesManager/api";
import { RECEIPT } from "./sales";

/** §4.3's four figures: the footer describes the whole filtered set, not the visible page. */
export const LEDGER_TOTALS: LedgerTotals = {
  sales: 142,
  gross: "4310.25",
  returns: 6,
  return_total: "-210.00",
};

export function row(overrides: Partial<LedgerRow> = {}): LedgerRow {
  return {
    kind: "SALE",
    number: "000123",
    occurred_at: "2026-12-12T14:32:00+11:00",
    session: { ref: "S-000012", state: "OPEN" },
    customer: null,
    cashier: "Carl Cashier",
    payments: ["CASH"],
    total: "84.50",
    state: "COMPLETED",
    returned_value: "0.00",
    original_sale: null,
    ...overrides,
  };
}

/** A plain sale in the open session: voidable by every role (PRD §7). */
export const SALE_ROW = row();

/** A posted sale a manager may return, partially back already (PRD §1). */
export const POSTED_SALE_ROW = row({
  number: "000118",
  occurred_at: "2026-12-11T16:10:00+11:00",
  session: { ref: "S-000011", state: "POSTED" },
  customer: "ACME LTD",
  payments: ["CARD", "ON ACCOUNT"],
  total: "120.00",
  state: "PARTIALLY RETURNED",
  returned_value: "12.00",
});

/** A `RET-` document, badged `RETURN` and linked to the sale it reverses (PRD §1, §3). */
export const RETURN_ROW = row({
  kind: "RETURN",
  number: "RET-000045",
  occurred_at: "2026-12-12T15:02:00+11:00",
  session: { ref: "S-000012", state: "OPEN" },
  customer: "ACME LTD",
  cashier: "Mary Manager",
  payments: ["CASH"],
  total: "-12.00",
  state: "RETURN",
  returned_value: null,
  original_sale: "000118",
});

/** A voided sale: its badge overrides everything else (§4.2, decision D3). */
export const VOIDED_ROW = row({
  number: "000120",
  occurred_at: "2026-12-12T12:00:00+11:00",
  state: "VOIDED",
  total: "15.00",
  payments: ["CASH"],
});

export function page(results: LedgerRow[], overrides: Partial<LedgerPage> = {}): LedgerPage {
  return {
    count: results.length,
    page: 1,
    page_size: 25,
    pages: 1,
    totals: LEDGER_TOTALS,
    results,
    ...overrides,
  };
}

/**
 * Two pages whose boundary is a tie on `occurred_at`: the merged order is the server's
 * (`occurred_at DESC, kind, number DESC`, decision S4), and the client renders it as given — it
 * never re-sorts or slices, which is what keeps page 1 and page 2 free of duplicates and gaps.
 */
export const PAGE_ONE = page(
  [
    row({
      kind: "RETURN",
      number: "RET-000045",
      occurred_at: "2026-12-12T12:00:00+11:00",
      customer: "ACME LTD",
      cashier: "Mary Manager",
      total: "-12.00",
      state: "RETURN",
      returned_value: null,
      original_sale: "000118",
    }),
    row({ number: "000123", occurred_at: "2026-12-12T11:59:00+11:00" }),
  ],
  { count: 26, page: 1, pages: 2 },
);

export const PAGE_TWO = page(
  [
    row({ kind: "RETURN", number: "RET-000046", occurred_at: "2026-12-12T12:00:00+11:00", total: "-3.00", state: "RETURN", returned_value: null, original_sale: "000120" }),
    row({ number: "000121", occurred_at: "2026-12-12T11:41:00+11:00" }),
  ],
  { count: 26, page: 2, pages: 2 },
);

export const SALE_DETAIL: SaleDetail = {
  number: "000123",
  state: "PARTIALLY RETURNED",
  occurred_at: "2026-12-12T14:32:00+11:00",
  session: { ref: "S-000012", state: "OPEN" },
  cashier: "Carl Cashier",
  customer: null,
  lines: [
    {
      id: 1,
      product_id: 1,
      sku: "BEV-0001",
      name: "COFFEE",
      qty: "2.000",
      unit_price: "5.00",
      discount: "0.00",
      line_total: "10.00",
      returned_qty: "1.000",
    },
    {
      id: 2,
      product_id: 2,
      sku: "BEV-0002",
      name: "TEA",
      qty: "1.000",
      unit_price: "4.00",
      discount: "0.50",
      line_total: "3.50",
      returned_qty: "0.000",
    },
  ],
  tenders: [
    {
      id: 11,
      method: "CASH",
      amount: "20.00",
      at: "2026-12-12T14:32:00+11:00",
      cashier: "Carl Cashier",
      change_due: "6.50",
    },
  ],
  reversals: [
    {
      number: "RET-000045",
      posted_at: "2026-12-12T15:02:00+11:00",
      amount: "5.00",
      actor: "Mary Manager",
    },
  ],
  void: null,
};

/** The same sale after a void: the drawer carries the reason, time and operator (§5.2). */
export const SALE_DETAIL_VOIDED: SaleDetail = {
  ...SALE_DETAIL,
  state: "VOIDED",
  void: {
    at: "2026-12-12T15:20:00+11:00",
    by: "Mary Manager",
    reason: "RANG TWICE",
  },
};

export const RETURN_DETAIL: ReturnDetail = {
  number: "RET-000045",
  posted_at: "2026-12-12T15:02:00+11:00",
  session: { ref: "S-000012", state: "OPEN" },
  original_sale: "000118",
  lines: [
    {
      id: 3,
      product_id: 1,
      sku: "BEV-0001",
      name: "COFFEE",
      qty: "1.000",
      unit_cost: "2.50",
      restock: true,
    },
    {
      id: 4,
      product_id: 2,
      sku: "BEV-0002",
      name: "TEA",
      qty: "1.000",
      unit_cost: "1.50",
      restock: false,
    },
  ],
  refunds: [
    {
      id: 1,
      method: "CASH",
      amount: "4.00",
      note: "Customer has no outstanding balance — this portion is refunded in cash.",
    },
    { id: 2, method: "ON ACCOUNT", amount: "1.00", note: null },
  ],
  reason: "DAMAGED ON THE WAY HOME",
  actor: "Mary Manager",
  approver: "Mary Manager",
};

/** The mixed sale the receipt tab and `/receipt/:number` both render (PRD §3). */
export const MIXED_RECEIPT: Receipt = {
  ...RECEIPT,
  title: "INVOICE",
  documents: [
    { title: "RECEIPT", total: "8.00" },
    { title: "INVOICE", total: "2.00" },
  ],
};

/** The same sale after its void: the marker the re-display must carry (§5.4). */
export const VOIDED_RECEIPT: Receipt = {
  ...RECEIPT,
  voided: { at: "2026-12-12T15:20:00+11:00", by: "Mary Manager", reason: "RANG TWICE" },
};

/** `GET /api/close` — the session filter's options: the open session and one posted one. */
export const SESSIONS: CloseRegister = {
  open: {
    id: 7,
    ref: "S-000012",
    state: "OPEN",
    opened_by_id: 3,
    opened_by: "Carl Cashier",
    opened_at: "2026-12-12T08:05:00+11:00",
    age_minutes: 377,
    opening_float: "200.00",
    sales_count: 6,
    revenue: "4310.25",
  },
  denominations: [],
  closed: {
    count: 1,
    page: 1,
    page_size: 100,
    pages: 1,
    results: [
      {
        id: 1,
        session_id: 8,
        ref: "S-000011",
        opened_at: "2026-12-11T06:12:00+11:00",
        opened_by_id: 2,
        opened_by: "Mary Manager",
        closed_at: "2026-12-11T18:40:00+11:00",
        closed_by_id: 2,
        closed_by: "Mary Manager",
        opening_float: "200.00",
        counted_total: "2660.00",
        kept_float: "200.00",
        expected_cash: "2660.25",
        difference: "-0.25",
        direction: "SHORT",
        reason: "TILL SHORT 25C",
        recounts: 0,
        report_filename: "close-S-000011.pdf",
        report_file_error: null,
      },
    ],
  },
};

/** The session options `ledger.ts` labels, in the order the read returns them. */
export const SESSION_OPTIONS: SessionOption[] = [
  {
    id: 7,
    ref: "S-000012",
    state: "OPEN",
    opened_at: "2026-12-12T08:05:00+11:00",
    closed_at: null,
  },
  {
    id: 8,
    ref: "S-000011",
    state: "POSTED",
    opened_at: "2026-12-11T06:12:00+11:00",
    closed_at: "2026-12-11T18:40:00+11:00",
  },
];

/** `GET /api/users?status=active` — the cashier filter's options for a manager or an admin. */
export const STAFF_PAGE = {
  count: 2,
  page: 1,
  page_size: 100,
  pages: 1,
  results: [
    {
      id: 3,
      display_name: "Carl Cashier",
      username: "carl.cashier",
      role: "CASHIER",
      status: "Active",
      email: null,
      phone: null,
      last_sign_in: "2026-12-12T08:01:00+11:00",
      version: 1,
    },
    {
      id: 2,
      display_name: "Mary Manager",
      username: "mary.manager",
      role: "MANAGER",
      status: "Active",
      email: null,
      phone: null,
      last_sign_in: "2026-12-12T07:59:00+11:00",
      version: 1,
    },
  ],
};

/** §5.5's three answers: an action, a disabled Return with its reason, and nothing at all. */
export const HANDOFF_VOID: Handoff = {
  action: "VOID",
  url: "/sale?mode=void&sale=000123",
  reason: null,
};

export const HANDOFF_RETURN: Handoff = {
  action: "RETURN",
  url: "/sale?mode=return&sale=000118",
  reason: null,
};

export const HANDOFF_NO_SESSION: Handoff = {
  action: null,
  url: null,
  reason: "Open a trading session to record a return.",
};

export const HANDOFF_CASHIER: Handoff = {
  action: null,
  url: null,
  reason: "Returns are recorded by a manager or an admin.",
};

export const HANDOFF_ALREADY_VOIDED: Handoff = {
  action: null,
  url: null,
  reason: "Sale 000120 is already voided.",
};
