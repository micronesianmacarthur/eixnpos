/**
 * Fixtures for the suppliers screens' tests, shaped exactly as `suppliers.serializers` emits them.
 *
 * Timestamps carry an offset, the three inventory figures are the API's (never derived here), and
 * an archived supplier's `display_name` already carries the "(archived)" suffix — the server's
 * rendering, which the screen must not rebuild.
 */

import type { Page } from "../api/page";
import type {
  ReceivingSummary,
  SupplierAuditEntry,
  SupplierDetail,
  SupplierProduct,
  SupplierRow,
} from "../suppliers/api";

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

/** An active supplier with products and a last delivery — the common row. */
export const ACME: SupplierRow = {
  id: 4,
  name: "ACME SUPPLY",
  display_name: "ACME SUPPLY",
  contact_person: "JANE DOE",
  phone: "555-0100",
  is_active: true,
  status: "ACTIVE",
  version: 3,
  active_product_count: 12,
  last_receiving_at: "2026-12-10T09:00:00+11:00",
};

/** An archived supplier whose contact details were never entered. */
export const ISLAND: SupplierRow = {
  id: 5,
  name: "ISLAND IMPORTS",
  display_name: "ISLAND IMPORTS (archived)",
  contact_person: null,
  phone: null,
  is_active: false,
  status: "ARCHIVED",
  version: 1,
  active_product_count: 0,
  last_receiving_at: null,
};

export const SUPPLIER_PAGE = page([ACME, ISLAND]);

/** One posted delivery as the supplier panel's history prints it. */
export const RECEIVING: ReceivingSummary = {
  id: 71,
  at: "2026-12-10T09:00:00+11:00",
  supplier_id: 4,
  supplier_name: "ACME SUPPLY",
  supplier_ref: "INV-77",
  operator_id: 2,
  operator_name: "Mary Manager",
  line_count: 2,
  total_cost: "240.00",
};

/** One product defaulting to the supplier, as PRD §4.2 card 2 lists it. */
export const SUPPLIED_PRODUCT: SupplierProduct = {
  id: 17,
  sku: "acme-0001",
  name: "OIL 5L",
  on_hand_qty: "4.500",
};

/**
 * The card's rows: twelve, because `ACME.active_product_count` says twelve and the API keeps the
 * count and the list on one predicate — a fixture where the two disagree would prove nothing.
 */
export const SUPPLIED_PRODUCTS: SupplierProduct[] = Array.from({ length: 12 }, (_value, index) => ({
  ...SUPPLIED_PRODUCT,
  id: 17 + index,
  sku: `acme-${String(index + 1).padStart(4, "0")}`,
  name: index === 0 ? SUPPLIED_PRODUCT.name : `PRODUCT ${index + 1}`,
  on_hand_qty: index === 0 ? SUPPLIED_PRODUCT.on_hand_qty : "0.000",
}));

/** The full record the detail page and the edit form read. */
export function supplierDetail(overrides: Partial<SupplierDetail> = {}): SupplierDetail {
  return {
    ...ACME,
    email: "ORDERS@ACME.EXAMPLE",
    address: "12 DOCK ROAD",
    notes: "DELIVERS TUESDAYS",
    created_at: "2026-11-01T08:00:00+11:00",
    updated_at: "2026-12-10T09:05:00+11:00",
    products: SUPPLIED_PRODUCTS,
    recent_receivings: [RECEIVING],
    ...overrides,
  };
}

export const ACME_DETAIL = supplierDetail();
export const ISLAND_DETAIL = supplierDetail({
  ...ISLAND,
  display_name: "ISLAND IMPORTS (archived)",
  email: null,
  address: null,
  notes: null,
  active_product_count: 0,
  last_receiving_at: null,
  products: [],
  recent_receivings: [],
});

export const AUDIT: SupplierAuditEntry = {
  id: 901,
  at: "2026-12-10T09:05:00+11:00",
  actor: { id: 2, display_name: "Mary Manager" },
  action: "updated",
  field: "phone",
  old_value: "555-0199",
  new_value: "555-0100",
  reason: null,
  source: null,
};

export const AUDIT_PAGE = page([AUDIT]);
