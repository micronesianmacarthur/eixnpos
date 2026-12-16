/**
 * The suppliers screens' rules, separated from their rendering (suppliers PRD §1, §4, §5, §6;
 * spec §2, §4, §6).
 *
 * Everything here is a pure function of URL state, the server's payloads and the caller's role:
 * the status filter's vocabulary, the search/filter mapping, the form's draft and its client-side
 * checks, the status badge and the archive warning's sentence. No function derives one of the
 * three inventory figures — the count, the last receiving date and the receiving rows arrive from
 * the API and are printed as they arrive (frontend.md §5).
 */

import type { SupplierDetail, SupplierDraft, SupplierRequest } from "./api";

/** The status filter's three values; the server defaults to the active view (PRD §4.1). */
export const STATUS_OPTIONS: readonly {
  value: "" | "active" | "archived" | "all";
  label: string;
}[] = [
  { value: "active", label: "Active" },
  { value: "archived", label: "Archived" },
  { value: "all", label: "All" },
];

/** The list's URL keys: one spelling for a bookmark and for the request (spec §6). */
export type SupplierFilterKey = "search" | "status" | "page";

/** The trade roles that may write a supplier (PRD "Users and permissions"). */
export function canWrite(role: string | undefined): boolean {
  return role === "MANAGER" || role === "ADMIN";
}

export type ListFilters = {
  search: string;
  status: "active" | "archived" | "all";
  page: number;
};

/** The URL's filters, normalised against the server's own status vocabulary. */
export function readFilters(params: URLSearchParams): ListFilters {
  const status = (params.get("status") ?? "active").trim().toLowerCase();
  const page = Number.parseInt((params.get("page") ?? "1").trim(), 10);
  return {
    search: (params.get("search") ?? "").trim(),
    status: status === "archived" || status === "all" ? status : "active",
    page: Number.isFinite(page) && page > 0 ? page : 1,
  };
}

/** The request the filters make: the server's parameter names, defaults explicit where useful. */
export function toListQuery(filters: ListFilters): SupplierRequest {
  return {
    search: filters.search === "" ? undefined : filters.search,
    status: filters.status,
    page: filters.page,
    page_size: 25,
  };
}

/** Set or clear one filter, resetting the page whenever it is not the page itself. */
export function withFilter(
  params: URLSearchParams,
  key: SupplierFilterKey,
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

/** One status badge: text always carries the signal, colour never alone (frontend.md §7). */
export function statusBadge(isActive: boolean): {
  label: string;
  color: "success" | "default";
} {
  return isActive
    ? { label: "Active", color: "success" }
    : { label: "Archived", color: "default" };
}

/** The optional contact cell's "—" (PRD UI/UX: empty optionals render as "—"). */
export function valueOrDash(value: string | null | undefined): string {
  // `undefined` too: a relayed row that omits an absent field must render "—", not throw
  // (`undefined.trim()` blanked the supplier page once already).
  return value == null || value.trim() === "" ? "—" : value;
}

/** The list's active-products cell; zero renders "—", as PRD §4.1 asks. */
export function activeProductsLabel(count: number): string {
  return count === 0 ? "—" : String(count);
}

/** The last-receiving cell: the shop's date, or "Never" (PRD §4.1). */
export function lastReceivingLabel(
  iso: string | null,
  format: (value: string) => string,
): string {
  return iso === null ? "Never" : format(iso);
}

/**
 * The archive confirmation's sentence (PRD §1.4), with the count the server reports.
 *
 * The count is the server's `active_product_count`; only the pluralisation and the name are the
 * screen's. The same sentence is shown again by the refusal path if the world moved between the
 * read and the click.
 */
export function archiveWarning(detail: SupplierDetail): string {
  const count = detail.active_product_count;
  const products =
    count === 1 ? "1 active product lists" : `${count} active products list`;
  return (
    `Archive ${detail.name}? ${products} this supplier as their default. ` +
    "They keep the reference, marked archived. " +
    `${detail.name} will no longer be selectable on receiving records.`
  );
}

/** The restore confirmation's sentence (PRD §1.4). */
export function restoreWarning(detail: SupplierDetail): string {
  return (
    `Restore ${detail.name}? It becomes selectable on receiving records and assignable to a ` +
    "product again. Its details are unchanged."
  );
}

// ------------------------------------------------------------------------------------ the form

export const EMPTY_DRAFT: SupplierDraft = {
  name: "",
  contact_person: "",
  phone: "",
  email: "",
  address: "",
  notes: "",
};

/** A row's editable values, with `null` rendered as an empty field (PRD §1.1). */
export function draftFrom(detail: SupplierDetail): SupplierDraft {
  return {
    name: detail.name,
    contact_person: detail.contact_person ?? "",
    phone: detail.phone ?? "",
    email: detail.email ?? "",
    address: detail.address ?? "",
    notes: detail.notes ?? "",
  };
}

/** The server's own limits (spec §1), checked before the round trip with the same wording. */
export function validateDraft(draft: SupplierDraft): Record<string, string> {
  const errors: Record<string, string> = {};
  const name = draft.name.trim();
  if (name === "") {
    errors.name = "Name is required.";
  } else if (name.length < 2) {
    errors.name = "Name must be at least 2 characters.";
  } else if (name.length > 150) {
    errors.name = "Name must be 150 characters or fewer.";
  }
  if (draft.contact_person.trim().length > 150) {
    errors.contact_person = "Contact person must be 150 characters or fewer.";
  }
  if (draft.phone.trim().length > 50) {
    errors.phone = "Phone must be 50 characters or fewer.";
  }
  if (draft.email.trim() !== "" && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(draft.email.trim())) {
    errors.email = "Enter a valid email address.";
  }
  if (draft.address.trim().length > 500) {
    errors.address = "Address must be 500 characters or fewer.";
  }
  if (draft.notes.trim().length > 1000) {
    errors.notes = "Notes must be 1000 characters or fewer.";
  }
  return errors;
}
