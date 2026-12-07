# ADR 0031 — The cutover is staged: reference data early, measurements on the day

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`0015-fresh-ledger.md`](0015-fresh-ledger.md), [`../prd/inventory.md`](../prd/inventory.md) §5, [`../prd/customers.md`](../prd/customers.md) §2.3, [`../ops/cutover.md`](../ops/cutover.md)

## Context

[ADR 0015](0015-fresh-ledger.md) decided a clean ledger: nothing is imported, opening stock and customer balances are the sanctioned entry paths, and the cutover is a physical count. That leaves the ordering question — a counted quantity and an outstanding credit balance are both **measurements at a moment**, and the old till keeps trading until the new one is ready.

Three shapes were live: stage what can be staged and take the measurements after the old till stops, do everything on one closed day, or enter measured quantities early and correct them later.

## Decision

1. **Two phases.** *Staging* happens days before: host, compose and `.env`, `bootstrap-admin`, business info, localisation, tax category, denominations, suppliers, categories, staff accounts, and training on the new screens. The old till keeps trading throughout.
2. **Go-live happens after the old till's final close**, and only then: the physical count, opening stock at the owner's supplied cost, customer balances, the verification count, and the first trading session.
3. **No quantity and no balance entered before that moment is treated as stock.** A measurement taken while the old till still trades is already stale, and the feature refuses stale measurements by design ([ADR 0018](0018-adjustment-posts-measured-difference.md), [ADR 0019](0019-adjustment-post-is-all-or-nothing.md)).
4. **The catalogue arrives with the opening stock.** The inventory CSV creates a product and its opening-stock line together ([`../prd/inventory.md`](../prd/inventory.md) §5), so product records are created on the day. A catalogue small enough to type may be created earlier without quantities, and the manual opening-stock form adds them on the day.
5. **A verification count posts before the first session**: a stock adjustment over the just-entered opening stock, with differences expected to be zero. A non-zero difference means the count or the entry was wrong, and it is resolved as a counting error — not accepted as the shop's first adjustment.
6. **The old till is frozen only after the first new sale.** If go-live fails before that point, the old till resumes and the new install is reset by dropping its database.

## Consequences

- The shop needs **one closed window** — an evening or an early morning — and not a trading day.
- The owner must arrive at that window with two things prepared: the **physical count** (or the staff to take it) and the **outstanding credit list**, because balances cannot be re-entered from a system nobody can read later ([ADR 0015](0015-fresh-ledger.md)).
- Training happens **before** the window, on staged data, which is the only way the first real sale is not also the first time a cashier has seen the screen.
- Day-one reports describe a clean period; a failure mid-cutover costs the count, not the ledger, because nothing is posted until it is correct.
- The staged phase can be repeated without consequence; the go-live phase cannot be half-done, which is why the runbook numbers its steps and marks the point of no return.
