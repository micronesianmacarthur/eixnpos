/**
 * Fixtures for the stock-count tests, shaped exactly as `inventory.serializers` emits them
 * (inventory-adjustments spec §2, §6; frontend.md §9).
 *
 * Money is a 2dp string, quantities are 3dp strings, timestamps carry the shop offset. The blind
 * fixture is the important one: its `OPEN` lines carry **no** `expected_qty`, `difference_qty` or
 * `unit_cost` — the server omits them, so a fixture that invented them would test a payload the
 * API never sends.
 */

import type { Page } from "../inventory/api";
import type {
  AdjustmentDetail,
  AdjustmentPreview,
  AdjustmentSummary,
  VarianceReport,
} from "../inventory/adjustmentsApi";

export function summary(overrides: Partial<AdjustmentSummary> = {}): AdjustmentSummary {
  return {
    id: 7,
    reference: null,
    state: "OPEN",
    started_by_id: 2,
    started_by_name: "Mary Manager",
    started_at: "2026-12-13T09:12:00+11:00",
    scope_kind: "NONE",
    scope_category_id: null,
    default_cause: "COUNT ERROR",
    note: null,
    posted_by_id: null,
    posted_by_name: null,
    posted_at: null,
    cancelled_by_id: null,
    cancelled_at: null,
    cancel_reason: null,
    version: 1,
    lines: 4,
    counted: 2,
    not_counted: 2,
    ...overrides,
  };
}

/**
 * One open sheet: four lines, two counted and two not. The counted rows carry a cause and a note;
 * none of the three blind figures is present (ADR 0024).
 */
export function openSheet(overrides: Partial<AdjustmentDetail> = {}): AdjustmentDetail {
  return {
    adjustment: summary(),
    lines: [
      {
        id: 71,
        adjustment_id: 7,
        product_id: 42,
        sku: "bvr-0042",
        name: "BOTTLED WATER",
        category_name: "BEVERAGES",
        is_archived: false,
        state: "COUNTED",
        counted_qty: "9.000",
        cause_code: "BROKEN",
        note: "CASE DROPPED",
        touched_by_id: 3,
        touched_by_name: "Carl Cashier",
        touched_at: "2026-12-13T10:02:00+11:00",
      },
      {
        id: 72,
        adjustment_id: 7,
        product_id: 43,
        sku: "sna-0043",
        name: "SALTED CRACKERS",
        category_name: "SNACKS",
        is_archived: false,
        state: "COUNTED",
        counted_qty: "12.000",
        cause_code: null,
        note: null,
        touched_by_id: 2,
        touched_by_name: "Mary Manager",
        touched_at: "2026-12-13T10:05:00+11:00",
      },
      {
        id: 73,
        adjustment_id: 7,
        product_id: 10,
        sku: "cbn-0010",
        name: "CANNED BEANS",
        category_name: "PANTRY",
        is_archived: false,
        state: "NOT_COUNTED",
        counted_qty: null,
        cause_code: null,
        note: null,
        touched_by_id: 2,
        touched_by_name: "Mary Manager",
        touched_at: "2026-12-13T09:12:00+11:00",
      },
      {
        id: 74,
        adjustment_id: 7,
        product_id: 46,
        sku: "bak-0046",
        name: "OLD STOCK",
        category_name: "RETIRED",
        is_archived: true,
        state: "NOT_COUNTED",
        counted_qty: null,
        cause_code: null,
        note: null,
        touched_by_id: 2,
        touched_by_name: "Mary Manager",
        touched_at: "2026-12-13T09:12:00+11:00",
      },
    ],
    ...overrides,
  };
}

