/**
 * The stock-count rules, separated from the screens that render them (inventory-adjustments spec
 * §2, §5, §6, §8).
 *
 * Everything here is a pure function of URL state, the server's payloads and the caller's role:
 * the cause vocabulary, the scope labels, the list and report filter mappings, the posted
 * document's three views, the preview/post deep-link modes and the pager's position. No function
 * computes a money figure or a quantity — the server's payloads are rendered as they arrive
 * (frontend.md §5).
 */

import { parseQuantity } from "../quantity/quantity";
import type {
  AdjustmentLine,
  AdjustmentListRequest,
  AdjustmentState,
  AdjustmentSummary,
  CauseCode,
  ScopeKind,
  VarianceReportRequest,
} from "./adjustmentsApi";

/** The six codes in the order the PRD lists them (PRD §5, ADR 0022). */
export const CAUSE_OPTIONS: readonly { value: CauseCode; label: string }[] = [
  { value: "BROKEN", label: "Broken" },
  { value: "MISSING", label: "Missing" },
  { value: "EXPIRED", label: "Expired" },
  { value: "SAMPLE", label: "Sample" },
  { value: "COUNT ERROR", label: "Count error" },
  { value: "OTHER", label: "Other" },
];

/** One code's display label, falling back to the code itself for a list that grows later. */
export function causeLabel(code: string | null): string {
  if (code === null || code === "") {
    return "—";
  }
  return CAUSE_OPTIONS.find((option) => option.value === code)?.label ?? code;
}

/** The start dialog's three seeds, in PRD §6's order (PRD §6, spec §3). */
export const SCOPE_OPTIONS: readonly { value: ScopeKind; label: string }[] = [
  { value: "ALL", label: "All stocked products" },
  { value: "CATEGORY", label: "One category" },
  { value: "NONE", label: "Nothing" },
];

/** What a sheet was seeded with, as a list row or a header says it (PRD §6). */
export function scopeLabel(
  scopeKind: ScopeKind,
  categoryName: string | null,
): string {
  if (scopeKind === "CATEGORY") {
    return categoryName === null ? "One category" : `Category: ${categoryName}`;
  }
  return SCOPE_OPTIONS.find((option) => option.value === scopeKind)?.label ?? scopeKind;
}

/** The list's state filter, `All` included (spec §6). */
export const STATE_OPTIONS: readonly { value: "" | AdjustmentState; label: string }[] = [
  { value: "", label: "All states" },
  { value: "OPEN", label: "Open" },
  { value: "POSTED", label: "Posted" },
  { value: "CANCELLED", label: "Cancelled" },
];

/** The report's direction filter; a zero difference is not a variance (spec §6, PRD §13). */
export const DIRECTION_OPTIONS: readonly { value: "" | "GAIN" | "LOSS"; label: string }[] = [
  { value: "", label: "Both directions" },
  { value: "GAIN", label: "Found" },
  { value: "LOSS", label: "Lost" },
];

/** One state badge: text always carries the signal, colour never alone (frontend.md §7). */
export function stateBadge(state: string): {
  label: string;
  color: "default" | "primary" | "success" | "warning" | "error" | "info";
} {
  switch (state) {
    case "OPEN":
      return { label: "Open", color: "primary" };
    case "POSTED":
      return { label: "Posted", color: "success" };
    case "CANCELLED":
      return { label: "Cancelled", color: "default" };
    default:
      return { label: state, color: "default" };
  }
}

/** What the list row's number column says: the reference, or `OPEN` for an unposted sheet. */
export function referenceLabel(adjustment: AdjustmentSummary): string {
  return adjustment.reference ?? (adjustment.state === "OPEN" ? "OPEN" : "—");
}

/** The coverage sentence a list row and a detail header share (PRD reporting, spec §2). */
export function coverageLabel(counted: number, lines: number): string {
  const notCounted = Math.max(lines - counted, 0);
  return `${counted} of ${lines} counted · ${notCounted} not counted`;
}

// ------------------------------------------------------------------------------------- the list

/** The list's URL keys, spelled once so a bookmark and a request cannot drift (§6). */
export type ListFilterKey = "state" | "from" | "to" | "started_by" | "page";

export type ListFilters = {
  state: "" | AdjustmentState;
  from: string;
  to: string;
  startedBy: string;
  page: number;
};

/** The URL's filters, normalised: a value the server would refuse is treated as absent. */
export function readListFilters(params: URLSearchParams): ListFilters {
  const state = (params.get("state") ?? "").trim().toUpperCase();
  const page = Number.parseInt((params.get("page") ?? "1").trim(), 10);
  return {
    state:
      state === "OPEN" || state === "POSTED" || state === "CANCELLED"
        ? (state as AdjustmentState)
        : "",
    from: dayValue(params.get("from")),
    to: dayValue(params.get("to")),
    startedBy: (params.get("started_by") ?? "").trim(),
    page: Number.isFinite(page) && page > 0 ? page : 1,
  };
}

/** The request the list's filters make: the server's own parameter names, defaults omitted. */
export function toListQuery(filters: ListFilters): AdjustmentListRequest {
  return {
    state: filters.state === "" ? undefined : filters.state,
    from: filters.from === "" ? undefined : filters.from,
    to: filters.to === "" ? undefined : filters.to,
    started_by: wholeNumber(filters.startedBy),
    page: filters.page,
    page_size: 25,
  };
}

