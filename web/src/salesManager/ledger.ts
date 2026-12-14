/**
 * The Sales manager's rules, separated from its rendering (sales-manager spec §7, PRD §1-§7).
 *
 * Everything here is a pure function of URL state, the server's payloads and the caller's role: the
 * filter vocabulary, the digits-only normalisation of the search term, the session label, the state
 * badges, the removable chips, the pager's position and — the one rule that decides what the
 * action bar offers — which till action a sale may be handed to. Keeping it out of the components
 * is what lets the tests assert filters, badges and the hand-off without a browser.
 *
 * No function here computes money or a total: the footer's four figures come from the server's
 * `totals` and are rendered, never summed (frontend.md §5, PRD §4).
 */

import type { Handoff } from "../sale/api";
import { formatShopTime } from "../time/time";
import type { LedgerQuery, LedgerSort, SessionOption } from "./api";

/** The URL's keys, exactly as §7 writes them — one spelling for a bookmark and for the request. */
export type LedgerFilterKey =
  | "q"
  | "session"
  | "date"
  | "date_from"
  | "date_to"
  | "payment"
  | "state"
  | "customer"
  | "cashier"
  | "type"
  | "sort"
  | "page";

/** The filters as the URL carries them: strings, because that is what a URL is. */
export type LedgerFilters = {
  q: string;
  session: string;
  date: string;
  dateFrom: string;
  dateTo: string;
  payment: string;
  state: string;
  customer: string;
  cashier: string;
  type: string;
  sort: LedgerSort;
  page: number;
};

/** The customer filter's walk-in literal — the server's own spelling (§4.2). */
export const WALK_IN = "WALK_IN";

/** The tender methods the payment filter offers, in the order the PRD lists them (§1). */
export const PAYMENT_OPTIONS = [
  { value: "CASH", label: "Cash" },
  { value: "CARD", label: "Card" },
  { value: "CHEQUE", label: "Cheque" },
  { value: "ON_ACCOUNT", label: "On account" },
] as const;

/** The four state badges plus `All`, with the text each one carries (PRD §14). */
export const STATE_OPTIONS = [
  { value: "ALL", label: "All" },
  { value: "COMPLETED", label: "Completed" },
  { value: "VOIDED", label: "Voided" },
  { value: "PARTIALLY RETURNED", label: "Partially returned" },
  { value: "RETURNED", label: "Returned" },
] as const;

export const TYPE_OPTIONS = [
  { value: "ALL", label: "All" },
  { value: "SALES", label: "Sales" },
  { value: "RETURNS", label: "Returns" },
] as const;

const SORTS: readonly LedgerSort[] = ["occurred_at", "number", "total", "customer"];

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** One badge's text and colour. Colour is never the only signal: the label always carries it. */
export type Badge = {
  label: string;
  color: "default" | "primary" | "success" | "warning" | "error" | "info";
};

/** The state badge a row or a detail shows (PRD §1, §14). */
export function stateBadge(state: string): Badge {
  switch (state) {
    case "COMPLETED":
      return { label: "Completed", color: "success" };
    case "VOIDED":
      return { label: "Voided", color: "error" };
    case "PARTIALLY RETURNED":
      return { label: "Partially returned", color: "warning" };
    case "RETURNED":
      return { label: "Returned", color: "info" };
    case "RETURN":
      return { label: "Return", color: "primary" };
    default:
      // A state the server adds later still renders as text rather than an empty badge.
      return { label: state, color: "default" };
  }
}

/** The body of the request a filter set makes (§5.1). */
export function toQuery(filters: LedgerFilters): LedgerQuery {
  const digits = searchDigits(filters.q);
  const customer = filters.customer.trim();
  return {
    // A term with no digits cannot match a number; the server answers an empty result rather than
    // scanning, so the term goes out as typed and the screen shows "no match" (decision S6).
    q: filters.q.trim() === "" ? null : digits === "" ? filters.q.trim() : digits,
    session: toInt(filters.session),
    // `date` and the range are mutually exclusive: the reader keeps one, so the request never
    // carries both and the server's own 400 stays a bug report rather than a normal answer.
    date: filters.date === "" ? null : filters.date,
    dateFrom: filters.date !== "" || filters.dateFrom === "" ? null : filters.dateFrom,
    dateTo: filters.date !== "" || filters.dateTo === "" ? null : filters.dateTo,
    payment: filters.payment === "" ? null : filters.payment,
    state: filters.state === "" || filters.state === "ALL" ? null : filters.state,
    customer: customer === "" ? null : customer === WALK_IN ? WALK_IN : toInt(customer),
    cashier: toInt(filters.cashier),
    type: filters.type === "" || filters.type === "ALL" ? null : filters.type,
    sort: filters.sort,
    page: filters.page,
  };
}

