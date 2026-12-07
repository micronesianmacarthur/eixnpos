# ADR 0002 — Role capabilities are fixed in code, not editable in App Settings

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/users.md`](../prd/users.md), [`0001-role-model.md`](0001-role-model.md)

## Context

`base.md` lists App Settings as owning "terminal configuration", and the Customers
PRD's dependency table names "permission/role configuration" as an App Settings
responsibility. Read literally, that implies the shop can redefine what a
cashier or manager may do at runtime.

At the same time, every feature PRD states permissions as prose ("Manager/Admin
vs Cashier") and assumes they are stable. A runtime permission editor
introduces a second source of truth for authorisation, a configuration surface
that can silently widen access, and UI in App Settings that the App Settings PRD
has not specified.

## Decision

1. The **capability matrix in `prd/users.md` is the single source of truth** for
   what a role may do. Feature PRDs reference it rather than restating it.
2. Capabilities are **implemented in code**. There is no runtime permission
   editor, no per-permission checkbox, and no permission table in the database in v1.
3. **App Settings does not configure roles or permissions.** It owns business info,
   localisation (timezone and currency), tax categories and rates, operational defaults,
   interface settings, the backup panel and the denomination set — not authorisation.
4. The Customers PRD's "permission/role configuration" dependency is **amended**
   to point at Users and this ADR.
5. Changing what a role may do is a code change accompanied by a PRD change, with
   the version recorded in the capability matrix.

## Consequences

- A shop that wants the cashier to grant small discounts must ship a code change,
  not tick a box. This is accepted: the permission is also an auditable business
  rule, and widening it silently is the failure mode we are avoiding.
- Deployments cannot differ in permissions. Two shops on the same release behave
  identically, which keeps support and the audit trail interpretable.
- Because authorisation is compile-time, a mistaken grant is caught in review or
  tests rather than discovered in production.
- If a future customer genuinely needs per-shop permissions, the correct move is a
  permission-table design with its own ADR — not incrementally fattening App
  Settings.
