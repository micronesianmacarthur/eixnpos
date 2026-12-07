# ADR 0015 — v1 starts a clean ledger; nothing is imported from the previous till

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../base.md`](../base.md) "What we are building", [`../prd/inventory.md`](../prd/inventory.md) §5, [`../prd/customers.md`](../prd/customers.md) §2.3

## Context

The shop already trades on a Django till (`eixn-point-of-sale`) that holds its products, prices, FIFO layers, customers, outstanding credit and the entire sales history. This build replaces that system. The question is what crosses the cutover.

Three options were on the table:

1. **Full migration** — products, FIFO layers, customers, balances, sales, payments and reversals copied into the new schema, numbering continued from the last sale.
2. **Selective migration** — carry reference data (products, categories, suppliers, customers) and opening quantities; start the transaction history at zero.
3. **Clean ledger** — the new install starts empty; the shop enters what it needs through the flows the product already has.

Option 1 requires a mapping for every table, a decision about what a migrated 2024 sale means to a FIFO layer created in 2026, and either continued numbering or a numbering break that must be explained in every report. The old schema is a server-rendered Django monolith with different vocabulary (`Vendor`, `Receipt`, register sessions), so the mapping is not mechanical. It is a feature in its own right, and it would be specified and tested like one.

Option 2 is the tempting middle, and it hides the same problem: opening FIFO layers need a cost basis, and the previous system's layers are already partly consumed.

## Decision

**The new install starts with a clean ledger. Nothing is imported — no products, no customers, no balances, no sales, no numbering.**

What the product already provides to make that survivable is the entry path:

- **Stock** enters through Opening Stock (manual form, or the CSV path that creates a product and its opening layer together) — [`../prd/inventory.md`](../prd/inventory.md) §5. It is audited and reported separately from supplier receiving, and may be used in several batches, not once.
- **Customer credit** enters as the initial balance accepted at customer creation — [`../prd/customers.md`](../prd/customers.md) §2.3, bounded by the credit limit, recorded as an opening balance rather than a fabricated sale.
- **Suppliers and categories** are rebuilt by typing them, with quick-create available from the screens that need them.
- **Sale, session, return and payment numbering start at 1** in this install.

The old system is not deleted as part of this project. It stays runnable and readable until the owner decides otherwise, and no code path in this repository reads from it.

## Consequences

- Reconciliation, the dashboard, the sales ledger and every report describe **only the period after cutover**. A 30-day chart in month one has fewer than 30 days of truth, and the UI must not pretend otherwise (`partial` point in the dashboard series).
- The cutover is a **physical inventory count**, not a data migration: opening quantities are counted physically, at a cost the owner supplies. That is a stronger constraint than copying rows, and it is also the reason the new ledger can be trusted from day one. The counting flow is specified in [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md): a count verifies what opening stock entered, and any difference is posted as a stock adjustment.
- Outstanding customer credit is re-entered per customer, so the shop must have that list before go-live. Balances that cannot be re-entered are the owner's write-off, not the system's.
- No dual-running. Two tills recording the same trade would produce two sets of numbers and one reconciliation argument.
- If history is ever wanted inside this app, it enters as a **separate read-only archive**, never as live rows sharing the numbering space.

## Alternatives rejected

- **Full history migration** — cost of building and validating the mapping exceeds its value for a single shop; it also forces every report to explain two numbering eras.
- **Continuing sale numbers from the old system** — carries a dependency on a system this one replaces, for a cosmetic continuity nobody reads.
- **Dual-running for a week** — the failure mode (two ledgers, one drawer) is exactly what the close register exists to prevent.
