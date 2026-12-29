/**
 * The close register's fixtures, shaped exactly as `close.serializers` answers (close spec §3-§5).
 *
 * Two things are deliberate here:
 *
 * * `CLOSE_ATTEMPT_*` carry the attempt's own numbers and nothing else — no expected cash, no
 *   difference. The blind-count tests would be meaningless against a fixture that leaked either.
 * * The summary's figures agree with the attempt's: counted 1842.10, expected 1845.55, difference
 *   -3.45 SHORT, which is the PRD §4.4 example. The cash walk adds up by eye:
 *   200.00 + 1650.00 - 24.45 + 20.00 = 1845.55.
 */

import type {
  Attempt,
  CloseRegister,
  RecordRow,
  SessionDetail,
  SessionRow,
  SheetDenomination,
  Summary,
} from "../close/api";

/** The US set close spec §1 seeds: coins first, then bills. */
export const CLOSE_DENOMINATIONS: SheetDenomination[] = [
  { id: 1, label: "1¢", kind: "COIN", value: "0.01", display_order: 1 },
  { id: 2, label: "5¢", kind: "COIN", value: "0.05", display_order: 2 },
  { id: 3, label: "10¢", kind: "COIN", value: "0.10", display_order: 3 },
  { id: 4, label: "25¢", kind: "COIN", value: "0.25", display_order: 4 },
  { id: 5, label: "$1", kind: "BILL", value: "1.00", display_order: 5 },
  { id: 6, label: "$5", kind: "BILL", value: "5.00", display_order: 6 },
  { id: 7, label: "$10", kind: "BILL", value: "10.00", display_order: 7 },
  { id: 8, label: "$20", kind: "BILL", value: "20.00", display_order: 8 },
  { id: 9, label: "$50", kind: "BILL", value: "50.00", display_order: 9 },
  { id: 10, label: "$100", kind: "BILL", value: "100.00", display_order: 10 },
];

export const OPEN_SESSION: SessionRow = {
  id: 22,
  ref: "S-000012",
  state: "OPEN",
  opened_by_id: 3,
  opened_by: "Carl Cashier",
  opened_at: "2026-12-12T08:05:00+11:00",
  age_minutes: 187,
  opening_float: "200.00",
  sales_count: 47,
  revenue: "1950.00",
};

/** A posted session's record — the session that was closed yesterday. */
export const CLOSE_RECORD: RecordRow = {
  id: 7,
  session_id: 21,
  ref: "S-000011",
  opened_at: "2026-12-11T08:02:00+11:00",
  opened_by_id: 3,
  opened_by: "Carl Cashier",
  closed_at: "2026-12-11T18:40:00+11:00",
  closed_by_id: 2,
  closed_by: "Mary Manager",
  opening_float: "200.00",
  counted_total: "1842.10",
  kept_float: "200.00",
  expected_cash: "1845.55",
  difference: "-3.45",
  direction: "SHORT",
  reason: "Tendered the wrong change on a school-run sale.",
  recounts: 1,
  report_filename: "close-S-000011.pdf",
  report_file_error: null,
};

/**
 * The sentence a failed accountant's-file write records (spec §5.2) — the reason the closed state
 * and the closed-session row show, and the one thing a successful write never shows.
 */
export const CLOSE_REPORT_FILE_ERROR =
  "could not write the accountant's file /export/reports/accounting/01-raw/close-S-000012.json: [Errno 28] No space left on device";

export const CLOSE_REGISTER: CloseRegister = {
  open: OPEN_SESSION,
  denominations: CLOSE_DENOMINATIONS,
  closed: { count: 1, page: 1, page_size: 20, pages: 1, results: [CLOSE_RECORD] },
};

/** The register once today's session has been posted: nothing open, the new record on top. */
export const CLOSE_REGISTER_POSTED: CloseRegister = {
  open: null,
  denominations: CLOSE_DENOMINATIONS,
  closed: {
    count: 2,
    page: 1,
    page_size: 20,
    pages: 1,
    results: [
      {
        ...CLOSE_RECORD,
        id: 8,
        session_id: 22,
        ref: "S-000012",
        closed_at: "2026-12-12T19:05:00+11:00",
        closed_by: "Mary Manager",
      },
      CLOSE_RECORD,
    ],
  },
};

export const CLOSE_SESSION_DETAIL: SessionDetail = {
  session: OPEN_SESSION,
  record: null,
  attempt: null,
  can_close: true,
};

/** The detail while a draft close is saved at step 2 — the landing's resume state (PRD §8). */
export const CLOSE_SESSION_DETAIL_WITH_ATTEMPT: SessionDetail = {
  session: OPEN_SESSION,
  record: null,
  attempt: {
    step: 2,
    recounts: 0,
    started_by_id: 3,
    started_by: "Carl Cashier",
    started_at: "2026-12-12T18:30:00+11:00",
  },
  can_close: true,
};

