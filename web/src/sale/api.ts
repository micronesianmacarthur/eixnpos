/**
 * The till's network contract (sales spec §6), written once for the screen and its tests.
 *
 * Every shape here is the one `sales.serializers` / `inventory.serializers` /
 * `customers.serializers` emit: money is a 2dp **string**, quantities are 3dp strings, and every
 * timestamp already carries the shop offset (README §3-§4). Nothing in this module computes a
 * figure, parses an amount into a JS `number`, or decides what a sale costs — `apiFetch` is the
 * only transport (frontend.md §4) and the server is the only authority (frontend.md §5).
 */

import { apiFetch } from "../api/client";

/** `GET /api/session/current` — the session bar's row, or `null` when none is open (PRD §1.2). */
export type TradingSession = {
  id: number;
  number: number;
  /** The public number, `S-000012`. */
  ref: string;
  state: string;
  opened_by_id: number;
  opened_by: string;
  /** ISO-8601 with the shop offset applied — render as-is (frontend.md §5). */
  opened_at: string;
  /** Minutes since opening; the visible evidence a session was left open (PRD §1.4). */
  age_minutes: number;
  opening_float: string;
};

export type SuggestedFloat = { suggested_float: string };

/**
 * The session, as the bar reads it. No session is a normal `200` with `session: null`: the till
 * renders its blocking state instead of treating it as a failure (PRD §1.5).
 */
export function fetchCurrentSession(): Promise<{ session: TradingSession | null }> {
  return apiFetch<{ session: TradingSession | null }>("/session/current");
}

/** `GET /api/close/suggested-float` — the previous close's kept float (close spec §3). */
export function fetchSuggestedFloat(): Promise<SuggestedFloat> {
  return apiFetch<SuggestedFloat>("/close/suggested-float");
}

/** `POST /api/session` — open the session with its opening float (PRD §1.2). */
export function openSession(openingFloat: string): Promise<{ session: TradingSession }> {
  return apiFetch<{ session: TradingSession }>("/session", {
    method: "POST",
    body: { opening_float: openingFloat },
  });
}

/** One product the till's search matched (`SaleSearchHitSerializer`). */
export type SearchHit = Productish;

/** What search, recents and category browse all hand the cart: enough to open a line. */
export type Productish = {
  id: number;
  sku: string;
  name: string;
  /** The catalogue price a new line starts at; `null` means the product cannot be sold yet. */
  retail_price: string | null;
  on_hand_qty: string;
  /** `STOCKED` or `NON_STOCK`; a non-stock item takes a quantity prompt when added (PRD §3.2). */
  kind: string;
};

/** `GET /api/sales/search?q=` — ≤15 active hits; a term under two characters answers nothing. */
export function searchProducts(term: string): Promise<SearchHit[]> {
  return apiFetch<SearchHit[]>(`/sales/search?q=${encodeURIComponent(term)}`);
}

/** The shared §6 page shape of the catalogue list and the category list. */
export type Page<T> = {
  count: number;
  page: number;
  page_size: number;
  pages: number;
  results: T[];
};

/** `GET /api/categories` — the category browse's tree (inventory spec §7). */
export type Category = { id: number; name: string; is_archived: boolean };

export function fetchCategories(): Promise<Page<Category>> {
  // Active only: an archived category is not a place to browse the till's catalogue (the product
  // form passes the same filter to its selector).
  return apiFetch<Page<Category>>("/categories?status=active");
}

/** A catalogue row as `GET /api/products?category=` returns it — the fields the till needs. */
export type CatalogueProduct = Productish;

export function fetchProducts(categoryId: number, page: number): Promise<Page<CatalogueProduct>> {
  const query = `category=${categoryId}&page=${page}`;
  return apiFetch<Page<CatalogueProduct>>(`/products?${query}`);
}

/** One customer the F2 modal can attach (`CustomerSearchHitSerializer`). */
export type CustomerHit = {
  id: number;
  name: string;
  contact: string | null;
  credit_enabled: boolean;
  credit_balance: string;
  available_credit: string;
};

/** `GET /api/customers/search?q=` — name only, active only, about twenty hits. */
export function searchCustomers(term: string): Promise<CustomerHit[]> {
  return apiFetch<CustomerHit[]>(`/customers/search?q=${encodeURIComponent(term)}`);
}

/** The server's tender vocabulary (sales `TenderMethod`, PRD §6.1). */
export type TenderMethod = "CASH" | "CARD" | "CHEQUE" | "ON_ACCOUNT";

/** The three supervisor-authorized overrides (users PRD §4.1). */
export type ApprovalAction = "PRICE_OVERRIDE" | "LINE_DISCOUNT" | "CREDIT_OVERRIDE";