/** The digits of a search term: `RET-45` and `000045` both read `45` (PRD §5, decision S6). */
export function searchDigits(term: string): string {
  return term.replace(/\D/g, "");
}

/** `6 Dec 2026` from a `YYYY-MM-DD` filter value, without touching a `Date` or the device clock. */
export function dayLabel(day: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day.trim());
  if (!match) {
    return day;
  }
  const [, year = "", month = "", date = ""] = match;
  const name = MONTHS[Number(month) - 1];
  return name ? `${Number(date)} ${name} ${year}` : day;
}

/** The Session filter's option text: `S-000012 · 06:12–22:40 · POSTED` (PRD §6). */
export function sessionOptionLabel(option: SessionOption): string {
  const opened = formatShopTime(option.opened_at);
  const closed = option.closed_at === null ? "" : formatShopTime(option.closed_at);
  return `${option.ref} · ${opened}–${closed} · ${option.state}`;
}

/** The session a row shows, with the `OPEN` badge while it is unposted (PRD §1). */
export function isOpenSession(state: string): boolean {
  return state === "OPEN";
}

/** True when a row's total is a negative amount — a return's refunded money (PRD §UI). */
export function isNegativeMoney(amount: string): boolean {
  return amount.trim().startsWith("-");
}

/**
 * One page of the list read back from the URL.
 *
 * A URL that carries both a single date and a range is a hand-edited bookmark rather than something
 * this screen produces; the single date wins, because the server refuses the pair and a screen
 * that sent it would show a 400 instead of a list.
 */
export function readFilters(params: URLSearchParams): LedgerFilters {
  const date = (params.get("date") ?? "").trim();
  const sort = (params.get("sort") ?? "").trim().toLowerCase();
  const page = Number.parseInt((params.get("page") ?? "1").trim(), 10);
  return {
    q: params.get("q") ?? "",
    session: (params.get("session") ?? "").trim(),
    date,
    dateFrom: date === "" ? (params.get("date_from") ?? "").trim() : "",
    dateTo: date === "" ? (params.get("date_to") ?? "").trim() : "",
    payment: (params.get("payment") ?? "").trim().toUpperCase().replace(" ", "_"),
    state: (params.get("state") ?? "").trim().toUpperCase(),
    customer: (params.get("customer") ?? "").trim().toUpperCase().replace("-", "_"),
    cashier: (params.get("cashier") ?? "").trim(),
    type: (params.get("type") ?? "").trim().toUpperCase(),
    sort: SORTS.includes(sort as LedgerSort) ? (sort as LedgerSort) : "occurred_at",
    page: Number.isFinite(page) && page > 0 ? page : 1,
  };
}

/**
 * The URL after one filter changed — and always back to page 1.
 *
 * PRD §4 is the reason: a filter that leaves the pager on page 4 shows an empty list for a narrowed
 * set, and the footer would describe a different set than the rows above it. The single date and
 * the range clear each other here, so no ordering of clicks can put both in the URL.
 */
export function withFilter(
  params: URLSearchParams,
  key: LedgerFilterKey,
  value: string | null,
): URLSearchParams {
  const next = new URLSearchParams(params);
  if (value === null || value === "") {
    next.delete(key);
  } else {
    next.set(key, value);
  }
  if (key === "date" && value) {
    next.delete("date_from");
    next.delete("date_to");
  }
  if ((key === "date_from" || key === "date_to") && value) {
    next.delete("date");
  }
  if (key !== "page") {
    next.delete("page");
  }
  return next;
}

/** One active filter as a removable chip: what it is called, and what clearing it clears. */
export type FilterChip = { key: LedgerFilterKey; label: string; value: string | null };

/**
 * The chips above the table: one per filter that is actually narrowing the list (PRD §6).
 *
 * `session` and `customer`/`cashier` are shown by their name rather than their id, because an id is
 * not something an operator can check — the lookups are the options the filter bar already read.
 */