/** Step 1, nothing counted yet: the attempt a fresh entry starts. */
export const CLOSE_ATTEMPT_EMPTY: Attempt = {
  session_id: 22,
  ref: "S-000012",
  step: 1,
  recounts: 0,
  started_by_id: 2,
  started_by: "Mary Manager",
  started_at: "2026-12-12T19:00:00+11:00",
  started_by_another_user: false,
  opening_float: "200.00",
  counted: {},
  counted_total: "0.00",
  keep_float: "200.00",
  removed: {},
  removed_total: "0.00",
  kept_total: "0.00",
  removal_target: "0.00",
  proposal: [],
};

const FULL_PROPOSAL = [
  { denomination_id: 10, label: "$100", kind: "BILL", value: "100.00", qty: 15, amount: "1500.00" },
  { denomination_id: 8, label: "$20", kind: "BILL", value: "20.00", qty: 7, amount: "140.00" },
  { denomination_id: 6, label: "$5", kind: "BILL", value: "5.00", qty: 0, amount: "0.00" },
  { denomination_id: 5, label: "$1", kind: "BILL", value: "1.00", qty: 2, amount: "2.00" },
  { denomination_id: 3, label: "10¢", kind: "COIN", value: "0.10", qty: 1, amount: "0.10" },
];

/** Step 1 saved: 15 × $100, 12 × $20, 20 × $5, 2 × $1 and 1 × 10¢ = 1,842.10. */
export const CLOSE_ATTEMPT_COUNTED: Attempt = {
  ...CLOSE_ATTEMPT_EMPTY,
  step: 1,
  counted: { "10": 15, "8": 12, "6": 20, "5": 2, "3": 1 },
  counted_total: "1842.10",
  keep_float: "200.00",
  removal_target: "1642.10",
  proposal: FULL_PROPOSAL,
};

/** Step 2 saved with the server's proposal accepted: 1,642.10 removed, 200.00 kept. */
export const CLOSE_ATTEMPT_REMOVED: Attempt = {
  ...CLOSE_ATTEMPT_COUNTED,
  step: 2,
  removed: { "10": 15, "8": 7, "5": 2, "3": 1 },
  removed_total: "1642.10",
  kept_total: "200.00",
  removal_target: "1642.10",
};

/** The same step-2 attempt with 300.00 kept: the operator raised the float by 100.00. */
export const CLOSE_ATTEMPT_REMOVED_300: Attempt = {
  ...CLOSE_ATTEMPT_COUNTED,
  step: 2,
  keep_float: "300.00",
  removed: { "10": 15, "8": 2, "5": 2, "3": 1 },
  removed_total: "1542.10",
  kept_total: "300.00",
  removal_target: "1542.10",
  proposal: [
    { denomination_id: 10, label: "$100", kind: "BILL", value: "100.00", qty: 15, amount: "1500.00" },
    { denomination_id: 8, label: "$20", kind: "BILL", value: "20.00", qty: 2, amount: "40.00" },
    { denomination_id: 6, label: "$5", kind: "BILL", value: "5.00", qty: 0, amount: "0.00" },
    { denomination_id: 5, label: "$1", kind: "BILL", value: "1.00", qty: 2, amount: "2.00" },
    { denomination_id: 3, label: "10¢", kind: "COIN", value: "0.10", qty: 1, amount: "0.10" },
  ],
};

/** The same step-2 attempt, opened by someone else: the resume banner's case (PRD §8). */
export const CLOSE_ATTEMPT_REMOVED_OTHER: Attempt = {
  ...CLOSE_ATTEMPT_REMOVED,
  started_by_id: 3,
  started_by: "Carl Cashier",
  started_at: "2026-12-12T18:30:00+11:00",
  started_by_another_user: true,
};

/** Step 1 again after a recount: the counter moved, the quantities stayed (PRD §4.3). */
export const CLOSE_ATTEMPT_RECOUNTED: Attempt = {
  ...CLOSE_ATTEMPT_COUNTED,
  recounts: 1,
};

/**
 * The same step-1 attempt when the draft already had a removal: the payload still carries it, but it
 * was measured against the previous count, so step 2 must not reuse it (close/services `recount`).
 */
export const CLOSE_ATTEMPT_RECOUNTED_STALE: Attempt = {
  ...CLOSE_ATTEMPT_REMOVED,
  step: 1,
  recounts: 1,
};