/**
 * The completion body: the cart exactly as validation.py accepts it, and one tender line per
 * method. `unit_price` is sent only for a line whose price the operator overrode — omitting it
 * lets the server charge the catalogue price it holds rather than a snapshot that could be stale
 * by the time the sale lands.
 */
export type CompletionLine = {
  product_id: number;
  qty: string;
  unit_price?: string;
  discount_pct?: string;
  discount_amount?: string;
};

/** One tender line; `change_due` is cash-only (validation.py refuses it on any other method). */
export type CompletionTender = {
  method: TenderMethod;
  amount: string;
  change_due?: string;
};

/**
 * One supervisor approval (users PRD §4.4). The server verifies the username and PIN inside the
 * completion (`users.services.verify_approver`); the till only carries what the approver typed.
 */
export type CompletionApproval = {
  action: ApprovalAction;
  approver: string;
  pin: string;
  reason: string;
};

export type CompletionRequest = {
  cart: { customer: number | null; lines: CompletionLine[] };
  tenders: CompletionTender[];
  /** Only the actions this sale actually performs, and only for a cashier (users PRD §4.2). */
  approvals?: CompletionApproval[];
};

/** One completed line (`SaleLineSerializer`), as the receipt response also carries it. */
export type SaleLine = {
  id: number;
  product_id: number;
  sku: string;
  name: string;
  qty: string;
  unit_price: string;
  discount_pct: string | null;
  discount_amount: string;
  line_total: string;
  tax_category_id: number;
  tax_rate_applied: string;
  unit_cost: string;
};

export type SaleTender = {
  id: number;
  method: string;
  amount: string;
  change_due: string | null;
  at: string;
  cashier_id: number;
};

export type Sale = {
  id: number;
  number: number;
  /** The padded number the screen shows, `000123`. */
  reference: string;
  session_id: number;
  session_reference: string;
  customer_id: number | null;
  cashier_id: number;
  state: string;
  subtotal: string;
  discount_total: string;
  tax_total: string;
  total: string;
  completed_at: string;
  lines: SaleLine[];
  tenders: SaleTender[];
  approvals: unknown[];
};

/** The shared receipt render model (`ReceiptSerializer`, PRD §8.1). */
export type Receipt = {
  number: string;
  at: string;
  session_ref: string;
  cashier: string;
  customer: string | null;
  title: string;
  lines: {
    sku: string;
    name: string;
    qty: string;
    unit_price: string;
    discount: string;
    line_total: string;
  }[];
  subtotal: string;
  tax_included: string;
  discounts: string;
  total: string;
  tenders: { method: string; label: string; amount: string; change_due: string | null }[];
  change_due: string;
  documents: { title: string; total: string }[];
  voided: { at: string; by: string; reason: string } | null;
};

export type CompletionResult = { sale: Sale; receipt: Receipt };

/**
 * `POST /api/sales/complete` — the one write that makes a sale real (PRD §7).
 *
 * The idempotency key is minted by the caller's intent and replayed verbatim on a retry, which is
 * what makes a double submit return the first sale instead of ringing a second one (README §6).
 */
export function completeSale(
  request: CompletionRequest,
  idempotencyKey: string,
): Promise<CompletionResult> {
  return apiFetch<CompletionResult>("/sales/complete", {
    method: "POST",
    body: request,
    idempotencyKey,
  });
}

/** `GET /api/sales/{number}/receipt` — the same payload completion returned (sales spec §6). */
export function fetchReceipt(number: string): Promise<Receipt> {
  return apiFetch<Receipt>(`/sales/${encodeURIComponent(number)}/receipt`);
}

/**
 * `GET /api/sales-manager/sales/{number}/handoff?action=` — the validated hand-off into a reversal
 * mode (sales-manager spec §5.5). `action` is the action the screen is about to take, so a session
 * posted between the list loading and the click answers the till's own `409` instead of a
 * navigation the till would refuse. A `POST` is not used: nothing is written (decision D4).
 */
export type Handoff = {
  action: string | null;
  url: string | null;
  reason: string | null;
};

export function fetchHandoff(number: string, action: "VOID" | "RETURN"): Promise<Handoff> {
  const query = `?action=${encodeURIComponent(action)}`;
  return apiFetch<Handoff>(`/sales-manager/sales/${encodeURIComponent(number)}/handoff${query}`);
}

/** One refund line a void wrote: the method the money left by, and the note a forced cash line carries. */
export type VoidRefund = {
  id: number;
  method: string;
  amount: string;
  note: string | null;
};

