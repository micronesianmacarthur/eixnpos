/**
 * The stock flows' network contract (inventory spec §7-§8, PRD §2, §4, §5), written once for the
 * receive, repack and opening-stock screens and their tests.
 *
 * Every shape is what `inventory.serializers` emits: money is a 2dp **string**, quantities are 3dp
 * strings, timestamps carry the shop offset, and `apiFetch` is the only transport (frontend.md
 * §4). Nothing here computes a figure — the line cost, the delivery total, the repack plan's
 * layers and costs and the resulting on-hand are the server's answers (frontend.md §5).
 *
 * Two routes answer with a document the screen renders as-is: `POST /api/receivings` (the
 * immutable receiving record, PRD §2.2) and `POST /api/repacks/execute` (the execution's audit
 * row, PRD §4.5).
 */

import { apiFetch, ApiError } from "../api/client";
import type { Page, Product } from "./api";

/** One immutable receiving line, as `ReceivingLineSerializer` writes it (PRD §2.4). */
export type ReceivingLine = {
  id: number;
  product_id: number;
  sku: string;
  name: string;
  qty: string;
  unit_cost: string;
  retail_price: string;
  line_cost: string;
  update_master: boolean;
};

/** A posted delivery in full: header, owner contribution and its snapshotted lines (§7). */
export type ReceivingDetail = {
  id: number;
  at: string;
  supplier_id: number;
  supplier_name: string;
  supplier_ref: string | null;
  operator_id: number;
  operator_name: string;
  owner_contribution_amount: string | null;
  total_cost: string;
  lines: ReceivingLine[];
};

/**
 * One line of a receiving post, in the server's own vocabulary (spec §4, `_clean_line`).
 *
 * An existing-product line carries `product` and never `category`; a new-product line carries
 * `name` (and optionally `category`). Sending the wrong one is a refusal, not a silent drop.
 */
export type ReceivingLinePayload = {
  product?: number;
  name?: string;
  category?: number;
  qty: string;
  unit_cost: string;
  retail_price: string;
  update_master: boolean;
  /** Omitted when the operator left it blank, so an untouched minimum is not cleared (§4). */
  min_stock_level?: string;
};

/** The header of a receiving post: supplier, their reference and the owner's money (PRD §2.3). */
export type ReceivingPayload = {
  supplier: number | null;
  supplier_ref?: string;
  owner_contribution_amount?: string;
  lines: ReceivingLinePayload[];
};

/**
 * `POST /api/receivings` — post one delivery (PRD §2, spec §4).
 *
 * Field errors come back addressed at `lines[i].<field>` for the row at that position of the
 * submitted array, which is what lets the form rehydrate the rows it sent (§2.8).
 */
export function postReceiving(
  payload: ReceivingPayload,
  idempotencyKey: string,
): Promise<ReceivingDetail> {
  return apiFetch<ReceivingDetail>("/receivings", {
    method: "POST",
    body: payload,
    idempotencyKey,
  });
}

/** One product of a mapping, as the MappingPicker names it (spec §8). */
export type MappingSide = { id: number; sku: string; name: string };

/** A conversion rule in both directions, from the one stored ratio (PRD §4.6). */
export type RepackMapping = {
  id: number;
  parent: MappingSide;
  child: MappingSide;
  ratio: string;
  /** `1 X = N Y` — composed by the server so the two directions cannot disagree. */
  forward_label: string;
  /** `N Y = 1 X`. */
  reverse_label: string;
};

/**
 * `GET /api/repacks/mappings?product=` — the mappings that name a product on either side (§7).
 *
 * With no product it is the whole mapping table, which is what the inline create reads to keep
 * off its child picker a product that already has a parent: the server bounds how many parents a
 * product has, not how many children (PRD §4.2).
 */
export function fetchRepackMappings(productId: number | null): Promise<Page<RepackMapping>> {
  const query = productId === null ? "" : `product=${productId}&`;
  return apiFetch<Page<RepackMapping>>(`/repacks/mappings?${query}page_size=100`);
}

/** The new-child fields an inline mapping create may send (spec §5, `_child_fields`). */
export type NewChildDraft = {
  name: string;
  category: number | null;
  cost_price?: string;
  retail_price?: string;
};

