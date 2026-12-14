/**
 * The catalogue's network contract (inventory spec §7-§8, PRD §1), written once for the screens
 * and their tests.
 *
 * Every shape is what `inventory.serializers` emits: money is a 2dp **string**, quantities are 3dp
 * strings, and `apiFetch` is the only transport (frontend.md §4). Nothing here computes a figure —
 * the stock level, the stock on hand, the FIFO value and the ledger's rows are the server's
 * answers (frontend.md §5).
 *
 * `tax_category` is in the payload because the backend owns it (PRD §1.2), and it is deliberately
 * **not** in `ProductDraft`: v1 has no user-facing tax controls, so the product form never sends
 * one and a create defaults to the seeded band on the server.
 */

import { apiFetch, ApiError } from "../api/client";

/** The shared §6 page shape of every catalogue list. */
export type Page<T> = {
  count: number;
  page: number;
  page_size: number;
  pages: number;
  results: T[];
};

/** `STOCKED` tracks quantity and FIFO layers; `NON_STOCK` does neither (PRD §1.1). */
export type ProductKind = "STOCKED" | "NON_STOCK";

/** A product's stock level as the service decided it; `NA` is archived or non-stock (PRD §1.7). */
export type StockStatus = "OUT" | "LOW" | "OK" | "NA";

/** The level states the `stock=` filter accepts — `NA` is a reading, not a filter (§7). */
export type StockLevel = "out" | "low" | "ok";

/** One catalogue row, exactly as `ProductSerializer` writes it (PRD §1.2, §1.7). */
export type Product = {
  id: number;
  /** The immutable code: `bvr-0042`, minted once from the category's letters (PRD §1.5). */
  sku: string;
  name: string;
  kind: ProductKind;
  /** A non-stock product sold at cost — the token/service fee case (PRD §1.1, §7). */
  is_pass_through: boolean;
  category: { id: number; name: string } | null;
  /** The default supplier's id; `null` when none is set. */
  supplier: number | null;
  /** The backend reference, read-only here: v1 has no tax controls in the product form (§1.2). */
  tax_category: number;
  cost_price: string | null;
  retail_price: string | null;
  min_stock_level: string | null;
  on_hand_qty: string;
  is_active: boolean;
  status: "ACTIVE" | "ARCHIVED";
  /** The server's own level, so the status column and the `stock=` filter cannot disagree. */
  stock_status: StockStatus;
  /** Deprecated: the older boolean spells `LOW` only; read `stock_status` instead. */
  is_low_stock: boolean;
  /** The optimistic-locking token a PATCH must echo back (§7). */
  version: number;
};

/** The filters `/api/products` takes; absent means "all" (spec §7, PRD §1.7). */
export type ProductRequest = {
  search?: string;
  category?: number;
  supplier?: number;
  kind?: ProductKind;
  /** `active` | `archived` | `all`; the server defaults to active. */
  status?: string;
  /** The stock level the Status column states; absent means every level (PRD §1.7). */
  stock?: StockLevel;
  /** The dashboard's low-stock deep link: the same list query, not a second list (PRD §1.7). */
  low_stock?: boolean;
  page?: number;
  page_size?: number;
};

/** `GET /api/products` — the catalogue page (PRD §1.7). */
export function fetchProducts(request: ProductRequest): Promise<Page<Product>> {
  return apiFetch<Page<Product>>(`/products${queryString(request)}`);
}

/** `GET /api/products/{id}` — one product, the detail screen's read (§7). */
export function fetchProduct(id: number): Promise<Product> {
  return apiFetch<Product>(`/products/${id}`);
}

/**
 * `GET /api/products/search?search=` — the receive screen's capped server search (PRD §2.6, §7).
 *
 * The server owns the PRD's rules: two characters minimum, at most 15 active hits, name order,
 * archived excluded. The screen renders what it is given and never widens the list.
 */
export function searchProducts(term: string): Promise<Product[]> {
  return apiFetch<Product[]>(`/products/search?search=${encodeURIComponent(term)}`);
}

/** The default margin's suggestion for a cost: a prefill hint, never stored (PRD §2.6, spec §4). */
export type RetailPrefill = { cost: string; retail_price: string };

