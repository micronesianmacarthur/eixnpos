/**
 * The customers slice's network contract (customers spec §2–§4; PRD §1–§9).
 *
 * Every shape is what `customers.serializers` emits and what the sales manager's purchase read
 * emits: money is a 2dp **string**, every timestamp carries the shop offset, and `version` is the
 * optimistic-locking token a PATCH echoes back. The credit figures (`credit_limit`,
 * `credit_balance`, `available_credit`) and the owner panel's totals are the server's numbers —
 * this module renders them and never integrates a balance itself (frontend.md §5).
 *
 * The purchase history is deliberately *not* a customers route: it reads the sales tables, so it
 * is served at `/api/sales-manager/customers/{id}/purchases` (customers spec §4).
 */

import { apiFetch } from "../api/client";
import type { Page } from "../api/page";

// ------------------------------------------------------------------------------------ the record

export type CustomerStatus = "ACTIVE" | "ARCHIVED";

/** One row of `/api/customers` (PRD §5): identity, credit columns and the owner badge. */
export type CustomerRow = {
  id: number;
  name: string;
  email: string | null;
  phone: string | null;
  credit_enabled: boolean;
  /** 2dp money strings; `"0.00"` when the profile is disabled and the screen prints "—". */
  credit_limit: string;
  credit_balance: string;
  available_credit: string;
  is_owner: boolean;
  is_active: boolean;
  status: CustomerStatus;
  version: number;
};

/** `GET /api/customers/{id}` — the record itself, plus the PRD §1.3 duplicate notice. */
export type CustomerDetail = CustomerRow & {
  address: string | null;
  initial_balance_set_at: string | null;
  created_at: string;
  updated_at: string;
  /** A non-blocking name warning on a create or rename; `null` on a plain read. */
  duplicate_warning: string | null;
};

/** The list's filters and sort: name search, status/owner/credit, the three PRD sorts (§5). */
export type CustomerRequest = {
  search?: string;
  status?: "active" | "archived" | "all";
  owner?: boolean;
  credit?: boolean;
  sort?: "name" | "updated" | "balance";
  page?: number;
  page_size?: number;
};

/** `GET /api/customers` — the list, 25 per page, active by name unless filtered (spec §4). */
export function fetchCustomerPage(request: CustomerRequest): Promise<Page<CustomerRow>> {
  return apiFetch<Page<CustomerRow>>(`/customers${queryString(request)}`);
}

/** `GET /api/customers/{id}` — the detail screen's record read (§4). */
export function fetchCustomer(id: number): Promise<CustomerDetail> {
  return apiFetch<CustomerDetail>(`/customers/${id}`);
}

// --------------------------------------------------------------------------------------- writes

/**
 * The writable customer fields, as the form holds them: strings exactly as typed.
 *
 * `initial_balance` exists only on a create (PRD §2.3); `credit_limit` is sent only when the
 * profile is enabled, so disabling clears the stored limit the way §2.5 requires.
 */
export type CustomerDraft = {
  name: string;
  email: string;
  phone: string;
  address: string;
  credit_enabled: boolean;
  credit_limit: string;
  initial_balance: string;
};

/** `POST /api/customers` — create, keyed so a double submit writes one row (§4, §11). */
export function createCustomer(
  draft: CustomerDraft,
  idempotencyKey: string,
): Promise<CustomerDetail> {
  return apiFetch<CustomerDetail>("/customers", {
    method: "POST",
    body: createPayload(draft),
    idempotencyKey,
  });
}

/** `PATCH /api/customers/{id}` — edit under optimistic locking; a credit change needs a reason. */
export function updateCustomer(
  id: number,
  draft: CustomerDraft,
  version: number,
  reason: string,
): Promise<CustomerDetail> {
  return apiFetch<CustomerDetail>(`/customers/${id}`, {
    method: "PATCH",
    body: { ...editPayload(draft), version, ...(reason.trim() === "" ? {} : { reason }) },
  });
}

