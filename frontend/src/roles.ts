import type { Role } from './authContext';

/**
 * Frontend mirror of the backend role model (backend/accounts/roles.py).
 *
 * Keep these predicates in one place instead of comparing `role === 'manager'`
 * inline, so the UI and the server agree on what "manager-tier" means. The
 * backend stays authoritative: this only decides what the UI offers.
 */

/** Roles that grant manager-tier authority (below admin). */
export const MANAGER_ROLES: readonly Role[] = ['manager', 'admin'];

/** The role that grants admin-tier authority. */
export const ADMIN_ROLE: Role = 'admin';

/** True when *role* holds manager-tier authority (manager or admin). */
export function hasManagerRole(role: Role | null | undefined): boolean {
  return role !== null && role !== undefined && MANAGER_ROLES.includes(role);
}

/** True when *role* holds admin-tier authority. */
export function hasAdminRole(role: Role | null | undefined): boolean {
  return role === ADMIN_ROLE;
}