/**
 * `GET /api/products/retail-prefill?cost=` — the "Suggested: $x" hint beside a retail input.
 *
 * The multiplication happens on the server, at the money boundary; the browser shows the number
 * and never applies a margin itself (frontend.md §5).
 */
export function fetchRetailPrefill(cost: string): Promise<RetailPrefill> {
  return apiFetch<RetailPrefill>(`/products/retail-prefill?cost=${encodeURIComponent(cost)}`);
}

/**
 * The writable half of a product, as the form holds it: strings, exactly what was typed.
 *
 * `version` is added by the edit call, and `tax_category` is absent on purpose — the form has no
 * such control (PRD §1.2), so the server keeps the band a create defaulted to.
 */
export type ProductDraft = {
  name: string;
  kind: ProductKind;
  is_pass_through: boolean;
  category: number | null;
  supplier: number | null;
  cost_price: string;
  retail_price: string;
  min_stock_level: string;
};

/** `POST /api/products` — create, keyed so a double submit writes one row (spec §4, §7). */
export function createProduct(
  draft: ProductDraft,
  idempotencyKey: string,
): Promise<Product> {
  return apiFetch<Product>("/products", {
    method: "POST",
    body: draft,
    idempotencyKey,
  });
}

/** `PATCH /api/products/{id}` — edit under optimistic locking; a stale version is `409` (§7). */
export function updateProduct(
  id: number,
  draft: ProductDraft,
  version: number,
): Promise<Product> {
  return apiFetch<Product>(`/products/${id}`, {
    method: "PATCH",
    body: { ...draft, version },
  });
}

/** `POST /api/products/{id}/archive` — `reason` is required by the server (§7, PRD §1.4). */
export function archiveProduct(
  id: number,
  reason: string,
  idempotencyKey: string,
): Promise<Product> {
  return apiFetch<Product>(`/products/${id}/archive`, {
    method: "POST",
    body: { reason },
    idempotencyKey,
  });
}

/** `POST /api/products/{id}/restore` — the mirror; `reason` is required too (§7). */
export function restoreProduct(
  id: number,
  reason: string,
  idempotencyKey: string,
): Promise<Product> {
  return apiFetch<Product>(`/products/${id}/restore`, {
    method: "POST",
    body: { reason },
    idempotencyKey,
  });
}

/** One FIFO layer behind a ledger document, as the expansion lists it (spec §7). */
export type MovementLine = {
  id: number;
  at: string;
  qty_delta: string;
  unit_cost: string | null;
  on_hand_after: string;
};

/**
 * One ledger line: why stock moved, by how much and by whom (PRD §3.4).
 *
 * The ledger is written per FIFO layer and read per document, so this row is a source document:
 * `qty_delta` is its summed change (a sale over four layers reads `-4`), `on_hand_after` the
 * quantity its last layer left behind, and `unit_cost` is `null` when its layers disagree — the
 * screen prints "mixed" rather than averaging. `movements` carries the layers themselves, oldest
 * first, for the row's expansion.
 */
export type Movement = {
  at: string;
  qty_delta: string;
  source_type: string;
  source_id: number | null;
  unit_cost: string | null;
  on_hand_after: string;
  operator_id: number;
  operator_name: string;
  note: string | null;
  movements: MovementLine[];
};

/**
 * `GET /api/products/{id}/movements` — the product's ledger, newest document first (§7).
 *
 * A page counts documents, not layers: a sale that drew on four layers is one row on one page.
 */
export function fetchMovements(id: number, page: number): Promise<Page<Movement>> {
  return apiFetch<Page<Movement>>(`/products/${id}/movements?page=${page}`);
}

/** One row of the FIFO valuation report: what a product still holds and what it is worth (§13). */
export type ValuationRow = {
  product_id: number;
  sku: string;
  qty: string;
  value: string;
};

/** The valuation report carries its total beside the rows; `totals.value` is the shop's or one's. */
export type ValuationPage = Page<ValuationRow> & { totals: { value: string } };

/**
 * `GET /api/inventory/valuation?product=` — the product page's FIFO value (§7, PRD §13).
 *
 * Narrowed to one product so the card reads that product's remaining value, not the first page
 * of the shop's report. The server computes the row and the total; the client sums nothing.
 */
export function fetchValuation(productId: number): Promise<ValuationPage> {
  return apiFetch<ValuationPage>(`/inventory/valuation?product=${productId}`);
}

