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

/**
 * The completion body: the cart exactly as validation.py accepts it, and one tender line per
 * method. `unit_price` is deliberately absent — the till has not overridden a price in this
 * flow, and omitting it lets the server charge the catalogue price it holds rather than a
 * snapshot that could be stale by the time the sale lands.
 */
export type CompletionLine = {
  product_id: number;
  qty: string;
  discount_pct?: string;
  discount_amount?: string;
};

export type CompletionTender = {
  method: "CASH";
  amount: string;
  change_due?: string;
};

export type CompletionRequest = {
  cart: { customer: number | null; lines: CompletionLine[] };
  tenders: CompletionTender[];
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
