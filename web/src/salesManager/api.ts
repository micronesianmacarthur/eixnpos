/**
 * The Sales manager's network contract (sales-manager spec §5), written once for the screen and
 * its tests.
 *
 * Every shape here is what `sales.serializers` emits: money is a 2dp **string**, quantities are
 * 3dp strings, `payments` is the distinct tender-method list in the order the money was taken, and
 * every timestamp already carries the shop offset (spec/README §3-§4). Nothing in this module
 * computes a figure — `apiFetch` is the only transport (frontend.md §4) and the server is the only
 * authority for the rows, the footer totals and the hand-off (frontend.md §5).
 *
 * The surface is read-only: `rows`, the two details and the receipt are GETs, and the hand-off is a
 * GET that answers a validated navigation rather than writing a reversal (sales-manager decision
 * D4). There is no write route to call, which is what makes this screen's read-only promise a
 * structural fact rather than a convention.
 */

import { apiFetch } from "../api/client";
import type { CloseRegister } from "../close/api";
import type { Handoff, Receipt } from "../sale/api";

/** The session a row or a document names: `S-000012` and its `OPEN`/`POSTED` badge (§5.1). */
export type LedgerSession = { ref: string; state: string };

/** One line of the list: a sale with its derived badge, or a `RET-` document (§5.1). */
export type LedgerRow = {
  kind: "SALE" | "RETURN";
  /** The padded sale number (`000123`) or the return number (`RET-000045`). */
  number: string;
  occurred_at: string;
  session: LedgerSession;
  customer: string | null;
  cashier: string;
  payments: string[];
  total: string;
  /** `COMPLETED`, `VOIDED`, `PARTIALLY RETURNED`, `RETURNED`, or `RETURN` on a return row. */
  state: string;
  /** What the returns against this sale gave back; absent on a return row. */
  returned_value: string | null;
  /** The sale a return row reverses; absent on a sale row. */
  original_sale: string | null;
};

/** The footer's four figures over the whole filtered set, never the visible page (§4.3). */
export type LedgerTotals = {
  sales: number;
  gross: string;
  returns: number;
  return_total: string;
};

/** One page of the list, in the shared §6 pagination shape (§5.1). */
export type LedgerPage = {
  count: number;
  page: number;
  page_size: number;
  pages: number;
  totals: LedgerTotals;
  results: LedgerRow[];
};

/** One line of a past sale, with the quantity the returns have already taken back (§5.2). */
export type SaleDetailLine = {
  id: number;
  product_id: number;
  sku: string;
  name: string;
  qty: string;
  unit_price: string;
  discount: string;
  line_total: string;
  returned_qty: string;
};

export type SaleDetailTender = {
  id: number;
  method: string;
  amount: string;
  at: string;
  cashier: string;
  change_due: string | null;
};

export type SaleDetailReversal = {
  number: string;
  posted_at: string;
  amount: string;
  actor: string;
};

/** The void record a voided sale carries: when, by whom and why (§5.2). */
export type VoidMarker = { at: string; by: string; reason: string };

export type SaleDetail = {
  number: string;
  state: string;
  occurred_at: string;
  session: LedgerSession;
  cashier: string;
  customer: string | null;
  lines: SaleDetailLine[];
  tenders: SaleDetailTender[];
  reversals: SaleDetailReversal[];
  void: VoidMarker | null;
};

/** One returned quantity with its restock tick, at the cost the sale captured (§5.3). */
export type ReturnDetailLine = {
  id: number;
  product_id: number;
  sku: string;
  name: string;
  qty: string;
  unit_cost: string;
  restock: boolean;
};

export type ReturnRefund = { id: number; method: string; amount: string; note: string | null };

export type ReturnDetail = {
  number: string;
  posted_at: string;
  session: LedgerSession;
  original_sale: string;
  lines: ReturnDetailLine[];
  refunds: ReturnRefund[];
  reason: string;
  actor: string;
  approver: string | null;
};

/** The sorts the table offers besides the default, spelled as §5.1 names them. */
export const LEDGER_SORTS = ["occurred_at", "number", "total", "customer"] as const;
export type LedgerSort = (typeof LEDGER_SORTS)[number];

/**
 * The filters the list takes, already normalised (`ledger.ts` reads them off the URL).
 *
 * A value that is `null` is absent from the request: the server treats an omitted filter as "all",
 * and sending an empty string instead would be a different, wrong request for `payment` and
 * `state` (both validate their value when present).
 */
export type LedgerQuery = {
  /** Digits only: `RET-45`, `000045` and `45` all go out as `45` (§7, decision S6). */
  q: string | null;
  session: number | null;
  date: string | null;
  dateFrom: string | null;
  dateTo: string | null;
  payment: string | null;
  state: string | null;
  /** A customer id, or the literal `WALK_IN` — the server's own spelling (§4.2). */
  customer: string | number | null;
  cashier: number | null;
  /** `SALES` or `RETURNS`; absent means both (§4.2). */
  type: string | null;
  sort: LedgerSort;
  page: number;
};

/** `GET /api/sales-manager/rows` — one page plus the totals over the whole filtered set (§5.1). */
export function fetchRows(query: LedgerQuery): Promise<LedgerPage> {
  return apiFetch<LedgerPage>(`/sales-manager/rows${queryString(query)}`);
}