/** A mapping definition: exactly one of `child_id` and `child` (spec §7). */
export type RepackMappingPayload = {
  parent: number;
  ratio: string;
  child_id?: number;
  child?: NewChildDraft;
};

/** `POST /api/repacks/mappings` — define one parent → child conversion, manager/admin (§4.2). */
export function createRepackMapping(
  payload: RepackMappingPayload,
  idempotencyKey: string,
): Promise<RepackMapping> {
  return apiFetch<RepackMapping>("/repacks/mappings", {
    method: "POST",
    body: payload,
    idempotencyKey,
  });
}

/** One layer in a preview: consumed (`layer_id` set) or about to be created (`null`). */
export type RepackLayer = { layer_id: number | null; qty: string; unit_cost: string };

/** One reason Confirm stays disabled, carrying the code the service would raise (§4.7). */
export type RepackBlocker = {
  code: string;
  message: string;
  field: string | null;
  product_id: number | null;
};

/**
 * The server-computed preview the operator approves (spec §8, PRD §4.7).
 *
 * `destination_unit_cost` is output only — the same code path that executes produced it, so the
 * screen never offers an editable cost.
 */
export type RepackPlan = {
  direction: "FORWARD" | "REVERSE";
  mapping_id: number | null;
  parent: Product | null;
  child: Product | null;
  ratio: string | null;
  qty_parent: string;
  qty_child: string | null;
  source_qty: string | null;
  destination_qty: string | null;
  source_available: string | null;
  consumed: RepackLayer[];
  created: RepackLayer | null;
  consumed_total_cost: string | null;
  destination_unit_cost: string | null;
  remainder: string | null;
  parent_on_hand_after: string | null;
  child_on_hand_after: string | null;
  blockers: RepackBlocker[];
};

/** The body both repack routes take (spec §7). */
export type RepackRequest = {
  mapping_id: number;
  qty: string;
  direction: "FORWARD" | "REVERSE";
};

/** `POST /api/repacks/preview` — read-only; reports every blocker instead of raising (§7). */
export function previewRepack(request: RepackRequest): Promise<RepackPlan> {
  return apiFetch<RepackPlan>("/repacks/preview", { method: "POST", body: request });
}

/** One executed repack: the immutable audit record the confirm dialog reports (PRD §4.5, §4.7). */
export type RepackExecution = {
  id: number;
  direction: "FORWARD" | "REVERSE";
  mapping_id: number;
  parent_id: number;
  parent_name: string;
  child_id: number;
  child_name: string;
  ratio: string;
  qty_parent: string;
  qty_child: string;
  consumed: RepackLayer[];
  consumed_total_cost: string;
  destination_unit_cost: string;
  remainder: string;
  operator_id: number;
  operator_name: string;
  at: string;
};

/** `POST /api/repacks/execute` — run the repack; the audit record comes back (PRD §4.3, §4.4). */
export function executeRepack(
  request: RepackRequest,
  idempotencyKey: string,
): Promise<RepackExecution> {
  return apiFetch<RepackExecution>("/repacks/execute", {
    method: "POST",
    body: request,
    idempotencyKey,
  });
}

/** The FIFO layer a stock-adding post wrote (spec §7, `LayerSerializer`). */
export type OpeningLayer = {
  id: number;
  product_id: number;
  qty: string;
  unit_cost: string;
  at: string;
  source_type: string;
};

/** `POST /api/products/{id}/opening-stock` answers the layer and the product's new on-hand (§7). */
export type OpeningStockResult = { product: Product; layer: OpeningLayer };

/** The manual opening-stock body: one batch on an existing active stocked product (PRD §5, §6). */
export type OpeningStockPayload = { qty: string; unit_cost: string; note?: string };

/** One column of one CSV row the server refuses, with the field name the table shows (§8). */
export type OpeningStockRowError = { field: string | null; message: string };

/**
 * One data row of the uploaded file with the server's verdict (§7).
 *
 * `line` is the 1-based data row — the header is line 1 — so it matches the spreadsheet the
 * operator is looking at. `values` is the row's six cells as typed: the preview echoes the file
 * rather than rendering money, because nothing here is accepted yet. `new_category` is the
 * category name this row makes the import create (null when the row names an existing one, and
 * on a refused row, which adds nothing); `similar_to` is the existing category it looks like —
 * a warning that never blocks (PRD §5). The screen derives neither.
 */
