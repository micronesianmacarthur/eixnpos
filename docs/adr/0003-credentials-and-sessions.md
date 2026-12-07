# ADR 0003 — Credentials: password plus PIN, login by either, with limits

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/users.md`](../prd/users.md), [`0001-role-model.md`](0001-role-model.md)

## Context

The till is a shared workstation. A cashier must sign in in seconds, and a
manager must authorise an override mid-sale without ending the cashier's session.
Typing a full password at the counter pushes people to share one manager login
instead, which destroys attribution — the thing this feature exists to provide.

At the same time, an `ADMIN` session reaches Django's `/admin`. Django's admin
login is its own view: it authenticates users with `is_staff`, and an existing
session is not challenged again.

## Decision

1. **Every account has both a password and a PIN.** The PIN is 4–6 digits, hashed
   with Django's password hasher, unique among active accounts, never displayed and
   never recoverable.
2. **PIN sign-in is allowed for `CASHIER` and `MANAGER` only.** `ADMIN` signs in
   with a password; an admin PIN is verified **only** inside the supervisor
   approval modal, where the operator has already proved who they are.
3. **`must_change_password` is enforced globally**, by middleware, on every
   authenticated request including `/admin`, except the change-password screen and
   sign-out. It is set whenever someone else chose the password (create, reset) and
   cleared when the owner sets their own. `bootstrap-admin` and `seed_dev` do not set it.
4. **Lockout:** five consecutive failures (password or PIN, one counter per
   account) lock the account for ten minutes. Locks clear automatically; there is no
   manual unlock. Authentication, lockout start and lockout clear are audited.
5. **Sessions:** 15 minutes idle, 12 hours absolute, no "remember me", and no
   per-account session cap. A session ends server-side. (This ADR originally assumed a
   persisted draft made that lossless; [ADR 0006](0006-single-sales-table-no-drafts.md)
   removed draft persistence, so a timeout now costs the open cart.)

## Consequences

- Two credentials per account means two reset paths and two audit actions; the PRD
  treats them as separate operations.
- A 4–6 digit secret is guessable in the abstract, so the lockout counter is not a
  nicety — it is the control that makes PIN sign-in acceptable at all. Removing it
  would invalidate this decision.
- Because enforcement of `must_change_password` covers `/admin`, the Django admin
  inherits app policy; any future custom admin view must sit behind the same
  middleware rather than around it.
- An admin who is also the shop's only technical operator signs in with a full
  password on the rare occasions they use the backend. The convenience cost is
  deliberate and confined to that one role.
- If the shop later wants PIN sign-in for admins, that change requires shortening
  what a PIN can reach first (e.g. a separate backend credential), not just
  relaxing this rule.
