/**
 * The users screens' rules, separated from their rendering (users PRD §2.3, §5; spec §4).
 *
 * The authority matrix of PRD §2.3 lives here as predicates, so the list, the detail and the
 * forms omit exactly the actions the server would refuse: a manager acts on cashier and manager
 * accounts only, nobody acts on their own role or archive, and an archived account is read-only
 * until restored. These are affordances — `users.services` re-checks every one (PRD §2.2).
 */

import { formatShopDateTime } from "../time/time";
import type { Role, StaffDetail, StaffRequest, StaffRow, UserStatus } from "./api";

/** The three fixed roles in descending authority (ADR 0001). */
export const ROLE_ORDER: readonly Role[] = ["ADMIN", "MANAGER", "CASHIER"];

export const ROLE_LABEL: Readonly<Record<Role, string>> = {
  ADMIN: "Admin",
  MANAGER: "Manager",
  CASHIER: "Cashier",
};

export const STATUS_LABEL: Readonly<Record<UserStatus, string>> = {
  ACTIVE: "Active",
  ARCHIVED: "Archived",
};

// ---------------------------------------------------------------------------- the authority rules

/** The roles a form may offer: an admin offers all three, a manager the two it may grant. */
export function roleOptionsFor(actorRole: Role | undefined): Role[] {
  if (actorRole === "ADMIN") {
    return ["CASHIER", "MANAGER", "ADMIN"];
  }
  if (actorRole === "MANAGER") {
    return ["CASHIER", "MANAGER"];
  }
  return [];
}

/** A manager manages cashier and manager accounts; an admin manages every account (PRD §2.3). */
export function canManage(actorRole: Role | undefined, targetRole: Role): boolean {
  if (actorRole === "ADMIN") {
    return true;
  }
  return actorRole === "MANAGER" && targetRole !== "ADMIN";
}

/** The actor's own account: no self role change, no self archive (PRD §2.4). */
function isSelf(actorId: number | undefined, targetId: number): boolean {
  return actorId !== undefined && actorId === targetId;
}

/** Identity edits are allowed while the account is active and inside the actor's authority. */
export function canEdit(
  actorRole: Role | undefined,
  target: Pick<StaffRow, "id" | "role" | "status">,
): boolean {
  return target.status === "ACTIVE" && canManage(actorRole, target.role);
}

/** A role change: inside the authority, not your own account, and only on an active account. */
export function canChangeRole(
  actorRole: Role | undefined,
  actorId: number | undefined,
  target: Pick<StaffRow, "id" | "role" | "status">,
): boolean {
  return (
    canEdit(actorRole, target) &&
    !isSelf(actorId, target.id) &&
    roleOptionsFor(actorRole).includes(target.role)
  );
}

/** Archive needs the authority and refuses your own account (PRD §1.5, §2.4). */
export function canArchive(
  actorRole: Role | undefined,
  actorId: number | undefined,
  target: Pick<StaffRow, "id" | "role" | "status">,
): boolean {
  return (
    target.status === "ACTIVE" &&
    canManage(actorRole, target.role) &&
    !isSelf(actorId, target.id)
  );
}

/** Restore follows the same authority matrix as archive (PRD §1.6). */
export function canRestore(
  actorRole: Role | undefined,
  target: Pick<StaffRow, "id" | "role" | "status">,
): boolean {
  return target.status === "ARCHIVED" && canManage(actorRole, target.role);
}

/**
 * Credential resets: authority, an active target and never your own account — a user changes
 * their own credentials with the current password on `/account` (PRD §2.4, §3.7).
 */
export function canResetCredential(
  actorRole: Role | undefined,
  actorId: number | undefined,
  target: Pick<StaffRow, "id" | "role" | "status">,
): boolean {
  return canEdit(actorRole, target) && !isSelf(actorId, target.id);
}

/** The trail is admin-only for admin accounts, manager-readable below that (PRD §7). */
export function canReadAudit(actorRole: Role | undefined, targetRole: Role): boolean {
  return actorRole === "ADMIN" || (actorRole === "MANAGER" && targetRole !== "ADMIN");
}

/** The role dialog's options: the actor's ceiling, with the role already held left out. */
export function rolesToOffer(
  actorRole: Role | undefined,
  currentRole: Role,
): Role[] {
  if (!canManage(actorRole, currentRole)) {
    return [];
  }
  return roleOptionsFor(actorRole).filter((role) => role !== currentRole);
}

// ------------------------------------------------------------------------------- the list filters