export type OpeningStockRowVerdict = {
  line: number;
  values: Record<string, string>;
  errors: OpeningStockRowError[];
  new_category: string | null;
  similar_to: string | null;
};

/** One category the file adds, as the preview lists it above the rows (PRD §5, §7). */
export type OpeningStockNewCategory = { name: string; similar_to?: string };

/** The dry run's answer: the preview table, the categories the file adds and the counts (§7). */
export type OpeningStockPreview = {
  rows: OpeningStockRowVerdict[];
  new_categories: OpeningStockNewCategory[];
  ok_count: number;
  error_count: number;
};

/** One product a committed batch created, with the figures it stored (§6). */
export type OpeningStockBatchLine = {
  id: number;
  sku: string;
  name: string;
  qty: string;
  cost: string;
  line_cost: string;
};

/** A commit's answer: the same verdicts, plus the batch it wrote (empty on a replay). */
export type OpeningStockCommit = OpeningStockPreview & {
  committed: boolean;
  replayed: boolean;
  lines: OpeningStockBatchLine[];
  line_count: number;
  total_cost: string;
};

/** The template download the screen links to — a plain `<a download>`, no client-made file (§8). */
export const OPENING_STOCK_TEMPLATE_URL = "/api/opening-stock/template";

/**
 * `POST /api/opening-stock/import?dry_run=1` — the server's own preview (PRD §5).
 *
 * The client parses nothing: the header check, the per-row verdicts and every refusal are the
 * service's answer, and the commit runs the same pass.
 */
export function previewOpeningStockCsv(file: File): Promise<OpeningStockPreview> {
  return uploadOpeningStockCsv<OpeningStockPreview>(file, true);
}

/** `POST /api/opening-stock/import` — commit the previewed file, all or nothing (PRD §5). */
export function commitOpeningStockCsv(
  file: File,
  idempotencyKey: string,
): Promise<OpeningStockCommit> {
  return uploadOpeningStockCsv<OpeningStockCommit>(file, false, idempotencyKey);
}

function uploadOpeningStockCsv<T>(
  file: File,
  dryRun: boolean,
  idempotencyKey?: string,
): Promise<T> {
  const form = new FormData();
  form.append("file", file, file.name);
  const path = dryRun ? "/opening-stock/import?dry_run=1" : "/opening-stock/import";
  return apiFetch<T>(path, {
    method: "POST",
    form,
    ...(idempotencyKey === undefined ? {} : { idempotencyKey }),
  });
}

/**
 * The preview a refused commit carries, read out of the envelope's `fields` (§7, spec §6).
 *
 * `ApiError.fields` is declared as string values because most refusals are field messages; this
 * one is the dry run's structured answer, so it is read as `unknown` (the pattern
 * `adjustmentsApi` uses for its blockers). `null` means the refusal was something else — a 403,
 * an expired session — and the screen falls back to the §4 error table.
 */
export function refusedOpeningStockPreview(error: unknown): OpeningStockPreview | null {
  if (!(error instanceof ApiError) || error.code !== "opening_stock_invalid") {
    return null;
  }
  const fields = error.fields as unknown as Partial<OpeningStockPreview> | undefined;
  if (fields === undefined || !Array.isArray(fields.rows)) {
    return null;
  }
  return {
    rows: fields.rows,
    new_categories: Array.isArray(fields.new_categories) ? fields.new_categories : [],
    ok_count: fields.ok_count ?? 0,
    error_count: fields.error_count ?? 0,
  };
}

/**
 * `POST /api/products/{id}/opening-stock` — the manual migration path (PRD §5, spec §6).
 *
 * One `OPENING_STOCK` layer, its movement and the on-hand increment, under the product's row
 * lock. There is no opening-stock header table, so the layer's id and the movement are the audit.
 */
export function addOpeningStock(
  productId: number,
  payload: OpeningStockPayload,
  idempotencyKey: string,
): Promise<OpeningStockResult> {
  return apiFetch<OpeningStockResult>(`/products/${productId}/opening-stock`, {
    method: "POST",
    body: payload,
    idempotencyKey,
  });
}