/** One reversed quantity: what went back to the shelves, at the cost the sale captured. */
export type VoidLine = {
  id: number;
  sale_line_id: number;
  sku: string;
  name: string;
  qty: string;
  unit_cost: string;
  restock: boolean;
};

/** The reversal document `POST /api/sales/{number}/void` answers with (`ReversalSerializer`). */
export type VoidReversal = {
  id: number;
  kind: string;
  number: number | null;
  reference: string | null;
  original_sale_reference: string;
  session_reference: string;
  reason: string;
  refund_total: string;
  at: string;
  lines: VoidLine[];
  refunds: VoidRefund[];
};

/**
 * `POST /api/sales/{number}/void` — reverse a sale still in the open session (PRD §9).
 *
 * Any signed-in account may void and a reason is required; both are the server's rules. The
 * idempotency key makes a double submit return the first reversal rather than the second
 * `already_voided` (sales spec §4, README §6).
 */
export function voidSale(
  number: string,
  reason: string,
  idempotencyKey: string,
): Promise<VoidReversal> {
  return apiFetch<VoidReversal>(`/sales/${encodeURIComponent(number)}/void`, {
    method: "POST",
    body: { reason },
    idempotencyKey,
  });
}

/** One line of a returnable sale (`ReturnLinePreviewSerializer`, PRD §10.3). */
export type ReturnLinePreview = {
  line_id: number;
  product_id: number;
  sku: string;
  name: string;
  qty_sold: string;
  qty_returned: string;
  qty_remaining: string;
  unit_price: string;
  unit_cost: string;
  /** What is still unreturned on the line, at the price and discount the sale captured. */
  remaining_value: string;
};

/** One line of the server's suggested split (`RefundSuggestionSerializer`, PRD §10.4). */
export type RefundSuggestion = { method: TenderMethod; amount: string };

/**
 * `POST /api/sales/{number}/return/preview` — eligibility, remaining quantities and the suggested
 * refund split (sales spec §5). A POST because it answers a question about a proposed document,
 * not because it writes one: it carries no idempotency key and locks nothing, and `return_sale`
 * re-reads every figure under its own locks.
 */
export type ReturnPreview = {
  sale_id: number;
  /** The padded sale number the screen shows, `000123`. */
  sale_reference: string;
  /** The session the return posts **into** — the current open one, not the sale's (§5). */
  session_id: number;
  session_reference: string;
  lines: ReturnLinePreview[];
  returnable_value: string;
  suggested_refunds: RefundSuggestion[];
};

export function fetchReturnPreview(number: string): Promise<ReturnPreview> {
  return apiFetch<ReturnPreview>(`/sales/${encodeURIComponent(number)}/return/preview`, {
    method: "POST",
  });
}

/**
 * One line of the return body: `qty` is what comes back (0 means the line is not coming back,
 * and every line carries an entry because every line has a quantity field) and `restock` is the
 * Return to stock toggle (sales spec §5 step 2-3; validation.clean_return_lines).
 */
export type ReturnLineSelection = { line_id: number; qty: string; restock: boolean };

/** One refund line: how the money goes back. Mirrors `validation.RefundInput`. */
export type ReturnRefund = { method: TenderMethod; amount: string };

/**
 * The return body. `refunds` is **omitted** to accept the server's suggested split, and an empty
 * list means "no refund at all" (sales spec §5 step 4). The screen omits it while the operator has
 * not re-allocated, so the authoritative split is always the server's (frontend.md §5).
 */
export type ReturnRequest = {
  lines: ReturnLineSelection[];
  refunds?: ReturnRefund[];
  reason: string;
};

/** The posted `RET-` document (`ReversalSerializer` with the return's number and reference). */
export type ReturnReversal = {
  id: number;
  kind: string;
  number: number;
  /** `RET-000045` — a return always carries a number (spec §2). */
  reference: string;
  original_sale_id: number;
  original_sale_reference: string;
  session_id: number;
  session_reference: string;
  reason: string;
  actor_id: number;
  approver_id: number | null;
  refund_total: string;
  at: string;
  lines: VoidLine[];
  refunds: VoidRefund[];
};

/**
 * `POST /api/sales/{number}/return` — post a `RET-` document into the current session (PRD §10).
 *
 * Manager/admin only, a reason is required, and the key makes a double submit return the first
 * document rather than a second return of the same units (sales spec §5, README §6).
 */
export function postReturn(
  number: string,
  request: ReturnRequest,
  idempotencyKey: string,
): Promise<ReturnReversal> {
  return apiFetch<ReturnReversal>(`/sales/${encodeURIComponent(number)}/return`, {
    method: "POST",
    body: request,
    idempotencyKey,
  });
}
