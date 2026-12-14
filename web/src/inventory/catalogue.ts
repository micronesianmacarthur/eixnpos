/**
 * The catalogue's pure rules: the URL filters, the form's string validation and the role gate
 * (inventory PRD §1, spec §7-§8; frontend.md §4-§7).
 *
 * A screen renders; this module decides what the URL means and what the server will be asked.
 * Keeping the filter mapping here is what makes "the dashboard's low-stock link is the same list
 * query" a fact: `/inventory?low_stock=1` and the filter control both go through `readFilters` →
 * `toRequest`, and there is no second list anywhere.
 */

import { isMoneyString, parseMoney } from "../money/money";
import { isQuantityString, toQuantitySubmission } from "../quantity/quantity";
import type { Product, ProductDraft, ProductKind, ProductRequest, StockLevel } from "./api";

/** The filters the list reads off the URL; every value is a string, as the URL holds it. */
export type ProductFilters = {
  search: string;
  category: string;
  supplier: string;
  kind: "" | ProductKind;
  /** Empty is the server's active view; `archived` and `all` are the other two (PRD §1.7). */
  status: "" | "archived" | "all";
  /** The stock level the Status column states; empty is every level (PRD §1.7). */
  stock: "" | StockLevel;
  /**
   * The older `/inventory?low_stock=1` alias the dashboard links with — the server answers it as
   * low plus out. It is a filter of its own here only so the URL's meaning survives the round trip.
   */
  lowStock: boolean;
  page: number;
};

/** The filter keys the screen writes, so `withFilter` cannot invent a parameter. */
export type ProductFilterKey =
  | "search"
  | "category"
  | "supplier"
  | "kind"
  | "status"
  | "stock"
  | "low_stock"
  | "page";

/** The truthy spellings the API's boolean filter accepts (`true`, `1`, `yes`), case-insensitively. */
export function isTruthyFlag(raw: string | null): boolean {
  if (raw === null) {
    return false;
  }
  return ["true", "1", "yes"].includes(raw.trim().toLowerCase());
}

/**
 * The position/selection normalisation for the stock level: the three states the server filters by.
 * Anything else (including the alias, which has its own key) reads as "every level".
 */
function stockLevel(raw: string | null): "" | StockLevel {
  const value = (raw ?? "").trim().toLowerCase();
  return value === "out" || value === "low" || value === "ok" ? value : "";
}

/**
 * The URL's filters, normalised.
 *
 * A value the server does not accept is treated as absent rather than forwarded: a hand-edited
 * bookmark must render a screen, not a `400` for a parameter nobody can see. The page is 1-based
 * and falls back to 1, `stock` keeps only the three levels, and `low_stock` accepts every spelling
 * the server's own alias accepts.
 */
export function readFilters(params: URLSearchParams): ProductFilters {
  const kind = (params.get("kind") ?? "").trim().toUpperCase();
  const status = (params.get("status") ?? "").trim().toLowerCase();
  const page = Number.parseInt((params.get("page") ?? "1").trim(), 10);
  return {
    search: (params.get("search") ?? "").trim(),
    category: (params.get("category") ?? "").trim(),
    supplier: (params.get("supplier") ?? "").trim(),
    kind: kind === "STOCKED" || kind === "NON_STOCK" ? kind : "",
    status: status === "archived" || status === "all" ? status : "",
    stock: stockLevel(params.get("stock")),
    lowStock: isTruthyFlag(params.get("low_stock")),
    page: Number.isFinite(page) && page > 0 ? page : 1,
  };
}