/** `GET /api/sales-manager/sales/{number}` — a past sale, read-only (§5.2). */
export function fetchSaleDetail(number: string): Promise<SaleDetail> {
  return apiFetch<SaleDetail>(`/sales-manager/sales/${encodeURIComponent(number)}`);
}

/** `GET /api/sales-manager/returns/{number}` — a `RET-` document, read-only (§5.3). */
export function fetchReturnDetail(number: string): Promise<ReturnDetail> {
  return apiFetch<ReturnDetail>(`/sales-manager/returns/${encodeURIComponent(number)}`);
}

/** `GET /api/sales-manager/sales/{number}/receipt` — the till's own receipt payload (§5.4). */
export function fetchManagerReceipt(number: string): Promise<Receipt> {
  return apiFetch<Receipt>(`/sales-manager/sales/${encodeURIComponent(number)}/receipt`);
}

/**
 * `GET /api/sales-manager/sales/{number}/handoff` — what the row may hand to the till (§5.5).
 *
 * Without `action` the route answers the action the row should show; with it, the route validates
 * the action the screen is about to take, which is what turns the PRD §7 race into the till's own
 * `409 use_return` sentence instead of a navigation the till would refuse.
 */
export function fetchHandoffProbe(number: string): Promise<Handoff> {
  return apiFetch<Handoff>(`/sales-manager/sales/${encodeURIComponent(number)}/handoff`);
}

export function fetchHandoffAction(
  number: string,
  action: "VOID" | "RETURN",
): Promise<Handoff> {
  const query = `?action=${encodeURIComponent(action)}`;
  return apiFetch<Handoff>(`/sales-manager/sales/${encodeURIComponent(number)}/handoff${query}`);
}

/** One session the filter can narrow to: the open one first, then posted newest first (PRD §6). */
export type SessionOption = {
  id: number;
  ref: string;
  state: string;
  opened_at: string;
  /** `null` while the session is open — it has no close time yet. */
  closed_at: string | null;
};

/**
 * The Session filter's options: the open session, then the closed sessions newest first.
 *
 * The read is the close register's own entry payload, which every signed-in role may read and
 * which is the only place a session's close time and its `OPEN`/`POSTED` state are published
 * together. It is read with a wide page so the filter offers the shop's history rather than the
 * first 25 rows of it, and it writes nothing: the register's own screens own the flow.
 */
export async function fetchSessionOptions(): Promise<SessionOption[]> {
  const register = await apiFetch<CloseRegister>("/close?page_size=100");
  const open: SessionOption | null =
    register.open === null
      ? null
      : {
          id: register.open.id,
          ref: register.open.ref,
          state: register.open.state,
          opened_at: register.open.opened_at,
          closed_at: null,
        };
  const posted: SessionOption[] = register.closed.results.map((record) => ({
    id: record.session_id,
    ref: record.ref,
    state: "POSTED",
    opened_at: record.opened_at,
    closed_at: record.closed_at,
  }));
  return open === null ? posted : [open, ...posted];
}

/** One staff member the Cashier filter can narrow to. */
export type StaffOption = { id: number; name: string };

/**
 * The Cashier filter's options.
 *
 * The staff list is Manager/Admin only (users PRD §5.1) — the server's rule, not this screen's — so
 * a manager or an admin gets every active account and a cashier gets their own: the filter's
 * useful question at the counter is "my rows", and rendering a select that answers `403` for a
 * cashier would be an affordance the server refuses.
 */
export async function fetchStaffOptions(role: string, self: StaffOption): Promise<StaffOption[]> {
  if (role !== "MANAGER" && role !== "ADMIN") {
    return [self];
  }
  const page = await apiFetch<{ results: { id: number; display_name: string }[] }>(
    "/users?status=active&page_size=100",
  );
  return page.results.map((user) => ({ id: user.id, name: user.display_name }));
}

/**
 * The query string a `LedgerQuery` makes: absent filters are absent, not empty (§4.2).
 *
 * The names are the API's own, spelled one by one rather than taken from the TypeScript keys —
 * `dateFrom` is `date_from` on the wire (§4.2's table), and an accidental camelCase parameter would
 * be silently ignored by a server that reads only what it knows.
 *
 * The two values that are always present in the object — the default sort and page 1 — are left out
 * when they carry their default, because the server already means them: a bare list is a bare URL,
 * which is what makes "Clear all" finally look like a cleared screen.
 */
function queryString(query: LedgerQuery): string {
  const pairs: [string, string | number | null][] = [
    ["q", query.q],
    ["session", query.session],
    ["date", query.date],
    ["date_from", query.dateFrom],
    ["date_to", query.dateTo],
    ["payment", query.payment],
    ["state", query.state],
    ["customer", query.customer],
    ["cashier", query.cashier],
    ["type", query.type],
    ["sort", query.sort === "occurred_at" ? null : query.sort],
    ["page", query.page === 1 ? null : query.page],
  ];
  const params = new URLSearchParams();
  for (const [name, value] of pairs) {
    if (value === null || value === "") {
      continue;
    }
    params.set(name, String(value));
  }
  const text = params.toString();
  return text === "" ? "" : `?${text}`;
}
