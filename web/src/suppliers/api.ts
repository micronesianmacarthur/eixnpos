/**
 * The suppliers slice's network contract (suppliers spec §2, §5, §6; PRD §1, §4, §5).
 *
 * Every shape is what `suppliers.serializers` emits: names are the display strings, timestamps are
 * ISO-8601 with an offset, and `version` is the optimistic-locking token a PATCH echoes back. The
 * inventory answers on the detail (`active_product_count`, `last_receiving_at`, `products`,
 * `recent_receivings`) are inventory's rows relayed by the suppliers service — this module renders
 * them, it never derives them (frontend.md §5).
 *
 * `/api/suppliers/options` is the selector read: active suppliers only, cached 30 s on the server.
 * `POST /api/suppliers/quick` is the name-only create; a duplicate answers `409 supplier_exists`
 * with the existing row in `error.fields.existing`, and the client selects that row rather than
 * letting the server merge two records (spec §2).
 */

import { apiFetch, ApiError } from "../api/client";
import type { Page } from "../api/page";

// ------------------------------------------------------------------------------ the selector reads

/** One option of a supplier selector: the id a form submits and the name it shows (spec §6). */
export type SupplierOption = { id: number; name: string };

/** `GET /api/suppliers/options` — active suppliers for selectors (manager/admin, spec §6). */
export function fetchSupplierOptions(): Promise<SupplierOption[]> {
  return apiFetch<SupplierOption[]>("/suppliers/options");
}

/** What `POST /api/suppliers/quick` answers: the new supplier's identity (spec §2). */
export type QuickCreatedSupplier = {
  supplier: { id: number; name: string; display_name?: string };
};

/**
 * `POST /api/suppliers/quick` — create a supplier from a name alone (PRD §3.2, spec §2).
 *
 * The caller keeps its own rows and selection: this creates the record and returns it, and the
 * form selects the id without navigating (suppliers spec §7).
 */
export function quickCreateSupplier(
  name: string,
  idempotencyKey: string,
): Promise<QuickCreatedSupplier> {
  return apiFetch<QuickCreatedSupplier>("/suppliers/quick", {
    method: "POST",
    body: { name },
    idempotencyKey,
  });
}

/**
 * The existing supplier a `409 supplier_exists` names, or `null`.
 *
 * `error.fields` is the envelope's validation map (`string` values) everywhere else, but this one
 * state rule deliberately carries an object — the id the **Use this supplier** action needs
 * (suppliers spec §2). The cast reads that documented exception; nothing else in the app may put
 * a non-string in `fields`.
 */
export function duplicateSupplier(error: unknown): SupplierOption | null {
  if (!(error instanceof ApiError) || error.code !== "supplier_exists" || !error.fields) {
    return null;
  }
  const existing = (error.fields as unknown as { existing?: Partial<SupplierOption> }).existing;
  if (existing && typeof existing.id === "number" && typeof existing.name === "string") {
    return { id: existing.id, name: existing.name };
  }
  return null;
}

// -------------------------------------------------------------------------------- the list read

export type SupplierStatus = "ACTIVE" | "ARCHIVED";

/** One row of `/api/suppliers` (PRD §4.1): identity, contact, status and the two figures. */
export type SupplierRow = {
  id: number;
  name: string;
  /** The name plus "(archived)" when inactive — the server's rendering, not the screen's. */
  display_name: string;
  contact_person: string | null;
  phone: string | null;
  is_active: boolean;
  status: SupplierStatus;
  version: number;
  /** Active products whose default supplier is this one (inventory's count). */
  active_product_count: number;
  /** The most recent receiving record's date, or `null` for "Never". */
  last_receiving_at: string | null;
};

/** The list's filters: name/contact/phone search, status, and the §6 page (PRD §4.1, spec §6). */
export type SupplierRequest = {
  search?: string;
  status?: "active" | "archived" | "all";
  page?: number;
  page_size?: number;
};

/** `GET /api/suppliers` — the list, 25 per page, name A–Z (spec §6). */
export function fetchSupplierPage(request: SupplierRequest): Promise<Page<SupplierRow>> {
  return apiFetch<Page<SupplierRow>>(`/suppliers${queryString(request)}`);
}

// ------------------------------------------------------------------------------ the detail read

/** One posted delivery in the supplier's history, as inventory relays it (spec §5). */
export type ReceivingSummary = {
  id: number;
  at: string;
  supplier_id: number;
  supplier_name: string;
  supplier_ref: string | null;
  operator_id: number;
  operator_name: string;
  line_count: number;
  total_cost: string;
};

