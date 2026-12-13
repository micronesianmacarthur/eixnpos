/**
 * Fixtures for the users screens, shaped exactly as `users.serializers` emits them.
 *
 * The list rows omit PIN, password and lockout state (the serializer does too); the detail adds
 * `credentials` as state only. Timestamps carry an offset and are printed as they arrive.
 */

import type { Page } from "../api/page";
import type { StaffDetail, StaffRow, UserAuditEntry } from "../users/api";

export function page<T>(rows: T[], overrides: Partial<Page<T>> = {}): Page<T> {
  const count = overrides.count ?? rows.length;
  const pageSize = overrides.page_size ?? 25;
  return {
    count,
    page: overrides.page ?? 1,
    page_size: pageSize,
    pages: overrides.pages ?? Math.max(Math.ceil(count / pageSize), 1),
    results: rows,
  };
}

export const CASHIER_ROW: StaffRow = {
  id: 3,
  display_name: "CARL CASHIER",
  username: "carl.cashier",
  role: "CASHIER",
  status: "ACTIVE",
  email: "",
  phone: "555-0103",
  last_sign_in: "2026-12-12T09:15:00+11:00",
  version: 2,
};

export const MANAGER_ROW: StaffRow = {
  id: 2,
  display_name: "MARY MANAGER",
  username: "mary.manager",
  role: "MANAGER",
  status: "ACTIVE",
  email: "MARY@EXAMPLE.COM",
  phone: "",
  last_sign_in: null,
  version: 5,
};

export const ADMIN_ROW: StaffRow = {
  id: 1,
  display_name: "ADA ADMIN",
  username: "ada.admin",
  role: "ADMIN",
  status: "ACTIVE",
  email: "ada@example.com",
  phone: "",
  last_sign_in: "2026-12-13T08:00:00+11:00",
  version: 1,
};

export const ARCHIVED_ROW: StaffRow = {
  id: 7,
  display_name: "DAN RETIRED",
  username: "dan.retired",
  role: "CASHIER",
  status: "ARCHIVED",
  email: "",
  phone: "",
  last_sign_in: "2026-11-01T10:00:00+11:00",
  version: 4,
};

export const STAFF_PAGE = page([ADMIN_ROW, MANAGER_ROW, CASHIER_ROW]);

export function staffDetail(overrides: Partial<StaffDetail> = {}): StaffDetail {
  return {
    ...CASHIER_ROW,
    created: "2026-11-02T08:00:00+11:00",
    updated: "2026-12-13T14:00:00+11:00",
    credentials: {
      password: {
        set: true,
        changed_at: "2026-12-01T11:30:00+11:00",
        changed_by: { id: 2, display_name: "MARY MANAGER", username: "mary.manager", self: false },
      },
      pin: { set: true, changed_at: null, changed_by: null },
      must_change_password: true,
      lockout: { locked: false, locked_until: null, minutes_remaining: null },
    },
    ...overrides,
  };
}

export const CASHIER_DETAIL = staffDetail();
export const MANAGER_DETAIL = staffDetail({ ...MANAGER_ROW });
export const ADMIN_DETAIL = staffDetail({ ...ADMIN_ROW });
export const LOCKED_DETAIL = staffDetail({
  credentials: {
    ...CASHIER_DETAIL.credentials,
    lockout: {
      locked: true,
      locked_until: "2026-12-13T14:10:00+11:00",
      minutes_remaining: 7,
    },
  },
});

/** One trail row: a master change, then an auth event, as the API orders them. */
export const AUDIT_ENTRIES: UserAuditEntry[] = [
  {
    id: 12,
    at: "2026-12-13T12:00:00+11:00",
    actor: { id: 2, display_name: "MARY MANAGER", username: "mary.manager", status: "ACTIVE" },
    category: "AUTH",
    action: "sign_in",
    field: null,
    old_value: null,
    new_value: null,
    reason: null,
    client_ip: "10.0.0.12",
  },
  {
    id: 11,
    at: "2026-12-12T17:40:00+11:00",
    actor: { id: 1, display_name: "ADA ADMIN", username: "ada.admin", status: "ACTIVE" },
    category: "MASTER",
    action: "updated",
    field: "phone",
    old_value: "555-0103",
    new_value: "555-0199",
    reason: null,
    client_ip: null,
  },
];

export const AUDIT_PAGE = page(AUDIT_ENTRIES);