export const ROLE_FILTER_OPTIONS: readonly { value: Role | "all"; label: string }[] = [
  { value: "all", label: "All roles" },
  { value: "CASHIER", label: "Cashier" },
  { value: "MANAGER", label: "Manager" },
  { value: "ADMIN", label: "Admin" },
];

export const STATUS_FILTER_OPTIONS: readonly {
  value: "active" | "archived" | "all";
  label: string;
}[] = [
  { value: "active", label: "Active" },
  { value: "archived", label: "Archived" },
  { value: "all", label: "All" },
];

export type StaffFilterKey = "search" | "role" | "status" | "page";

export type StaffFilters = {
  search: string;
  role: Role | "all";
  status: "active" | "archived" | "all";
  page: number;
};

/** The URL's filters, normalised against the roles and statuses the API accepts. */
export function readFilters(params: URLSearchParams): StaffFilters {
  const role = (params.get("role") ?? "all").trim().toUpperCase();
  const status = (params.get("status") ?? "active").trim().toLowerCase();
  const page = Number.parseInt((params.get("page") ?? "1").trim(), 10);
  return {
    search: (params.get("search") ?? "").trim(),
    role: role === "CASHIER" || role === "MANAGER" || role === "ADMIN" ? role : "all",
    status: status === "archived" || status === "all" ? status : "active",
    page: Number.isFinite(page) && page > 0 ? page : 1,
  };
}

/** The request the filters make; the default view is the PRD's (active, name order). */
export function toListQuery(filters: StaffFilters): StaffRequest {
  return {
    search: filters.search === "" ? undefined : filters.search,
    role: filters.role,
    status: filters.status,
    page: filters.page,
    page_size: 25,
  };
}

/** Set or clear one filter, resetting the page whenever it is not the page itself. */
export function withFilter(
  params: URLSearchParams,
  key: StaffFilterKey,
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

// ---------------------------------------------------------------------------------- the display

/** The contact column: email, else phone, else the PRD's em dash (PRD §5.1). */
export function contactFor(row: Pick<StaffRow, "email" | "phone">): string {
  return row.email.trim() !== "" ? row.email : row.phone.trim() !== "" ? row.phone : "—";
}

/** The last-sign-in cell: "Never" until the first success (PRD §5.1). */
export function lastSignInLabel(value: string | null): string {
  return value === null || value === "" ? "Never" : formatShopDateTime(value);
}

/** The trail's action vocabulary (users PRD §7), rendered as its own labels. */
export const ACTION_LABEL: Readonly<Record<string, string>> = {
  created: "Created",
  updated: "Updated",
  role_changed: "Role changed",
  archived: "Archived",
  restored: "Restored",
  password_reset: "Password reset",
  pin_reset: "PIN reset",
  forced_password_change_completed: "Forced password change completed",
  self_password_change: "Self password change",
  self_pin_change: "Self PIN change",
  sign_in: "Sign-in",
  sign_in_failed: "Sign-in failed",
  lockout_started: "Lockout started",
  lockout_cleared: "Lockout cleared",
  approval_granted: "Approval granted",
  approval_rejected: "Approval rejected",
};

/** `MASTER`/`AUTH` as the trail's filter and column words (PRD §5.4). */
export function categoryLabel(category: string): string {
  return category === "AUTH" ? "Auth event" : "Master change";
}

/** "Display name (archived)" for a target that left the staff list (PRD §5.4). */
export function displayNameFor(
  user: Pick<StaffRow, "display_name" | "status">,
): string {
  return user.status === "ARCHIVED" ? `${user.display_name} (archived)` : user.display_name;
}

/** The credential card's state line: "Set" plus when and by whom, never a value (PRD §5.2). */
export function credentialLabel(state: StaffDetail["credentials"]["password"]): string {
  if (!state.set) {
    return "Not set";
  }
  if (state.changed_at === null || state.changed_by === null) {
    return "Set";
  }
  const when = formatShopDateTime(state.changed_at);
  const who = state.changed_by.self
    ? "by the account owner"
    : `by ${state.changed_by.display_name}`;
  return `Set ${when} ${who}`;
}

/** The lockout line: clear, or the remaining minutes the PRD asks to show (PRD §5.2). */
export function lockoutLabel(lockout: StaffDetail["credentials"]["lockout"]): string {
  if (!lockout.locked) {
    return "Not locked";
  }
  const minutes = lockout.minutes_remaining ?? 1;
  return `Locked — ${minutes} ${minutes === 1 ? "minute" : "minutes"} remaining`;
}