/** `POST /api/customers/{id}/archive` — `{reason}`; a balance or the owner flag refuses it. */
export function archiveCustomer(id: number, reason: string): Promise<CustomerDetail> {
  return apiFetch<CustomerDetail>(`/customers/${id}/archive`, {
    method: "POST",
    body: { reason },
  });
}

/** `POST /api/customers/{id}/restore` — `{reason}`; reactivates, never restores the flag. */
export function restoreCustomer(id: number, reason: string): Promise<CustomerDetail> {
  return apiFetch<CustomerDetail>(`/customers/${id}/restore`, {
    method: "POST",
    body: { reason },
  });
}

/** `POST /api/customers/{id}/owner` — set or clear the single owner flag (PRD §3.2, §3.3). */
export function setOwnerFlag(
  id: number,
  owner: boolean,
  reason: string,
): Promise<CustomerDetail> {
  return apiFetch<CustomerDetail>(`/customers/${id}/owner`, {
    method: "POST",
    body: { owner, ...(reason.trim() === "" ? {} : { reason }) },
  });
}

// ------------------------------------------------------------------------------------ the panels

/** One account-ledger row with the balance the server stored when it wrote it (PRD §6.4). */
export type ActivityRow = {
  id: number;
  at: string;
  kind: "CHARGE" | "PAYMENT" | "SETTLEMENT" | "REVERSAL" | string;
  amount: string;
  direction: "DEBIT" | "CREDIT" | string;
  balance_after: string;
  running_balance: string;
  reference: string | null;
  payment_id: number | null;
  payment_reference: string | null;
  sale_id: number | null;
};

/** `GET /api/customers/{id}/activity` — newest first, `?order=asc` for reconciliation (§4). */
export function fetchActivity(
  id: number,
  page: number,
  order: "desc" | "asc" = "desc",
): Promise<Page<ActivityRow>> {
  return apiFetch<Page<ActivityRow>>(
    `/customers/${id}/activity?page=${page}&order=${order}`,
  );
}

/** One immutable payment receipt (PRD §4.4): its `PAY-` reference and the balance it left. */
export type PaymentRow = {
  id: number;
  number: number;
  /** `PAY-000007` — the one rendering of the sequence, made by the server. */
  reference: string;
  customer_id: number;
  customer_name: string;
  amount: string;
  method: "CASH" | "CARD" | "CHEQUE" | string;
  note: string | null;
  operator_id: number;
  operator_name: string;
  at: string;
  balance_after: string;
};

/** `GET /api/customers/{id}/payments` — the receipts, newest first, paged (§4). */
export function fetchPayments(id: number, page: number): Promise<Page<PaymentRow>> {
  return apiFetch<Page<PaymentRow>>(`/customers/${id}/payments?page=${page}`);
}

/** `POST /api/customers/{id}/payments` — Pay on account; answers the immutable receipt (§4.3). */
export function recordPayment(
  id: number,
  amount: string,
  method: PaymentRow["method"],
  note: string,
  idempotencyKey: string,
): Promise<PaymentRow> {
  return apiFetch<PaymentRow>(`/customers/${id}/payments`, {
    method: "POST",
    body: { amount, method, note },
    idempotencyKey,
  });
}

/** One owner contribution as the panel lists it (PRD §3.5). */
export type OwnerContribution = {
  id: number;
  reference: string;
  amount: string;
  remaining: string;
  at: string;
  receiving_id: number;
  receiving_reference: string | null;
  supplier_name: string;
  operator_id: number;
  operator_name: string;
};

/** One immutable settlement application (PRD §3.5, §3.6). */
export type OwnerSettlement = {
  id: number;
  contribution_id: number;
  contribution_reference: string;
  amount: string;
  operator_id: number;
  operator_name: string;
  at: string;
};

/** `GET /api/customers/{id}/owner` — charge balance, unapplied total, rows and history (§4). */
export type OwnerPanel = {
  customer: CustomerDetail;
  owner_charge_balance: string;
  unapplied_contribution_total: string;
  contributions: OwnerContribution[];
  settlements: OwnerSettlement[];
};

