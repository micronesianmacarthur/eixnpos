/**
 * The customers screens' rules, separated from their rendering (customers PRD §1–§9; spec §4).
 *
 * Everything here is a pure function of URL state, the server's payloads and the caller's role:
 * the filter and sort vocabulary, the form's draft and its client-side checks, the credit card's
 * eligibility predicate, the payment method list the role may offer, the ledger's sign and kind
 * labels, and the audit vocabulary. No function computes a balance, an available credit or a
 * running total — those are the server's figures, rendered as they arrive (frontend.md §5).
 */

import Big from "big.js";

import { parseMoney } from "../money/money";
import type {
  ActivityRow,
  CustomerDetail,
  CustomerDraft,
  CustomerRequest,
  CustomerRow,
  OwnerPanel,
} from "./api";

/** The trade roles that may write a customer (PRD "Users and permissions"). */
export function canWrite(role: string | undefined): boolean {
  return role === "MANAGER" || role === "ADMIN";
}

// ------------------------------------------------------------------------------- the list filters

export const STATUS_OPTIONS: readonly {
  value: "" | "active" | "archived" | "all";
  label: string;
}[] = [
  { value: "active", label: "Active" },
  { value: "archived", label: "Archived" },
  { value: "all", label: "All" },
];

/** The owner filter: absent means either (PRD §5). */
export const OWNER_OPTIONS: readonly { value: "" | "true" | "false"; label: string }[] = [
  { value: "", label: "Any owner flag" },
  { value: "true", label: "Owner only" },
  { value: "false", label: "Not the owner" },
];

/** The credit filter: absent means either (PRD §5). */
export const CREDIT_OPTIONS: readonly { value: "" | "true" | "false"; label: string }[] = [
  { value: "", label: "Any credit profile" },
  { value: "true", label: "Credit enabled" },
  { value: "false", label: "No credit profile" },
];

/** The three sorts of PRD §5, name first as the default. */
export const SORT_OPTIONS: readonly {
  value: "name" | "updated" | "balance";
  label: string;
}[] = [
  { value: "name", label: "Name A–Z" },
  { value: "updated", label: "Last updated" },
  { value: "balance", label: "Balance" },
];

export type CustomerFilterKey =
  | "search"
  | "status"
  | "owner"
  | "credit"
  | "sort"
  | "page";

export type CustomerFilters = {
  search: string;
  status: "active" | "archived" | "all";
  owner: "" | "true" | "false";
  credit: "" | "true" | "false";
  sort: "name" | "updated" | "balance";
  page: number;
};

/** The URL's filters, normalised against the server's own vocabularies (spec §4). */
export function readFilters(params: URLSearchParams): CustomerFilters {
  const status = (params.get("status") ?? "active").trim().toLowerCase();
  const owner = (params.get("owner") ?? "").trim().toLowerCase();
  const credit = (params.get("credit") ?? "").trim().toLowerCase();
  const sort = (params.get("sort") ?? "name").trim().toLowerCase();
  const page = Number.parseInt((params.get("page") ?? "1").trim(), 10);
  return {
    search: (params.get("search") ?? "").trim(),
    status: status === "archived" || status === "all" ? status : "active",
    owner: owner === "true" || owner === "false" ? owner : "",
    credit: credit === "true" || credit === "false" ? credit : "",
    sort: sort === "updated" || sort === "balance" ? sort : "name",
    page: Number.isFinite(page) && page > 0 ? page : 1,
  };
}

/** The request the filters make; a tri-state flag is omitted rather than sent as "either". */
export function toListQuery(filters: CustomerFilters): CustomerRequest {
  return {
    search: filters.search === "" ? undefined : filters.search,
    status: filters.status,
    owner: filters.owner === "" ? undefined : filters.owner === "true",
    credit: filters.credit === "" ? undefined : filters.credit === "true",
    sort: filters.sort,
    page: filters.page,
    page_size: 25,
  };
}

