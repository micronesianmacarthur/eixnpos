# ADR 0025 — One open adjustment at a time, cancelled explicitly, never expired

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md), [`0005-trading-session.md`](0005-trading-session.md), [`0017-stock-adjustment-is-one-two-phase-document.md`](0017-stock-adjustment-is-one-two-phase-document.md)

## Context

A count sheet can be abandoned: the shop gets busy, or someone starts one by mistake. Three answers were live — many open sheets cancelled by hand, automatic expiry after a fixed period, or exactly one open sheet that must be cancelled to start another.

Many open sheets make "the count in progress" ambiguous: two sheets with different start times, the same shelf counted into both, one posted and the other discovered later. Automatic expiry destroys work silently — a half-filled 300-product sheet would vanish overnight, and a shop that counts the storeroom on Monday and the floor on Tuesday would lose Monday's progress.

The doc set already prefers one explicit state over many implicit ones: one open trading session per store ([ADR 0005](0005-trading-session.md)).

## Decision

1. **At most one `OPEN` adjustment exists at a time**, enforced in the database — a unique index over a generated column that carries a value only while the row is `OPEN`, because MySQL has no partial index — and not only by a service check.
2. Starting a sheet while one is open is **refused**, with the open sheet named (who started it, when) so the manager knows what to cancel.
3. **Cancelling is a manager or admin action**, recorded with actor and time. A cancelled sheet **keeps its lines**, posts nothing, and is terminal — it is never reopened.
4. A cancelled sheet **stays in the list and history**; it is never deleted.
5. **No automatic expiry.** A sheet may stay open across days, which is what counting a shop in parts needs.

## Consequences

- "Are we counting today?" has exactly one answer at any moment, and the answer is visible on every device.
- A cashier cannot clear a sheet they did not mean to start; they ask a manager. That is consistent with who may start one ([ADR 0016](0016-stock-adjustments-are-manager-posted.md)).
- The abandoned-work signal is explicit and auditable rather than a timestamp rule nobody can predict.
- The start endpoint returns a conflict naming the open sheet rather than creating a second one, so two simultaneous starts cannot both succeed.
