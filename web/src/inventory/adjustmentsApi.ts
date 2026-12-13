/**
 * The stock-count network contract (inventory-adjustments spec §2, §6), written once for the
 * three screens and their tests.
 *
 * Every shape is what `inventory.serializers` emits: money is a 2dp **string**, quantities are 3dp
 * strings, timestamps carry the shop offset, and `apiFetch` is the only transport (frontend.md
 * §4). Nothing here computes a figure — the coverage counts, the difference, the value and the
 * net are the server's answers (frontend.md §5).
 *
 * The one rule this module exists to keep honest is the **state-shaped payload** (spec §2, ADR
 * 0024): the same `GET /api/adjustments/{id}` answers an `OPEN` sheet with `expected_qty`,
 * `difference_qty` and `unit_cost` **absent from every line**, and a final document with them
 * present. The optional fields below say that in the types, and the screens read them only on a
 * final document. `preview` is the only read that reveals them early, and it is manager/admin.
 */

import { ApiError, apiFetch } from "../api/client";
import type { Page } from "./api";

/** The fixed six-code cause list (spec §5, ADR 0022). Stored with the space in `COUNT ERROR`. */
export type CauseCode =
  | "BROKEN"
  | "MISSING"
  | "EXPIRED"
  | "SAMPLE"
  | "COUNT ERROR"
  | "OTHER";

/** `OPEN` is the draft; `POSTED` and `CANCELLED` are final and read-only (spec §1). */
export type AdjustmentState = "OPEN" | "POSTED" | "CANCELLED";

/** What a sheet was seeded with at start (spec §3, PRD §6). */
export type ScopeKind = "ALL" | "CATEGORY" | "NONE";

/** One document as the list and a detail header render it (spec §2, §6). */
export type AdjustmentSummary = {
  id: number;
  /** `ADJ-000001`, or `null` while the sheet is open or cancelled (PRD §9). */
  reference: string | null;
  state: AdjustmentState;
  started_by_id: number;
  started_by_name: string;
  started_at: string;
  scope_kind: ScopeKind;
  scope_category_id: number | null;
  default_cause: CauseCode;
  note: string | null;
  posted_by_id: number | null;
  posted_by_name: string | null;
  posted_at: string | null;
  cancelled_by_id: number | null;
  cancelled_at: string | null;
  cancel_reason: string | null;
  version: number;
  /** Coverage counts — the only quantities an open header carries (spec §2). */
  lines: number;
  counted: number;
  not_counted: number;
};

/**
 * One sheet row (spec §2).
 *
 * `expected_qty`, `difference_qty` and `unit_cost` are optional on purpose: the server does not
 * send them at all while the sheet is `OPEN`, for any role. A final document carries them,
 * `null` where the line genuinely has none.
 */
export type AdjustmentLine = {
  id: number;
  adjustment_id: number;
  product_id: number;
  sku: string;
  name: string;
  category_name: string | null;
  is_archived: boolean;
  state: "COUNTED" | "NOT_COUNTED";
  counted_qty: string | null;
  cause_code: CauseCode | null;
  note: string | null;
  touched_by_id: number;
  touched_by_name: string;
  touched_at: string;
  expected_qty?: string | null;
  difference_qty?: string | null;
  unit_cost?: string | null;
};

/** `GET /api/adjustments/{id}`: the header, its coverage counts and its lines (spec §6). */
export type AdjustmentDetail = { adjustment: AdjustmentSummary; lines: AdjustmentLine[] };

/** One reason a post would be refused, bound to its row by `line_id` (spec §4, §6). */
export type AdjustmentBlocker = {
  code: string;
  message: string;
  line_id: number | null;
  product_id: number | null;
  product: string | null;
  counted_qty: string | null;
  on_hand_qty: string | null;
  delta: string | null;
};

/** One line of the posting confirmation: the blind sheet, revealed (spec §3, ADR 0024 §3). */
export type AdjustmentPreviewLine = {
  line_id: number;
  product_id: number;
  sku: string;
  name: string;
  state: "COUNTED" | "NOT_COUNTED";
  expected_qty: string | null;
  counted_qty: string | null;
  difference_qty: string | null;
  unit_cost: string | null;
  /** The newest remaining layer's cost — a hint for a gain (ADR 0020). */
  unit_cost_hint: string | null;
  value: string | null;
  blockers: AdjustmentBlocker[];
};