/** One active product whose default supplier this is — PRD §4.2 card 2, inventory's rows. */
export type SupplierProduct = {
  id: number;
  sku: string;
  name: string;
  /** A 3dp quantity string; the server's on-hand, never a client calculation (frontend.md §5). */
  on_hand_qty: string;
};

/** `GET /api/suppliers/{id}` — identity, the inventory figures and the last ten deliveries. */
export type SupplierDetail = SupplierRow & {
  email: string | null;
  address: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
  /** The active products defaulting to this supplier, name order (PRD §4.2 card 2). */
  products: SupplierProduct[];
  recent_receivings: ReceivingSummary[];
};

export function fetchSupplierDetail(id: number): Promise<SupplierDetail> {
  return apiFetch<SupplierDetail>(`/suppliers/${id}`);
}

// ----------------------------------------------------------------------------------------- writes

/** The writable supplier fields, exactly as typed (PRD §1.1). */
export type SupplierDraft = {
  name: string;
  contact_person: string;
  phone: string;
  email: string;
  address: string;
  notes: string;
};

/** `POST /api/suppliers` — create, keyed so a double submit writes one row (spec §2, §7). */
export function createSupplier(
  draft: SupplierDraft,
  idempotencyKey: string,
): Promise<SupplierDetail> {
  return apiFetch<SupplierDetail>("/suppliers", {
    method: "POST",
    body: draftPayload(draft),
    idempotencyKey,
  });
}

/** `PATCH /api/suppliers/{id}` — edit under optimistic locking (PRD §1.3, §7). */
export function updateSupplier(
  id: number,
  draft: SupplierDraft,
  version: number,
): Promise<SupplierDetail> {
  return apiFetch<SupplierDetail>(`/suppliers/${id}`, {
    method: "PATCH",
    body: { ...draftPayload(draft), version },
  });
}

/** What archive and restore answer: the record and the active-product count (spec §4). */
export type SupplierStatusResult = {
  supplier: SupplierDetail;
  active_product_count: number;
};

/** `POST /api/suppliers/{id}/archive` — `{reason}`, returns the affected count (PRD §1.4). */
export function archiveSupplier(id: number, reason: string): Promise<SupplierStatusResult> {
  return apiFetch<SupplierStatusResult>(`/suppliers/${id}/archive`, {
    method: "POST",
    body: { reason },
  });
}

/** `POST /api/suppliers/{id}/restore` — `{reason}`, reactivates with details unchanged. */
export function restoreSupplier(id: number, reason: string): Promise<SupplierStatusResult> {
  return apiFetch<SupplierStatusResult>(`/suppliers/${id}/restore`, {
    method: "POST",
    body: { reason },
  });
}

// ------------------------------------------------------------------------------------ audit trail

/** One immutable audit row (suppliers spec §6, PRD §5); manager/admin only. */
export type SupplierAuditEntry = {
  id: number;
  at: string;
  actor: { id: number; display_name: string };
  action: string;
  field: string | null;
  old_value: string | null;
  new_value: string | null;
  reason: string | null;
  /** `receiving` / `product` on a quick-create, otherwise null. */
  source: string | null;
};

/** `GET /api/suppliers/{id}/audit` — the append-only trail, newest first, paged (spec §6). */
export function fetchSupplierAudit(id: number, page: number): Promise<Page<SupplierAuditEntry>> {
  return apiFetch<Page<SupplierAuditEntry>>(`/suppliers/${id}/audit?page=${page}`);
}

// -------------------------------------------------------------------------------- the live check

/** `GET /api/suppliers/lookup?name=` — the exact-on-normalised-name duplicate check (§1.5). */
export type SupplierLookup = { exists: boolean; id?: number; display_name?: string };

export function lookupSupplier(name: string): Promise<SupplierLookup> {
  return apiFetch<SupplierLookup>(`/suppliers/lookup?name=${encodeURIComponent(name)}`);
}

// --------------------------------------------------------------------------------------- helpers

/** The create/PATCH body: the draft exactly as typed; blank optional text is sent as such. */
function draftPayload(draft: SupplierDraft): Record<string, string> {
  return {
    name: draft.name,
    contact_person: draft.contact_person,
    phone: draft.phone,
    email: draft.email,
    address: draft.address,
    notes: draft.notes,
  };
}

/** The query string a list request makes: absent filters are absent, not empty (README §6). */
function queryString(request: SupplierRequest): string {
  const params = new URLSearchParams();
  const pairs: [string, string | number | undefined][] = [
    ["search", request.search],
    ["status", request.status],
    ["page", request.page],
    ["page_size", request.page_size],
  ];
  for (const [key, value] of pairs) {
    if (value !== undefined && value !== "") {
      params.set(key, String(value));
    }
  }
  const text = params.toString();
  return text === "" ? "" : `?${text}`;
}
