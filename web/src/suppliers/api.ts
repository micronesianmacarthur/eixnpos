/**
 * The suppliers slice's network contract (suppliers spec §6, PRD §3.2), as far as the forms that
 * quick-create a supplier need it.
 *
 * `/api/suppliers/options` is the selector read: active suppliers only, cached 30 s on the server.
 * `POST /api/suppliers/quick` is the name-only create; a duplicate answers `409 supplier_exists`
 * with the existing row in `error.fields.existing`, and the client selects that row rather than
 * letting the server merge two records (spec §2).
 */

import { apiFetch, ApiError } from "../api/client";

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