export function filterChips(
  filters: LedgerFilters,
  lookups: {
    sessions?: readonly SessionOption[];
    customers?: ReadonlyMap<number, string>;
    staff?: readonly { id: number; name: string }[];
  } = {},
): FilterChip[] {
  const chips: FilterChip[] = [];
  if (filters.q.trim() !== "") {
    chips.push({ key: "q", label: `Search: ${filters.q.trim()}`, value: null });
  }
  if (filters.session !== "") {
    const option = lookups.sessions?.find((row) => String(row.id) === filters.session);
    chips.push({
      key: "session",
      label: `Session: ${option?.ref ?? filters.session}`,
      value: null,
    });
  }
  if (filters.date !== "") {
    chips.push({ key: "date", label: `Date: ${dayLabel(filters.date)}`, value: null });
  }
  if (filters.dateFrom !== "") {
    chips.push({ key: "date_from", label: `From: ${dayLabel(filters.dateFrom)}`, value: null });
  }
  if (filters.dateTo !== "") {
    chips.push({ key: "date_to", label: `To: ${dayLabel(filters.dateTo)}`, value: null });
  }
  if (filters.payment !== "") {
    const option = PAYMENT_OPTIONS.find((row) => row.value === filters.payment);
    chips.push({ key: "payment", label: `Payment: ${option?.label ?? filters.payment}`, value: null });
  }
  if (filters.state !== "" && filters.state !== "ALL") {
    chips.push({ key: "state", label: `State: ${stateBadge(filters.state).label}`, value: null });
  }
  if (filters.customer !== "") {
    const name =
      filters.customer === WALK_IN
        ? "Walk-in"
        : (lookups.customers?.get(Number(filters.customer)) ?? filters.customer);
    chips.push({ key: "customer", label: `Customer: ${name}`, value: null });
  }
  if (filters.cashier !== "") {
    const staff = lookups.staff?.find((row) => String(row.id) === filters.cashier);
    chips.push({ key: "cashier", label: `Cashier: ${staff?.name ?? filters.cashier}`, value: null });
  }
  if (filters.type !== "" && filters.type !== "ALL") {
    const option = TYPE_OPTIONS.find((row) => row.value === filters.type);
    chips.push({ key: "type", label: `Type: ${option?.label ?? filters.type}`, value: null });
  }
  return chips;
}

/**
 * How many of the five filters behind **Advanced** are narrowing the list (spec §7, PRD §6).
 *
 * The count is what the button says — `Advanced (2)` — so a collapsed card never hides that the
 * list is narrowed, and it is also what decides whether the region opens with the URL. The single
 * date and its range are mutually exclusive, so `readFilters` has already emptied the loser.
 */
export function advancedFilterCount(filters: LedgerFilters): number {
  return [filters.session, filters.dateFrom, filters.dateTo, filters.customer, filters.cashier].filter(
    (value) => value.trim() !== "",
  ).length;
}

/** True when anything narrows the list — the difference between the two empty states (PRD §1). */
export function hasFilters(filters: LedgerFilters): boolean {
  return filterChips(filters).length > 0;
}

/** The pager's position: `Rows 1–25 of 148` and `Page 1 of 6` (PRD §4). */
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

/** What the sale detail's action bar offers, decided once (§7, PRD §7; spec §5.5). */
export type HandoffAction =
  | { kind: "VOID"; url: string }
  | { kind: "RETURN"; url: string | null; disabled: boolean; reason: string | null }
  | { kind: "NONE"; reason: string | null };

/**
 * The action bar's rule: the server decides, the role only decides whether Return exists at all.
 *
 * - `VOID` is the server's answer for a sale in the open session and is shown to every role.
 * - `RETURN` is manager/admin only. A posted sale with no open session answers no action **with
 *   the sentence that says so**, which the bar renders as a disabled Return — PRD §7's own
 *   wording. A cashier's payload never carries Return, and the bar does not render one either, so
 *   the refusal is absent from the DOM rather than merely disabled (spec §6).
 * - Anything else (a voided sale) carries the server's sentence and no action.
 */
export function handoffAction(
  probe: Handoff,
  role: string,
  sessionState: string,
): HandoffAction {
  if (probe.action === "VOID" && probe.url !== null) {
    return { kind: "VOID", url: probe.url };
  }
  const staff = role === "MANAGER" || role === "ADMIN";
  if (probe.action === "RETURN" && staff && probe.url !== null) {
    return { kind: "RETURN", url: probe.url, disabled: false, reason: null };
  }
  if (staff && sessionState === "POSTED") {
    // A posted sale a manager may return once a session is open: disabled, with the reason.
    return {
      kind: "RETURN",
      url: probe.url,
      disabled: probe.url === null,
      reason: probe.reason,
    };
  }
  return { kind: "NONE", reason: probe.reason };
}

/** One query value as a whole number, or `null` when the filter is absent. */
function toInt(value: string): number | null {
  if (value.trim() === "") {
    return null;
  }
  const parsed = Number.parseInt(value, 10);
  return Number.isFinite(parsed) ? parsed : null;
}
