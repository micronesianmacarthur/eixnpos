# ADR 0001 — Role model: one `role` field, `admin` implies Django superuser

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../base.md`](../base.md), [`../prd/users.md`](../prd/users.md)

## Context

Every PRD gates behaviour on exactly two identity buckets ("Manager/Admin" and
"Cashier"). The business runs with three kinds of account: cashier,
manager, admin. The Django admin backend is wanted as an operator escape hatch
for the admin (the seeded `admin/admin` account must reach it).

Django offers Groups plus model permissions as an alternative modelling of the
same idea, and a custom user model must exist before the first migration, so the
choice has to be made once, up front.

## Decision

1. The project uses a **custom `User(AbstractUser)`** model with a single
   `role` field constrained to three values: `CASHIER`, `MANAGER`, `ADMIN`.
2. `role` is the **only** identity attribute operators can edit. `is_staff` and
   `is_superuser` are derived from it by the user service:
   - `ADMIN` → `is_staff = True`, `is_superuser = True`
   - `MANAGER`, `CASHIER` → `is_staff = False`, `is_superuser = False`
   They are never set independently through the app UI.
3. **No Django Groups** and no per-permission checkboxes in v1. Authorisation is
   decided by one service-layer helper (`require_role(user, ...)`) called from
   services, not scattered `user.has_perm()` calls in views.
4. Three roles only. Adding a fourth role is a schema-and-UI change, not a
   configuration change.

## Consequences

- Django's `is_staff`/`is_superuser` stop being independent knobs. Demoting an
  admin must clear both flags in the same transaction as the role change, or the
  account keeps backend access.
- A superuser created by `createsuperuser` outside the app is not automatically
  `role=ADMIN`; the bootstrap path must set both, or the account violates the
  "role is the source of truth" invariant.
- Because roles are coarse, finer distinctions (e.g. "may grant discounts") are
  expressed as *permissions attached to a role* in the PRD, not as new roles.
- Revisit only if third-party Django apps demand group-based permissions.