/** `POST /api/adjustments/{id}/preview` — what approving the post will do (spec §3, §6). */
export type AdjustmentPreview = {
  id: number;
  reference: string | null;
  lines: AdjustmentPreviewLine[];
  counted: number;
  not_counted: number;
  net_qty: string;
  net_value: string | null;
  blockers: AdjustmentBlocker[];
};

/** The variance report's summary over the **whole filtered period**, never the page (§6). */
export type VarianceSummary = {
  lost: { qty: string; value: string };
  found: { qty: string; value: string };
  net: { qty: string; value: string };
  causes: { cause_code: CauseCode; qty: string; value: string }[];
};

/** One variance row: the document, the measurement and the ledger value it carried (§6). */
export type VarianceLine = {
  line_id: number;
  adjustment_id: number;
  reference: string;
  posted_at: string;
  product_id: number;
  sku: string;
  name: string;
  cause_code: CauseCode | null;
  expected_qty: string;
  counted_qty: string;
  difference_qty: string;
  unit_cost: string | null;
  value: string;
  operator_id: number;
  operator_name: string;
};

/** `GET /api/adjustments/report` — the summary strip plus one page of lines (§6). */
export type VarianceReport = {
  summary: VarianceSummary;
  count: number;
  page: number;
  page_size: number;
  pages: number;
  results: VarianceLine[];
};

/** The list's filters, in the server's own parameter names (spec §6). */
export type AdjustmentListRequest = {
  state?: AdjustmentState;
  /** Half-open shop-day range over when the sheet was **started** (§6). */
  from?: string;
  to?: string;
  started_by?: number;
  page?: number;
  page_size?: number;
};

/** `GET /api/adjustments` — the Adjustments tab (spec §6). */
export function fetchAdjustments(request: AdjustmentListRequest): Promise<Page<AdjustmentSummary>> {
  return apiFetch<Page<AdjustmentSummary>>(`/adjustments${queryString(request)}`);
}

/** The start dialog's body: the seed, the default cause and the optional document note (§6). */
export type StartPayload = {
  scope: { kind: ScopeKind; category_id?: number };
  default_cause: CauseCode;
  note?: string;
};

/** `POST /api/adjustments` — open the one sheet; a second start is a 409 naming the open one. */
export function startAdjustment(
  payload: StartPayload,
  idempotencyKey: string,
): Promise<AdjustmentDetail> {
  return apiFetch<AdjustmentDetail>("/adjustments", {
    method: "POST",
    body: payload,
    idempotencyKey,
  });
}

/** `GET /api/adjustments/{id}` — the sheet or the final document, same route and shape (§2). */
export function fetchAdjustment(id: number): Promise<AdjustmentDetail> {
  return apiFetch<AdjustmentDetail>(`/adjustments/${id}`);
}

/** The count body: one product's measured quantity, with the cause and note it carries (§6). */
export type CountPayload = {
  product_id: number;
  counted_qty: string;
  cause_code?: CauseCode;
  note?: string;
  /**
   * The cost the manager states for found stock (ADR 0020). The same route writes it, because a
   * gain's cost is entered at the posting confirmation and the line is the only place it lives.
   */
  unit_cost?: string;
};

/** `POST /api/adjustments/{id}/lines` — upsert one product's row on the open sheet (§3). */
export function countAdjustmentLine(
  adjustmentId: number,
  payload: CountPayload,
): Promise<AdjustmentDetail> {
  return apiFetch<AdjustmentDetail>(`/adjustments/${adjustmentId}/lines`, {
    method: "POST",
    body: payload,
  });
}

/** `POST /api/adjustments/{id}/lines/{line_id}/reset` — back to `NOT COUNTED` (§3). */
export function resetAdjustmentLine(
  adjustmentId: number,
  lineId: number,
): Promise<AdjustmentDetail> {
  return apiFetch<AdjustmentDetail>(`/adjustments/${adjustmentId}/lines/${lineId}/reset`, {
    method: "POST",
  });
}

/** `POST /api/adjustments/{id}/preview` — read-only; writes nothing and reveals the figures. */
export function previewAdjustment(id: number): Promise<AdjustmentPreview> {
  return apiFetch<AdjustmentPreview>(`/adjustments/${id}/preview`, { method: "POST" });
}

