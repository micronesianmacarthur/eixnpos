/**
 * The users slice's network contract (users spec §4; PRD §5).
 *
 * Every shape is what `users.serializers` emits. The list deliberately omits PIN, password and
 * lockout state, so this module cannot render them by accident; the detail reports credential
 * *state* — when each was last set and by whom — and never a value, because none is stored
 * anywhere recoverable (PRD §7). A reset's response therefore carries the account again and
 * nothing of what was typed into it.
 *
 * Timestamps are the strings the API rendered. `users`' serializers use DRF's plain
 * `DateTimeField`, so they carry a `Z`/offset but not the shop offset; the screen prints them
 * as they arrive rather than converting them (frontend.md §5).
 */

import { apiFetch } from "../api/client";
import type { Page } from "../api/page";

export type Role = "CASHIER" | "MANAGER" | "ADMIN";
export type UserStatus = "ACTIVE" | "ARCHIVED";

/** One staff-list row (PRD §5.1), column for column. */
export type StaffRow = {
  id: number;
  display_name: string;
  username: string;
  role: Role;
  status: UserStatus;
  /** Empty string rather than `null` when the account has no email (serializer's `CharField`). */
  email: string;
  phone: string;
  /** ISO-8601, or `null` when the account has never signed in. */
  last_sign_in: string | null;
  version: number;
};

/** When one credential was last set and by whom — never what it was set to (PRD §5.2, §7). */
export type CredentialState = {
  set: boolean;
  changed_at: string | null;
  changed_by: {
    id: number;
    display_name: string;
    username: string;
    /** True when the owner changed it themselves. */
    self: boolean;
  } | null;
};

/** The user-detail cards' payload (PRD §5.2). */
export type StaffDetail = StaffRow & {
  created: string;
  updated: string;
  credentials: {
    password: CredentialState;
    pin: CredentialState;
    must_change_password: boolean;
    lockout: {
      locked: boolean;
      locked_until: string | null;
      minutes_remaining: number | null;
    };
  };
};

/** The list's search, role and status filters plus the page (PRD §5.1). */
export type StaffRequest = {
  search?: string;
  role?: Role | "all";
  status?: "active" | "archived" | "all";
  page?: number;
  page_size?: number;
};

/** `GET /api/users` — active accounts by display name unless filtered (spec §4). */
export function fetchStaffPage(request: StaffRequest): Promise<Page<StaffRow>> {
  return apiFetch<Page<StaffRow>>(`/users${queryString(request)}`);
}

/** `GET /api/users/{id}` — the detail screen's read. */
export function fetchStaff(id: number): Promise<StaffDetail> {
  return apiFetch<StaffDetail>(`/users/${id}`);
}

/** The identity fields of a New user form (PRD §1.2's two cards). */
export type NewUserDraft = {
  username: string;
  display_name: string;
  role: Role;
  email: string;
  phone: string;
  password: string;
  pin: string;
};

/** The identity fields an edit may change; the username is not among them (PRD §1.4). */
export type IdentityDraft = {
  display_name: string;
  email: string;
  phone: string;
};

/** `POST /api/users` — keyed so a double submit writes one row (spec §4). */
export function createUser(draft: NewUserDraft, idempotencyKey: string): Promise<StaffDetail> {
  return apiFetch<StaffDetail>("/users", {
    method: "POST",
    body: { ...draft },
    idempotencyKey,
  });
}

/** `PATCH /api/users/{id}` — optimistic locking: the version the form loaded rides along. */
export function updateUser(
  id: number,
  draft: IdentityDraft,
  version: number,
): Promise<StaffDetail> {
  return apiFetch<StaffDetail>(`/users/${id}`, {
    method: "PATCH",
    body: { ...draft, version },
  });
}

/** `POST /api/users/{id}/role` — `{role, reason}`; the reason is required (PRD §7). */
export function setRole(id: number, role: Role, reason: string): Promise<StaffDetail> {
  return apiFetch<StaffDetail>(`/users/${id}/role`, {
    method: "POST",
    body: { role, reason },
  });
}

/** `POST /api/users/{id}/archive` · `/restore` — `{reason}` (PRD §1.5, §1.6). */
export function setActive(
  id: number,
  active: boolean,
  reason: string,
): Promise<StaffDetail> {
  return apiFetch<StaffDetail>(`/users/${id}/${active ? "restore" : "archive"}`, {
    method: "POST",
    body: { reason },
  });
}

/**
 * `POST /api/users/{id}/reset-password` · `/reset-pin` — `{value, reason}`.
 *
 * The new credential is typed by the manager and sent once; the response is the account and
 * does not echo the value (users spec §4). The screen's confirmation says the credential was
 * set and never repeats it.
 */
export function resetCredential(
  id: number,
  kind: "password" | "pin",
  value: string,
  reason: string,
  idempotencyKey: string,
): Promise<StaffDetail> {
  return apiFetch<StaffDetail>(`/users/${id}/${kind === "password" ? "reset-password" : "reset-pin"}`, {
    method: "POST",
    body: { value, reason },
    idempotencyKey,
  });
}

/** One row of an account's trail (PRD §5.4, §7). */
export type UserAuditEntry = {
  id: number;
  at: string;
  actor: {
    id: number;
    display_name: string;
    username: string;
    status: UserStatus;
  };
  category: "MASTER" | "AUTH" | string;
  action: string;
  field: string | null;
  old_value: string | null;
  new_value: string | null;
  reason: string | null;
  client_ip: string | null;
};

export type UserAuditRequest = {
  category?: "MASTER" | "AUTH" | "";
  date_from?: string;
  date_to?: string;
  page?: number;
  page_size?: number;
};

/** `GET /api/users/{id}/audit` — newest first, permission-gated by the reader's role. */
export function fetchUserAudit(
  id: number,
  request: UserAuditRequest,
): Promise<Page<UserAuditEntry>> {
  return apiFetch<Page<UserAuditEntry>>(`/users/${id}/audit${queryString(request)}`);
}

/** `?a=1&b=2`, skipping absent and empty values so the API's own defaults stay in charge. */
function queryString(request: object): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(request)) {
    if (value === undefined || value === null || value === "") {
      continue;
    }
    params.set(key, String(value));
  }
  const query = params.toString();
  return query === "" ? "" : `?${query}`;
}