/** The posting confirmation: the same sheet, revealed (spec §3, ADR 0024 §3). */
export const PREVIEW: AdjustmentPreview = {
  id: 7,
  reference: null,
  counted: 2,
  not_counted: 2,
  net_qty: "-3.000",
  net_value: "-3.60",
  blockers: [],
  lines: [
    {
      line_id: 71,
      product_id: 42,
      sku: "bvr-0042",
      name: "BOTTLED WATER",
      state: "COUNTED",
      expected_qty: "12.000",
      counted_qty: "9.000",
      difference_qty: "-3.000",
      unit_cost: null,
      unit_cost_hint: "1.20",
      value: "-3.60",
      blockers: [],
    },
    {
      line_id: 72,
      product_id: 43,
      sku: "sna-0043",
      name: "SALTED CRACKERS",
      state: "COUNTED",
      expected_qty: "12.000",
      counted_qty: "12.000",
      difference_qty: "0.000",
      unit_cost: null,
      unit_cost_hint: "2.00",
      value: "0.00",
      blockers: [],
    },
    {
      line_id: 73,
      product_id: 10,
      sku: "cbn-0010",
      name: "CANNED BEANS",
      state: "NOT_COUNTED",
      expected_qty: null,
      counted_qty: null,
      difference_qty: null,
      unit_cost: null,
      unit_cost_hint: "0.95",
      value: null,
      blockers: [],
    },
    {
      line_id: 74,
      product_id: 46,
      sku: "bak-0046",
      name: "OLD STOCK",
      state: "NOT_COUNTED",
      expected_qty: null,
      counted_qty: null,
      difference_qty: null,
      unit_cost: null,
      unit_cost_hint: null,
      value: null,
      blockers: [],
    },
  ],
};

/** A posted document: a loss, a zero difference, a gain with a stated cost and one skip (§7). */
export function postedDocument(overrides: Partial<AdjustmentDetail> = {}): AdjustmentDetail {
  return {
    adjustment: summary({
      id: 8,
      reference: "ADJ-000004",
      state: "POSTED",
      posted_by_id: 2,
      posted_by_name: "Mary Manager",
      posted_at: "2026-12-13T11:30:00+11:00",
    }),
    lines: [
      {
        id: 81,
        adjustment_id: 8,
        product_id: 42,
        sku: "bvr-0042",
        name: "BOTTLED WATER",
        category_name: "BEVERAGES",
        is_archived: false,
        state: "COUNTED",
        expected_qty: "12.000",
        counted_qty: "9.000",
        difference_qty: "-3.000",
        unit_cost: null,
        cause_code: "BROKEN",
        note: "CASE DROPPED",
        touched_by_id: 3,
        touched_by_name: "Carl Cashier",
        touched_at: "2026-12-13T10:02:00+11:00",
      },
      {
        id: 82,
        adjustment_id: 8,
        product_id: 43,
        sku: "sna-0043",
        name: "SALTED CRACKERS",
        category_name: "SNACKS",
        is_archived: false,
        state: "COUNTED",
        expected_qty: "5.000",
        counted_qty: "5.000",
        difference_qty: "0.000",
        unit_cost: null,
        cause_code: null,
        note: null,
        touched_by_id: 2,
        touched_by_name: "Mary Manager",
        touched_at: "2026-12-13T10:05:00+11:00",
      },
      {
        id: 83,
        adjustment_id: 8,
        product_id: 10,
        sku: "cbn-0010",
        name: "CANNED BEANS",
        category_name: "PANTRY",
        is_archived: false,
        state: "COUNTED",
        expected_qty: "20.000",
        counted_qty: "24.000",
        difference_qty: "4.000",
        unit_cost: "1.10",
        cause_code: "OTHER",
        note: "FOUND BEHIND THE RACK",
        touched_by_id: 2,
        touched_by_name: "Mary Manager",
        touched_at: "2026-12-13T10:06:00+11:00",
      },
      {
        id: 84,
        adjustment_id: 8,
        product_id: 46,
        sku: "bak-0046",
        name: "OLD STOCK",
        category_name: "RETIRED",
        is_archived: true,
        state: "NOT_COUNTED",
        expected_qty: null,
        counted_qty: null,
        difference_qty: null,
        unit_cost: null,
        cause_code: null,
        note: null,
        touched_by_id: 2,
        touched_by_name: "Mary Manager",
        touched_at: "2026-12-13T09:12:00+11:00",
      },
    ],
    ...overrides,
  };
}

/** One cancelled sheet: lines kept, no number, final (PRD §1.4). */
export function cancelledDocument(): AdjustmentDetail {
  return {
    adjustment: summary({
      id: 9,
      reference: null,
      state: "CANCELLED",
      cancelled_by_id: 2,
      cancelled_at: "2026-12-13T12:00:00+11:00",
      cancel_reason: "STARTED TWICE",
    }),
    lines: openSheet().lines,
  };
}

