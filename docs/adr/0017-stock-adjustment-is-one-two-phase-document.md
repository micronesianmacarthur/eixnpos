# ADR 0017 — A stock adjustment is one document in two phases

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md), [`0006-single-sales-table-no-drafts.md`](0006-single-sales-table-no-drafts.md), [`0016-stock-adjustments-are-manager-posted.md`](0016-stock-adjustments-are-manager-posted.md)

## Context

Three follow-up documents were named for this feature across the set — an "Inventory Adjustments spec" ([`../prd/inventory.md`](../prd/inventory.md) §Deferred), a "Stock adjustments spec" ([`../prd/sales.md`](../prd/sales.md) §Deferred) and "Physical inventory count / stock adjustment" ([`../base.md`](../base.md) "Next up"). They describe one business fact with two entry paths: counting the shelf, and writing off a single product that broke or went missing.

The workflow decided for v1 — a manager initialises the process, a cashier may populate the count sheet, a manager posts — means the sheet must exist as a persisted record while it is being filled, across users and possibly across hours. That is a draft, and it is the first one in a codebase whose sales rule is the opposite ([ADR 0006](0006-single-sales-table-no-drafts.md): a sale row exists only from completion).

## Decision

1. **One document type**: a `StockAdjustment` header with `StockAdjustmentLine` rows. A full count and a one-product write-off are the same document; they differ only in the screen that creates the lines.
2. **Two phases**: `OPEN` → `POSTED`. The header is created `OPEN` by a manager.
3. **`OPEN` has no ledger effect.** No `StockMovement`, no FIFO layer change, no `on_hand_qty` change while the sheet is open. On-hand, valuation, low-stock and dashboard figures read only posted facts.
4. **Lines are editable only while `OPEN`**; posting applies every line in one transaction, writes the ledger movements for each line — one per layer consumed on a loss, one for a gain, with source `ADJUSTMENT` — and then sets `POSTED`.
5. **`POSTED` is immutable**: no edit, no delete, no un-post. A wrong adjustment is corrected by a second adjustment, which is itself auditable.
6. **Supervisor approval and abandoned-sheet handling are out of scope of this ADR**: whether an open sheet expires, and the posting arithmetic, are decided in the PRD.

## Consequences

- Inventory gains a **stateful draft**, and with it one new way to leak unposted numbers into a stock figure. Every aggregate must read movements and `on_hand_qty`, never adjustment lines; a test asserts that an open sheet changes no reported quantity.
- **Posting must reconcile a measurement taken earlier with stock that kept moving** — the sheet's counted quantity is not the current on-hand, and the rule for that difference is the PRD's most important arithmetic decision.
- **The single-document decision fixes the audit vocabulary**: variance reporting, the movement ledger and the product's stock history all name one document type with one number, rather than a count session that spawns adjustment children.
- If a future version needs a scheduled cycle-count programme, it schedules this document; it does not add a second one.