export function fetchOwnerPanel(id: number): Promise<OwnerPanel> {
  return apiFetch<OwnerPanel>(`/customers/${id}/owner`);
}

/** What `POST /api/contributions/{id}/settle` answers: the immutable application (inventory §7). */
export type SettlementApplied = {
  id: number;
  contribution_id: number;
  contribution_reference: string;
  amount: string;
  operator_id: number;
  operator_name: string;
  at: string;
};

/** `POST /api/contributions/{id}/settle` — manager/admin only, keyed (§4, inventory spec §7). */
export function settleContribution(
  contributionId: number,
  amount: string,
  idempotencyKey: string,
): Promise<SettlementApplied> {
  return apiFetch<SettlementApplied>(`/contributions/${contributionId}/settle`, {
    method: "POST",
    body: { amount },
    idempotencyKey,
  });
}

/** One immutable customer-audit row; manager/admin only (PRD §6.6, §9). */
export type CustomerAuditEntry = {
  id: number;
  at: string;
  actor_id: number;
  actor_name: string;
  action: string;
  field: string | null;
  old_value: string | null;
  new_value: string | null;
  reason: string | null;
};

/** `GET /api/customers/{id}/audit` — the append-only history, newest first, paged (§4). */
export function fetchCustomerAudit(
  id: number,
  page: number,
): Promise<Page<CustomerAuditEntry>> {
  return apiFetch<Page<CustomerAuditEntry>>(`/customers/${id}/audit?page=${page}`);
}

/** One completed sale on the customer's history, from the sales manager's read (§4). */
export type PurchaseRow = {
  number: string;
  occurred_at: string;
  session: { ref: string; state: string };
  /** The operator's display name, printed as-is (PRD §6.5). */
  cashier: string;
  /** How many lines the sale carried — the server's count, never derived here (PRD §6.5). */
  line_count: number;
  total: string;
  /** The tender methods as the server labels them, in the order taken: `["CASH", "ON ACCOUNT"]`. */
  payments: string[];
  state: string;
  returned_value: string;
};

/** `GET /api/sales-manager/customers/{id}/purchases` — completed sales, newest first (§4). */
export function fetchPurchases(id: number, page: number): Promise<Page<PurchaseRow>> {
  return apiFetch<Page<PurchaseRow>>(`/sales-manager/customers/${id}/purchases?page=${page}`);
}

/** `GET /api/settings/defaults` — the global default credit limit for the create prefill (§2.2). */
export type Defaults = {
  default_margin: string;
  default_credit_limit: string;
  version: number;
};

export function fetchDefaults(): Promise<Defaults> {
  return apiFetch<Defaults>("/settings/defaults");
}

// --------------------------------------------------------------------------------------- helpers

/** The create body: identity, contact, and the profile — with the initial balance (§2.3). */
function createPayload(draft: CustomerDraft): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    name: draft.name,
    email: draft.email,
    phone: draft.phone,
    address: draft.address,
    credit_enabled: draft.credit_enabled,
  };
  if (draft.credit_enabled) {
    payload.credit_limit = draft.credit_limit;
    if (draft.initial_balance.trim() !== "") {
      payload.initial_balance = draft.initial_balance;
    }
  }
  return payload;
}

/** The edit body: no initial balance (creation only, PRD §2.3) and the limit only while enabled. */
function editPayload(draft: CustomerDraft): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    name: draft.name,
    email: draft.email,
    phone: draft.phone,
    address: draft.address,
    credit_enabled: draft.credit_enabled,
  };
  // Disabling clears the stored limit on the server; sending one with it is a refusal (§2.5).
  if (draft.credit_enabled) {
    payload.credit_limit = draft.credit_limit;
  }
  return payload;
}

/** The query string a list request makes: absent filters are absent, not empty (README §6). */
function queryString(request: CustomerRequest): string {
  const params = new URLSearchParams();
  const pairs: [string, string | number | boolean | undefined][] = [
    ["search", request.search],
    ["status", request.status],
    ["owner", request.owner],
    ["credit", request.credit],
    ["sort", request.sort],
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