/** `POST /api/adjustments/{id}/post` — one transaction, keyed per intent (spec §4, §6). */
export function postAdjustment(id: number, idempotencyKey: string): Promise<AdjustmentDetail> {
  return apiFetch<AdjustmentDetail>(`/adjustments/${id}/post`, {
    method: "POST",
    idempotencyKey,
  });
}

/** `POST /api/adjustments/{id}/cancel` — manager/admin; final, the lines are kept (§3). */
export function cancelAdjustment(
  id: number,
  reason: string,
  idempotencyKey: string,
): Promise<AdjustmentDetail> {
  return apiFetch<AdjustmentDetail>(`/adjustments/${id}/cancel`, {
    method: "POST",
    body: reason.trim() === "" ? {} : { reason: reason.trim() },
    idempotencyKey,
  });
}

/** The report's filters, in the server's own parameter names (spec §6). */
export type VarianceReportRequest = {
  from?: string;
  to?: string;
  cause?: CauseCode;
  product?: number;
  direction?: "GAIN" | "LOSS";
  page?: number;
  page_size?: number;
};

/** `GET /api/adjustments/report` — posted variance only, 25 to a page (§6, A10). */
export function fetchVarianceReport(request: VarianceReportRequest): Promise<VarianceReport> {
  return apiFetch<VarianceReport>(`/adjustments/report${queryString(request)}`);
}

/** One account the list's "started by" filter can narrow to. */
export type PersonOption = { id: number; name: string };

/**
 * The "started by" options.
 *
 * `GET /api/users` is Manager/Admin only (users PRD §5.1, and every `/api/users` route is staff),
 * so a manager or admin gets every active account and a cashier gets their own — the same rule the
 * Sales manager's cashier filter follows. A select whose query the server refuses would be an
 * affordance the API answers `403` to.
 */
export async function fetchPersonOptions(
  role: string,
  self: PersonOption,
): Promise<PersonOption[]> {
  if (role !== "MANAGER" && role !== "ADMIN") {
    return [self];
  }
  const page = await apiFetch<{ results: { id: number; display_name: string }[] }>(
    "/users?status=active&page_size=100",
  );
  return page.results.map((user) => ({ id: user.id, name: user.display_name }));
}

/**
 * The blockers a blocked post carries, read out of the envelope's `fields.lines[]` (§4 step 5).
 *
 * `ApiError.fields` is declared as string values because most refusals are field messages; this
 * one carries objects, so the read is explicit and defensive: anything that is not shaped like a
 * blocker is dropped rather than rendered as `[object Object]`.
 */
export function blockersFrom(error: unknown): AdjustmentBlocker[] {
  if (!(error instanceof ApiError) || error.code !== "adjustment_blocked") {
    return [];
  }
  const raw = (error.fields as unknown as Record<string, unknown> | undefined)?.["lines"];
  if (!Array.isArray(raw)) {
    return [];
  }
  return raw.filter(isBlocker);
}

/** True when the error is a blocked post with at least one row to render. */
export function isAdjustmentBlocked(error: unknown): boolean {
  return blockersFrom(error).length > 0;
}

/**
 * The open sheet a 409 `open_adjustment_exists` names, so the start dialog can link it (§6).
 *
 * The id arrives in the envelope's `fields` as a number, which is why it is read as `unknown`
 * and narrowed to digits rather than trusted as a string.
 */
export function openSheetIdFrom(error: unknown): number | null {
  if (!(error instanceof ApiError) || error.code !== "open_adjustment_exists") {
    return null;
  }
  const raw = (error.fields as unknown as Record<string, unknown> | undefined)?.["adjustment_id"];
  const id = typeof raw === "number" ? raw : Number.parseInt(String(raw ?? ""), 10);
  return Number.isFinite(id) && id > 0 ? id : null;
}

function isBlocker(value: unknown): value is AdjustmentBlocker {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const row = value as Record<string, unknown>;
  return typeof row["code"] === "string" && typeof row["message"] === "string";
}

/**
 * The query string a request makes: absent filters are absent, not empty.
 *
 * The server reads an omitted filter as "all"; sending `state=` or `cause=` would be a different
 * request for parameters that validate their value when present. Page 1 is the server's default,
 * so a bare list is a bare URL — which is what makes "Clear" look like a cleared screen.
 */
function queryString(request: Record<string, string | number | undefined>): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(request)) {
    if (value === undefined || value === "" || (name === "page" && value === 1)) {
      continue;
    }
    params.set(name, String(value));
  }
  const text = params.toString();
  return text === "" ? "" : `?${text}`;
}