/** One category: the name a product selects and its archived state (PRD §1.6). */
export type Category = { id: number; name: string; is_archived: boolean };

/**
 * `GET /api/categories` — the management list (all categories) or a form's selector (`active`).
 *
 * §7 defines no restore route, so the panel must see archived rows; a selector passes
 * `status=active` because an archived category cannot take a new product.
 */
export function fetchCategories(status: "active" | "all" = "all"): Promise<Page<Category>> {
  return apiFetch<Page<Category>>(`/categories?status=${status}&page_size=100`);
}

/** `POST /api/categories` — a create, keyed so a double submit writes one row (§7). */
export function createCategory(name: string, idempotencyKey: string): Promise<Category> {
  return apiFetch<Category>("/categories", {
    method: "POST",
    body: { name },
    idempotencyKey,
  });
}

/** The id and name a category selector submits and shows — and what a duplicate names (§8). */
export type CategoryOption = { id: number; name: string };

/**
 * The existing category a `409 category_exists` names, or `null`.
 *
 * The refusal carries the row in `error.fields.existing` because **Use this category** selects
 * it without a second request (spec §8, §9). Like `duplicateSupplier`, this is the one documented
 * object inside `fields`; the cast reads that exception and nothing else may put one there.
 */
export function duplicateCategory(error: unknown): CategoryOption | null {
  if (!(error instanceof ApiError) || error.code !== "category_exists" || !error.fields) {
    return null;
  }
  const existing = (error.fields as unknown as { existing?: Partial<CategoryOption> }).existing;
  if (existing && typeof existing.id === "number" && typeof existing.name === "string") {
    return { id: existing.id, name: existing.name };
  }
  return null;
}

/** `PATCH /api/categories/{id}` — rename; an existing SKU keeps the letters it was minted with. */
export function renameCategory(id: number, name: string): Promise<Category> {
  return apiFetch<Category>(`/categories/${id}`, {
    method: "PATCH",
    body: { name },
  });
}

/** `POST /api/categories/{id}/archive` — archive only; §7 defines no restore route. */
export function archiveCategory(id: number, idempotencyKey: string): Promise<Category> {
  return apiFetch<Category>(`/categories/${id}/archive`, {
    method: "POST",
    idempotencyKey,
  });
}

/** One supplier a selector can offer: the id a product stores and the name it shows. */
export type SupplierOption = { id: number; name: string };

/** One supplier as `/api/suppliers` lists it, enough to name an archived row the picker hides. */
export type SupplierRow = {
  id: number;
  name: string;
  is_active: boolean;
  status: "ACTIVE" | "ARCHIVED";
};

/**
 * `GET /api/suppliers?status=active` — the product form's and the filter bar's selector options.
 *
 * The same read for every role: a cashier may list suppliers (suppliers spec §6), so the filter
 * bar needs no role branch and no endpoint a cashier would be refused.
 */
export function fetchSuppliers(status: "active" | "all" = "active"): Promise<Page<SupplierRow>> {
  return apiFetch<Page<SupplierRow>>(`/suppliers?status=${status}&page_size=100`);
}

/** `GET /api/suppliers/{id}` — the name of a product's stored supplier, for every role. */
export function fetchSupplier(id: number): Promise<SupplierRow> {
  return apiFetch<SupplierRow>(`/suppliers/${id}`);
}

/**
 * The query string a request makes: absent filters are absent, not empty.
 *
 * The server treats an omitted filter as "all"; sending `search=` or `kind=` would be a different
 * request for the parameters that validate their value when present. `false` is omitted too, so a
 * cleared low-stock filter is a bare catalogue read.
 */
export function queryString(request: ProductRequest): string {
  const params = new URLSearchParams();
  const pairs: [string, string | number | boolean | undefined][] = [
    ["search", request.search],
    ["category", request.category],
    ["supplier", request.supplier],
    ["kind", request.kind],
    ["status", request.status],
    ["stock", request.stock],
    ["low_stock", request.low_stock === true ? "true" : undefined],
    ["page", request.page === 1 ? undefined : request.page],
    ["page_size", request.page_size],
  ];
  for (const [name, value] of pairs) {
    if (value === undefined || value === "") {
      continue;
    }
    params.set(name, String(value));
  }
  const text = params.toString();
  return text === "" ? "" : `?${text}`;
}