/** One page of the list: the open sheet first, then a posted and a cancelled document (§6). */
export const LIST_PAGE: Page<AdjustmentSummary> = {
  count: 3,
  page: 1,
  page_size: 25,
  pages: 1,
  results: [
    summary(),
    summary({
      id: 8,
      reference: "ADJ-000004",
      state: "POSTED",
      started_at: "2026-12-12T08:00:00+11:00",
      posted_by_id: 2,
      posted_by_name: "Mary Manager",
      posted_at: "2026-12-12T09:30:00+11:00",
      scope_kind: "ALL",
      lines: 10,
      counted: 9,
      not_counted: 1,
    }),
    summary({
      id: 9,
      reference: null,
      state: "CANCELLED",
      started_at: "2026-12-11T08:00:00+11:00",
      cancelled_by_id: 2,
      cancelled_at: "2026-12-11T08:30:00+11:00",
      cancel_reason: "STARTED TWICE",
      scope_kind: "CATEGORY",
      scope_category_id: 1,
      lines: 0,
      counted: 0,
      not_counted: 0,
    }),
  ],
};

/** The variance report: lost 3 / found 4 / net +1, with every cause row present (§6). */
export const REPORT: VarianceReport = {
  summary: {
    lost: { qty: "3.000", value: "3.60" },
    found: { qty: "4.000", value: "4.40" },
    net: { qty: "1.000", value: "0.80" },
    causes: [
      { cause_code: "BROKEN", qty: "-3.000", value: "3.60" },
      { cause_code: "MISSING", qty: "0.000", value: "0.00" },
      { cause_code: "EXPIRED", qty: "0.000", value: "0.00" },
      { cause_code: "SAMPLE", qty: "0.000", value: "0.00" },
      { cause_code: "COUNT ERROR", qty: "0.000", value: "0.00" },
      { cause_code: "OTHER", qty: "4.000", value: "4.40" },
    ],
  },
  count: 2,
  page: 1,
  page_size: 25,
  pages: 1,
  results: [
    {
      line_id: 81,
      adjustment_id: 8,
      reference: "ADJ-000004",
      posted_at: "2026-12-13T11:30:00+11:00",
      product_id: 42,
      sku: "bvr-0042",
      name: "BOTTLED WATER",
      cause_code: "BROKEN",
      expected_qty: "12.000",
      counted_qty: "9.000",
      difference_qty: "-3.000",
      unit_cost: null,
      value: "3.60",
      operator_id: 2,
      operator_name: "Mary Manager",
    },
    {
      line_id: 83,
      adjustment_id: 8,
      reference: "ADJ-000004",
      posted_at: "2026-12-13T11:30:00+11:00",
      product_id: 10,
      sku: "cbn-0010",
      name: "CANNED BEANS",
      cause_code: "OTHER",
      expected_qty: "20.000",
      counted_qty: "24.000",
      difference_qty: "4.000",
      unit_cost: "1.10",
      value: "4.40",
      operator_id: 2,
      operator_name: "Mary Manager",
    },
  ],
};

/** The report's empty answer. */
export const REPORT_EMPTY: VarianceReport = {
  summary: {
    lost: { qty: "0.000", value: "0.00" },
    found: { qty: "0.000", value: "0.00" },
    net: { qty: "0.000", value: "0.00" },
    causes: REPORT.summary.causes.map((row) => ({ ...row, qty: "0.000", value: "0.00" })),
  },
  count: 0,
  page: 1,
  page_size: 25,
  pages: 0,
  results: [],
};

/**
 * A blocked post: the 422 `adjustment_blocked` the refusal carries (§4 step 5).
 *
 * The row that caused it names the line, the product, the counted quantity, the on-hand the post
 * saw and the delta it could not apply — which is what lets the screen bind it to that row.
 */
export const BLOCKED_POST = {
  error: {
    code: "adjustment_blocked",
    message: "This adjustment cannot post; correct the listed lines and post again.",
    fields: {
      lines: [
        {
          code: "insufficient_stock",
          message: "bvr-0042 BOTTLED WATER has 2 on hand; cannot apply -3.",
          line_id: 71,
          product_id: 42,
          product: "bvr-0042 BOTTLED WATER",
          counted_qty: "9.000",
          on_hand_qty: "2.000",
          delta: "-3.000",
        },
      ],
    },
  },
} as const;

/** The 409 a second start gets, naming the open sheet (ADR 0025 §2). */
export const OPEN_EXISTS = {
  error: {
    code: "open_adjustment_exists",
    message:
      "An open stock adjustment already exists — started by Mary Manager on 2026-12-13 09:12 UTC. Cancel it before starting another.",
    fields: {
      adjustment_id: 7,
      started_by: "Mary Manager",
      started_at: "2026-12-13T09:12:00+11:00",
    },
  },
} as const;