// ----------------------------------------------------------------------------------- the report

/** The report's URL keys (spec §6). */
export type ReportFilterKey = "from" | "to" | "cause" | "product" | "direction" | "page";

export type ReportFilters = {
  from: string;
  to: string;
  cause: "" | CauseCode;
  product: string;
  direction: "" | "GAIN" | "LOSS";
  page: number;
};

/** The URL's report filters, normalised against the server's own vocabularies (§6). */
export function readReportFilters(params: URLSearchParams): ReportFilters {
  const cause = (params.get("cause") ?? "").trim().toUpperCase().replace(/_/g, " ");
  const direction = (params.get("direction") ?? "").trim().toUpperCase();
  const page = Number.parseInt((params.get("page") ?? "1").trim(), 10);
  return {
    from: dayValue(params.get("from")),
    to: dayValue(params.get("to")),
    cause: CAUSE_OPTIONS.some((option) => option.value === cause)
      ? (cause as CauseCode)
      : "",
    product: (params.get("product") ?? "").trim(),
    direction: direction === "GAIN" || direction === "LOSS" ? direction : "",
    page: Number.isFinite(page) && page > 0 ? page : 1,
  };
}

/**
 * The request the report's filters make.
 *
 * An unset end of the range falls back to `fallback` — the current month in the shop's timezone
 * (PRD §13) — so a bare report URL is the default view and clearing a field returns to it, rather
 * than widening the report to all time.
 */
export function toReportQuery(
  filters: ReportFilters,
  fallback: { from: string; to: string } | null,
): VarianceReportRequest {
  return {
    from: filters.from !== "" ? filters.from : fallback?.from,
    to: filters.to !== "" ? filters.to : fallback?.to,
    cause: filters.cause === "" ? undefined : filters.cause,
    product: wholeNumber(filters.product),
    direction: filters.direction === "" ? undefined : filters.direction,
    page: filters.page,
    page_size: 25,
  };
}

/**
 * The current month as two shop-local days (PRD §13, base.md "Time conventions").
 *
 * The month is read in the **shop's** timezone, never the browser's: a laptop set to another zone
 * must report the same month as the till. The server has no "shop today" read, so the instant is
 * the device's; only the zone is the shop's, which is what keeps the answer from moving with the
 * device. `now` is injectable so a test can pin it.
 */
export function shopMonthRange(
  timezone: string,
  now: Date = new Date(),
): { from: string; to: string } {
  let zone = timezone;
  try {
    new Intl.DateTimeFormat("en-CA", { timeZone: zone }).format(now);
  } catch {
    // A timezone the runtime does not know is a settings defect; UTC keeps the screen usable.
    zone = "UTC";
  }
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: zone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(now);
  const year = parts.find((part) => part.type === "year")?.value ?? "1970";
  const month = parts.find((part) => part.type === "month")?.value ?? "01";
  // The last day of a month is calendar arithmetic on the month alone — no zone involved.
  const lastDay = new Date(Date.UTC(Number(year), Number(month), 0)).getUTCDate();
  return {
    from: `${year}-${month}-01`,
    to: `${year}-${month}-${String(lastDay).padStart(2, "0")}`,
  };
}

// -------------------------------------------------------------------------------- posted detail

/** The posted document's three views, in PRD §7's order (ADR 0023). */
export type DocumentShow = "differences" | "not_counted" | "all";

export function readShow(params: URLSearchParams): DocumentShow {
  const show = (params.get("show") ?? "").trim().toLowerCase();
  if (show === "not_counted" || show === "all") {
    return show;
  }
  return "differences";
}

/** The lines a posted document shows: differences by default, then the two wider views (§8). */
export function linesForShow(
  lines: readonly AdjustmentLine[],
  show: DocumentShow,
): AdjustmentLine[] {
  if (show === "all") {
    return [...lines];
  }
  if (show === "not_counted") {
    return lines.filter((line) => line.state === "NOT_COUNTED");
  }
  return lines.filter(
    (line) =>
      line.state === "COUNTED" &&
      line.difference_qty != null &&
      !parseQuantity(line.difference_qty).eq(0),
  );
}

// ------------------------------------------------------------------------------ preview and post

/** The sheet's two staff-only modes, addressable so a refusal can be a deep link (spec §8). */
export type SheetMode = "preview" | "post";

export function readMode(params: URLSearchParams): SheetMode | null {
  const mode = (params.get("mode") ?? "").trim().toLowerCase();
  return mode === "preview" || mode === "post" ? mode : null;
}

/**
 * The URL after one filter changed — and always back to page 1 (a filter that left the pager on
 * page 4 would describe a different set than the rows above it).
 */
export function withFilter(
  params: URLSearchParams,
  key: string,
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

/** The pager's position: `Rows 1–25 of 148` and `Page 1 of 6` (README §6). */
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

/** A `YYYY-MM-DD` filter value, or `""` when the URL carries something else. */
function dayValue(raw: string | null): string {
  const text = (raw ?? "").trim();
  return /^\d{4}-\d{2}-\d{2}$/.test(text) ? text : "";
}

/** One query value as a whole number, or `undefined` when the filter is absent. */
function wholeNumber(value: string): number | undefined {
  if (value.trim() === "") {
    return undefined;
  }
  const parsed = Number.parseInt(value, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined;
}