/** The count after that recount: ten hundreds instead of fifteen, with the stale removal still stored. */
export const CLOSE_ATTEMPT_RECOUNTED_NEW_COUNT: Attempt = {
  ...CLOSE_ATTEMPT_RECOUNTED_STALE,
  counted: { "10": 10, "8": 12, "6": 20, "5": 2, "3": 1 },
  counted_total: "1342.10",
  keep_float: "200.00",
  removal_target: "1142.10",
  proposal: [
    { denomination_id: 10, label: "$100", kind: "BILL", value: "100.00", qty: 10, amount: "1000.00" },
    { denomination_id: 8, label: "$20", kind: "BILL", value: "20.00", qty: 7, amount: "140.00" },
    { denomination_id: 6, label: "$5", kind: "BILL", value: "5.00", qty: 0, amount: "0.00" },
    { denomination_id: 5, label: "$1", kind: "BILL", value: "1.00", qty: 2, amount: "2.00" },
    { denomination_id: 3, label: "10¢", kind: "COIN", value: "0.10", qty: 1, amount: "0.10" },
  ],
};

const DENOMINATION_LINES = [
  {
    denomination_id: 10,
    label: "$100",
    kind: "BILL",
    value: "100.00",
    counted_qty: 15,
    removed_qty: 15,
    kept_qty: 0,
    counted_amount: "1500.00",
    removed_amount: "1500.00",
    kept_amount: "0.00",
  },
  {
    denomination_id: 8,
    label: "$20",
    kind: "BILL",
    value: "20.00",
    counted_qty: 12,
    removed_qty: 7,
    kept_qty: 5,
    counted_amount: "240.00",
    removed_amount: "140.00",
    kept_amount: "100.00",
  },
  {
    denomination_id: 6,
    label: "$5",
    kind: "BILL",
    value: "5.00",
    counted_qty: 20,
    removed_qty: 0,
    kept_qty: 20,
    counted_amount: "100.00",
    removed_amount: "0.00",
    kept_amount: "100.00",
  },
  {
    denomination_id: 5,
    label: "$1",
    kind: "BILL",
    value: "1.00",
    counted_qty: 2,
    removed_qty: 2,
    kept_qty: 0,
    counted_amount: "2.00",
    removed_amount: "2.00",
    kept_amount: "0.00",
  },
  {
    denomination_id: 3,
    label: "10¢",
    kind: "COIN",
    value: "0.10",
    counted_qty: 1,
    removed_qty: 1,
    kept_qty: 0,
    counted_amount: "0.10",
    removed_amount: "0.10",
    kept_amount: "0.00",
  },
];

/** Step 3: the drawer is 3.45 short, which is the PRD's own example (PRD §4.4). */
export const CLOSE_SUMMARY: Summary = {
  session_id: 22,
  ref: "S-000012",
  opened_at: "2026-12-12T08:05:00+11:00",
  opened_by: "Carl Cashier",
  step: 2,
  recounts: 0,
  opening_float: "200.00",
  cash_tendered: "1650.00",
  cash_refunded: "24.45",
  payments_received: "20.00",
  payments_count: 1,
  expected_cash: "1845.55",
  counted_total: "1842.10",
  difference: "-3.45",
  direction: "SHORT",
  takings: [
    { method: "CASH", tendered: "1650.00", refunded: "24.45", net: "1625.55", count: 40, informational: false },
    { method: "CARD", tendered: "240.00", refunded: "0.00", net: "240.00", count: 5, informational: true },
    { method: "CHEQUE", tendered: "0.00", refunded: "0.00", net: "0.00", count: 0, informational: true },
    { method: "ON_ACCOUNT", tendered: "60.00", refunded: "0.00", net: "60.00", count: 2, informational: true },
  ],
  denominations: DENOMINATION_LINES,
  as_of: "2026-12-12T19:04:00+11:00",
};

/** The same session balanced: a zero difference offers Close session alone (PRD §4.2). */
export const CLOSE_SUMMARY_BALANCED: Summary = {
  ...CLOSE_SUMMARY,
  cash_tendered: "1668.45",
  expected_cash: "1842.10",
  difference: "0.00",
  direction: "BALANCED",
  takings: [
    { method: "CASH", tendered: "1668.45", refunded: "24.45", net: "1644.00", count: 41, informational: false },
    { method: "CARD", tendered: "240.00", refunded: "0.00", net: "240.00", count: 5, informational: true },
  ],
};

/** The record a successful commit answers with. */
export const CLOSE_COMMIT_RECORD: RecordRow = {
  ...CLOSE_RECORD,
  id: 8,
  session_id: 22,
  ref: "S-000012",
  opened_at: "2026-12-12T08:05:00+11:00",
  opened_by: "Carl Cashier",
  closed_at: "2026-12-12T19:05:00+11:00",
  closed_by_id: 2,
  closed_by: "Mary Manager",
  reason: "Two dollars short after the school run.",
  recounts: 0,
  report_filename: "close-S-000012.pdf",
};