function wholeNumber(raw: string): number | undefined {
  const parsed = Number.parseInt(raw, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined;
}

/** The request the filters make: the server's own parameter names, defaults omitted (§7). */
export function toRequest(filters: ProductFilters): ProductRequest {
  return {
    search: filters.search === "" ? undefined : filters.search,
    category: wholeNumber(filters.category),
    supplier: wholeNumber(filters.supplier),
    kind: filters.kind === "" ? undefined : filters.kind,
    status: filters.status === "" ? undefined : filters.status,
    stock: filters.stock === "" ? undefined : filters.stock,
    low_stock: filters.lowStock ? true : undefined,
    page: filters.page,
  };
}

/** The URL after one filter changed — and, for anything but the pager, always back to page 1. */
export function withFilter(
  params: URLSearchParams,
  key: ProductFilterKey,
  value: string | null,
): URLSearchParams {
  const next = new URLSearchParams(params);
  if (value === null || value === "") {
    next.delete(key);
  } else {
    next.set(key, value);
  }
  if (key !== "page") {
    next.delete("page");
  }
  return next;
}

/** True when anything but the page is narrowing the list — decides the empty state's wording. */
export function hasFilters(filters: ProductFilters): boolean {
  return (
    filters.search !== "" ||
    filters.category !== "" ||
    filters.supplier !== "" ||
    filters.kind !== "" ||
    filters.status !== "" ||
    filters.stock !== "" ||
    filters.lowStock
  );
}

/**
 * The stock level select's value for the URL. The alias has no option of its own, so a
 * `/inventory?low_stock=1` link reads as `"low_out"` — the select shows "Low or out" and keeps the
 * filter instead of silently dropping it (PRD §1.7).
 */
export const LOW_OR_OUT = "low_out";

export function stockSelectValue(filters: ProductFilters): string {
  if (filters.stock !== "") {
    return filters.stock;
  }
  return filters.lowStock ? LOW_OR_OUT : "";
}

/**
 * The URL after the stock level changed: the one alias is dropped whenever the operator picks a
 * level, and picking "Low or out" writes the alias back rather than a `stock=` value the server
 * does not know. Page 1, like every other filter.
 */
export function withStockLevel(params: URLSearchParams, value: string): URLSearchParams {
  const next = new URLSearchParams(params);
  next.delete("page");
  next.delete("stock");
  next.delete("low_stock");
  if (value === LOW_OR_OUT) {
    next.set("low_stock", "true");
  } else if (value !== "") {
    next.set("stock", value);
  }
  return next;
}

/** The footer's row and page position, from the server's count. */
export function pagePosition(
  page: number,
  pageSize: number,
  count: number,
): { rows: string; pages: string } {
  if (count === 0) {
    return { rows: "No rows", pages: "Page 0 of 0" };
  }
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(page * pageSize, count);
  const pages = Math.max(Math.ceil(count / pageSize), 1);
  return {
    rows: first === last ? `Row ${first} of ${count}` : `Rows ${first}–${last} of ${count}`,
    pages: `Page ${Math.min(page, pages)} of ${pages}`,
  };
}

/** Catalogue writes are Manager/Admin only (PRD "Users and permissions"). */
export function canWrite(role: string | undefined): boolean {
  return role === "MANAGER" || role === "ADMIN";
}

/** The empty form: a new product is stocked until the operator says otherwise. */
export function emptyDraft(): ProductDraft {
  return {
    name: "",
    kind: "STOCKED",
    is_pass_through: false,
    category: null,
    supplier: null,
    cost_price: "",
    retail_price: "",
    min_stock_level: "",
  };
}

/** The form's starting values for an existing row: `null` amounts become empty inputs. */
export function draftFrom(product: Product): ProductDraft {
  return {
    name: product.name,
    kind: product.kind,
    is_pass_through: product.is_pass_through,
    category: product.category?.id ?? null,
    supplier: product.supplier,
    cost_price: product.cost_price ?? "",
    retail_price: product.retail_price ?? "",
    min_stock_level: product.kind === "STOCKED" ? (product.min_stock_level ?? "") : "",
  };
}

/**
 * The form's field errors, keyed by the API's own names so a client error and a `422` bind to the
 * same inputs. Validation is additive — the server re-checks everything (PRD §2.8) — but it keeps
 * an obviously malformed amount from becoming a round trip.
 */
export function validateDraft(draft: ProductDraft): Record<string, string> {
  const errors: Record<string, string> = {};
  if (draft.name.trim() === "") {
    errors.name = "Name is required.";
  }
  const costError = moneyError(draft.cost_price);
  if (costError) {
    errors.cost_price = costError;
  }
  const retailError = moneyError(draft.retail_price);
  if (retailError) {
    errors.retail_price = retailError;
  }
  const minError = quantityError(draft.min_stock_level);
  if (minError) {
    errors.min_stock_level = minError;
  }
  if (draft.is_pass_through && draft.kind !== "NON_STOCK") {
    errors.is_pass_through = "A pass-through product is non-stock.";
  }
  return errors;
}

/** An optional money input: blank is allowed (a draft product may have no price yet). */
export function moneyError(value: string): string | null {
  const text = value.trim();
  if (text === "") {
    return null;
  }
  return isMoneyString(text) ? null : "Enter an amount like 12.50.";
}

/** An optional 3dp quantity: blank is allowed; a negative minimum is not a stock level. */
export function quantityError(value: string): string | null {
  const text = value.trim();
  if (text === "") {
    return null;
  }
  if (!isQuantityString(text) || text.startsWith("-")) {
    return "Enter a quantity with up to three decimals.";
  }
  return null;
}

/**
 * What the API receives: money normalised to its 2dp boundary, quantity to 3dp, and a pass-through
 * token's retail forced to its cost — the PRD's zero margin, held by the form the one place the
 * operator can type both (PRD §1.1, §7). `tax_category` is never sent (PRD §1.2).
 */
export function draftToPayload(draft: ProductDraft): ProductDraft {
  const cost = draft.cost_price.trim() === "" ? "" : parseMoney(draft.cost_price).toFixed(2);
  const typedRetail =
    draft.retail_price.trim() === "" ? "" : parseMoney(draft.retail_price).toFixed(2);
  const retail = draft.is_pass_through ? cost : typedRetail;
  const minimum =
    draft.kind === "STOCKED" && draft.min_stock_level.trim() !== ""
      ? toQuantitySubmission(draft.min_stock_level)
      : "";
  return {
    name: draft.name.trim(),
    kind: draft.kind,
    is_pass_through: draft.kind === "NON_STOCK" ? draft.is_pass_through : false,
    category: draft.category,
    supplier: draft.supplier,
    cost_price: cost,
    retail_price: retail,
    min_stock_level: minimum,
  };
}

/** The kind filter's options, in the PRD's words (PRD §1.1). */
export const KIND_OPTIONS = [
  { value: "", label: "Any kind" },
  { value: "STOCKED", label: "Stocked" },
  { value: "NON_STOCK", label: "Non-stock" },
] as const;

/** The status filter: the server's default is active, so that option writes no parameter. */
export const STATUS_OPTIONS = [
  { value: "", label: "Active" },
  { value: "archived", label: "Archived" },
  { value: "all", label: "All" },
] as const;

/** The stock-level filter: the level the Status column states, spelled as the server takes it. */
export const STOCK_LEVEL_OPTIONS = [
  { value: "", label: "All" },
  { value: "out", label: "Out" },
  { value: "low", label: "Low" },
  { value: "ok", label: "OK" },
] as const;

/** What the ten columns say about a row whose kind tracks no stock (PRD §1.1, §1.2). */
export function showsStock(product: Product): boolean {
  return product.kind === "STOCKED";
}
