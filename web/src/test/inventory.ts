/**
 * Fixtures for the catalogue's tests, shaped exactly as `inventory.serializers` emits them.
 *
 * Money is a 2dp string and quantities are 3dp strings, timestamps carry the shop offset
 * (frontend.md §9). A fixture that used a number or a Date would hide the very bug the screen's
 * tests exist to catch.
 */

import type {
  Category,
  Movement,
  MovementLine,
  Page,
  Product,
  SupplierRow,
  ValuationPage,
} from "../inventory/api";

export function product(overrides: Partial<Product> = {}): Product {
  return {
    id: 42,
    sku: "bvr-0042",
    name: "BOTTLED WATER",
    kind: "STOCKED",
    is_pass_through: false,
    category: { id: 1, name: "BEVERAGES" },
    supplier: 4,
    tax_category: 1,
    cost_price: "1.20",
    retail_price: "2.00",
    min_stock_level: "6.000",
    on_hand_qty: "24.000",
    is_active: true,
    status: "ACTIVE",
    stock_status: "OK",
    is_low_stock: false,
    version: 3,
    ...overrides,
  };
}

/** A stocked row with plenty on hand. */
export const STOCKED = product();

/** A stocked row at or below its minimum: the server reads `LOW` (PRD §1.7). */
export const LOW = product({
  id: 43,
  sku: "sna-0043",
  name: "SALTED CRACKERS",
  category: { id: 2, name: "SNACKS" },
  cost_price: "2.00",
  retail_price: "3.50",
  min_stock_level: "5.000",
  on_hand_qty: "2.000",
  stock_status: "LOW",
  is_low_stock: true,
  version: 1,
});

/** A stocked row at zero with a minimum: `OUT`, and never also "low" (PRD §1.7). */
export const OUT = product({
  id: 49,
  sku: "oil-0049",
  name: "COOKING OIL",
  category: { id: 1, name: "GROCERY" },
  cost_price: "4.00",
  retail_price: "6.00",
  min_stock_level: "4.000",
  on_hand_qty: "0.000",
  stock_status: "OUT",
  is_low_stock: false,
  version: 6,
});

/** A service: no quantity, no layers, no minimum — and therefore no stock level (PRD §1.1). */
export const NON_STOCK = product({
  id: 44,
  sku: "gen-0044",
  name: "DELIVERY SERVICE",
  kind: "NON_STOCK",
  category: null,
  supplier: null,
  cost_price: "0.00",
  retail_price: "5.00",
  min_stock_level: null,
  on_hand_qty: "0.000",
  stock_status: "NA",
  is_low_stock: false,
  version: 2,
});

/** A pass-through token: non-stock, price = cost (PRD §1.1, §7). */
export const PASS_THROUGH = product({
  id: 45,
  sku: "tok-0045",
  name: "PHONE TOPUP $10",
  kind: "NON_STOCK",
  is_pass_through: true,
  category: { id: 3, name: "TOKENS" },
  supplier: null,
  cost_price: "10.00",
  retail_price: "10.00",
  min_stock_level: null,
  on_hand_qty: "0.000",
  stock_status: "NA",
  is_low_stock: false,
  version: 4,
});

/** An archived stocked row: no stock level, whatever its quantity (PRD §1.7). */
export const ARCHIVED = product({
  id: 46,
  sku: "bak-0046",
  name: "OLD STOCK",
  is_active: false,
  status: "ARCHIVED",
  stock_status: "NA",
  version: 9,
});

export function page<T>(rows: T[], overrides: Partial<Page<T>> = {}): Page<T> {
  const count = overrides.count ?? rows.length;
  const pageSize = overrides.page_size ?? 25;
  return {
    count,
    page: overrides.page ?? 1,
    page_size: pageSize,
    pages: overrides.pages ?? Math.max(Math.ceil(count / pageSize), 1),
    results: rows,
  };
}

/** One page with every kind of row, so a single render exercises the whole table. */
export const PRODUCT_PAGE = page([STOCKED, LOW, OUT, NON_STOCK, PASS_THROUGH]);

export const CATEGORIES: Category[] = [
  { id: 1, name: "BEVERAGES", is_archived: false },
  { id: 2, name: "SNACKS", is_archived: false },
  { id: 3, name: "TOKENS", is_archived: false },
  { id: 7, name: "RETIRED RANGE", is_archived: true },
];

export const CATEGORY_PAGE = page(CATEGORIES, { page_size: 100 });

export const SUPPLIERS: SupplierRow[] = [
  { id: 4, name: "ACME SUPPLY", is_active: true, status: "ACTIVE" },
  { id: 5, name: "ISLAND IMPORTS", is_active: true, status: "ACTIVE" },
];

export const SUPPLIER_PAGE = page(SUPPLIERS, { page_size: 100 });

/** One FIFO layer behind a ledger document: the row the expansion lists (PRD §3.4). */
export function movementLine(overrides: Partial<MovementLine> = {}): MovementLine {
  return {
    id: 901,
    at: "2026-12-12T14:32:00+11:00",
    qty_delta: "10.000",
    unit_cost: "1.20",
    on_hand_after: "24.000",
    ...overrides,
  };
}

/**
 * One ledger document, as the server folds it: the summed change, the latest layer's on-hand and
 * the layers themselves nested oldest first (PRD §3.4). `unit_cost` is the shared cost, or `null`
 * when the layers disagree — the screen prints "mixed".
 */
export function movement(overrides: Partial<Movement> = {}): Movement {
  return {
    at: "2026-12-12T14:32:00+11:00",
    qty_delta: "10.000",
    source_type: "RECEIVE",
    source_id: 12,
    unit_cost: "1.20",
    on_hand_after: "24.000",
    operator_id: 2,
    operator_name: "Mary Manager",
    note: null,
    movements: [movementLine()],
    ...overrides,
  };
}

/** Page 1 of a two-page ledger: the newest document first, as the server orders it. */
export const MOVEMENT_PAGE = page(
  [
    movement(),
    movement({
      at: "2026-12-11T09:05:00+11:00",
      qty_delta: "-2.000",
      source_type: "SALE",
      source_id: 88,
      on_hand_after: "14.000",
      operator_id: 3,
      operator_name: "Carl Cashier",
      note: "SALE 000123",
      movements: [
        movementLine({
          id: 900,
          at: "2026-12-11T09:05:00+11:00",
          qty_delta: "-2.000",
          on_hand_after: "14.000",
        }),
      ],
    }),
  ],
  { count: 12, pages: 2, page_size: 10 },
);

export const VALUATION: ValuationPage = {
  count: 1,
  page: 1,
  page_size: 25,
  pages: 1,
  totals: { value: "28.80" },
  results: [{ product_id: 42, sku: "bvr-0042", qty: "24.000", value: "28.80" }],
};

export const VALUATION_EMPTY: ValuationPage = {
  count: 0,
  page: 1,
  page_size: 25,
  pages: 0,
  totals: { value: "0.00" },
  results: [],
};