/** Set or clear one filter, resetting the page whenever it is not the page itself. */
export function withFilter(
  params: URLSearchParams,
  key: CustomerFilterKey,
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

// -------------------------------------------------------------------------------- the credit card

/** The credit card's eligibility hint: enabled and something left to spend (PRD §6.2). */
export function onAccountEligible(row: Pick<CustomerRow, "credit_enabled" | "available_credit">): boolean {
  return row.credit_enabled && new Big(row.available_credit).gt(0);
}

/** "—" when the profile is disabled; the money string otherwise (PRD §5). */
export function creditCell(enabled: boolean, value: string): string | null {
  return enabled ? value : null;
}

// ------------------------------------------------------------------------------------ the form

/** A blank form: no credit profile, as PRD §2.1 defaults. */
export function emptyDraft(): CustomerDraft {
  return {
    name: "",
    email: "",
    phone: "",
    address: "",
    credit_enabled: false,
    credit_limit: "",
    initial_balance: "",
  };
}

/** A row's editable values; the balance and the flag's own actions are not part of the form. */
export function draftFrom(detail: CustomerDetail): CustomerDraft {
  return {
    name: detail.name,
    email: detail.email ?? "",
    phone: detail.phone ?? "",
    address: detail.address ?? "",
    credit_enabled: detail.credit_enabled,
    credit_limit: detail.credit_enabled ? detail.credit_limit : "",
    initial_balance: "",
  };
}

/** True when the draft would change the credit profile, which is what needs a reason (§9). */
export function creditChanged(draft: CustomerDraft, row: CustomerDetail): boolean {
  if (draft.credit_enabled !== row.credit_enabled) {
    return true;
  }
  if (!draft.credit_enabled) {
    return false;
  }
  const typed = draft.credit_limit.trim();
  if (typed === "" || !/^-?\d{1,10}(?:\.\d{1,2})?$/.test(typed)) {
    return false;
  }
  return !parseMoney(typed).eq(parseMoney(row.credit_limit));
}

/** The server's own field rules (spec §1), checked before the round trip with its wording. */
export function validateDraft(
  draft: CustomerDraft,
  mode: "create" | "edit",
): Record<string, string> {
  const errors: Record<string, string> = {};
  const name = draft.name.trim();
  if (name === "") {
    errors.name = "Name is required.";
  } else if (name.length > 150) {
    errors.name = "Name must be 150 characters or fewer.";
  }
  if (draft.email.trim() !== "" && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(draft.email.trim())) {
    errors.email = "Enter a valid email address.";
  }
  if (draft.credit_enabled) {
    const limit = draft.credit_limit.trim();
    if (limit === "") {
      errors.credit_limit = "Enter a credit limit greater than zero.";
    } else if (!/^\d{1,10}(?:\.\d{1,2})?$/.test(limit) || new Big(limit).lte(0)) {
      errors.credit_limit = "Enter a credit limit greater than zero.";
    }
  }
  if (mode === "create" && draft.initial_balance.trim() !== "") {
    const balance = draft.initial_balance.trim();
    if (!/^\d{1,10}(?:\.\d{1,2})?$/.test(balance)) {
      errors.initial_balance = "Enter a whole amount.";
    } else if (draft.credit_enabled && draft.credit_limit.trim() !== "") {
      if (new Big(balance).gt(new Big(draft.credit_limit.trim()))) {
        errors.initial_balance = "The initial balance cannot exceed the credit limit.";
      }
    }
  }
  return errors;
}

// ------------------------------------------------------------------------------------- payments

/** The methods the role may offer: cheque stays manager/admin-only (PRD §4.2). */
export function paymentMethods(staff: boolean): readonly { value: string; label: string }[] {
  const methods = [
    { value: "CASH", label: "Cash" },
    { value: "CARD", label: "Card" },
  ];
  return staff ? [...methods, { value: "CHEQUE", label: "Cheque" }] : methods;
}

/** Pay on account needs an active, credit-enabled customer with something owed (PRD §4.1). */
export function canTakePayment(detail: CustomerDetail): boolean {
  return (
    detail.is_active &&
    detail.credit_enabled &&
    new Big(detail.credit_balance).gt(0)
  );
}

// ------------------------------------------------------------------------------------ the ledger

/** The four activity kinds, in the PRD's words (PRD §6.4). */
export function activityKindLabel(kind: string): string {
  switch (kind) {
    case "CHARGE":
      return "On account charge";
    case "PAYMENT":
      return "Payment";
    case "SETTLEMENT":
      return "Owner settlement";
    case "REVERSAL":
      return "Credit reversal";
    default:
      return kind;
  }
}

/** The sign a ledger row carries: a debit raises the balance, a credit lowers it (PRD §6.4). */
export function activitySign(direction: string): "+" | "−" {
  return direction === "CREDIT" ? "−" : "+";
}

/** One purchase state's badge, text first (PRD §6.5; frontend.md §7). */
export function purchaseStateBadge(state: string): {
  label: string;
  color: "success" | "warning" | "error" | "default" | "info";
} {
  switch (state) {
    case "COMPLETED":
      return { label: "Completed", color: "success" };
    case "VOIDED":
      return { label: "Voided", color: "error" };
    case "PARTIALLY RETURNED":
      return { label: "Partially returned", color: "warning" };
    case "RETURNED":
      return { label: "Returned", color: "warning" };
    case "RETURN":
      return { label: "Return", color: "info" };
    default:
      return { label: state, color: "default" };
  }
}

// --------------------------------------------------------------------------------------- audit

/** The audit vocabulary the trail prints; the action column is a word, not a code (PRD §9). */
export function auditActionLabel(action: string): string {
  switch (action) {
    case "created":
      return "Created";
    case "updated":
      return "Updated";
    case "archived":
      return "Archived";
    case "restored":
      return "Restored";
    case "owner_set":
      return "Owner flag set";
    case "owner_cleared":
      return "Owner flag cleared";
    default:
      return action;
  }
}

/** The field names the trail prints, humanised where the column name is a code. */
export function auditFieldLabel(field: string | null): string {
  if (field === null || field === "") {
    return "—";
  }
  switch (field) {
    case "credit_enabled":
      return "Credit profile";
    case "credit_limit":
      return "Credit limit";
    case "credit_balance":
      return "Credit balance";
    case "is_owner":
      return "Owner flag";
    default:
      return field;
  }
}

// --------------------------------------------------------------------------------- owner panel

/** The owner panel's two blocking figures, as the screen explains them (PRD §3.3). */
export function ownerSettlementSummary(panel: OwnerPanel): {
  chargeBalance: string;
  unapplied: string;
} {
  return {
    chargeBalance: panel.owner_charge_balance,
    unapplied: panel.unapplied_contribution_total,
  };
}

/** A contribution's remaining amount as a positive figure (the server may send "0.00"). */
export function hasRemainder(remaining: string): boolean {
  return new Big(remaining).gt(0);
}

/** A ledger row's amount, sign included, for the activity table. */
export function signedAmount(row: ActivityRow): string {
  return `${activitySign(row.direction)}${row.amount}`;
}
