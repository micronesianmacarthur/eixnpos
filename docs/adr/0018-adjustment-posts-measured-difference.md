# ADR 0018 — An adjustment posts the difference measured at the count, not a rewritten on-hand

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md), [`0017-stock-adjustment-is-one-two-phase-document.md`](0017-stock-adjustment-is-one-two-phase-document.md), [`../prd/inventory.md`](../prd/inventory.md) §3.4

## Context

The count sheet is filled on the floor and posted later, so the ledger keeps moving underneath it. A line measured at 10:00 is still unposted at 18:00, and sales in between change on-hand.

Three rules were live:

1. **Measured difference** — the line stores the on-hand the system reported when it was counted and the quantity counted; posting applies their difference to current on-hand.
2. **Set to counted** — posting sets on-hand equal to the counted quantity.
3. **Recompute at post** — posting compares the counted quantity with on-hand at post time.

Under (2) and (3) the later sales absorb the discrepancy: a loss measured in the morning becomes invisible by the evening, because the counted figure is lower than the ledger only until trading catches up. (2) also rewrites the effect of sales that the movement ledger has already recorded. Both make the reported variance a function of *when the manager posts*, which is the one thing the report exists not to depend on.

## Decision

1. Every adjustment line stores **`expected_qty`** — on-hand read at the moment the line was counted — and **`counted_qty`**. Their difference is fixed at that moment, and the line carries it as `difference_qty`.
2. **Posting applies `difference_qty` as a movement** against current on-hand. It never sets on-hand to `counted_qty`.
3. **Posting touches no sale.** Sale movements, their layers and their costs are left exactly as recorded; the adjustment is additive to them.
4. **The variance report reports `difference_qty`** with the time it was measured, so a loss is attributed to the count that found it, not to the post that filed it.

## Consequences

- `expected_qty` must be captured **when the line is entered**, never at sheet start and never at post. A snapshot taken at post makes the entity meaningless.
- A count cannot be used to force stock down by more than the shelf holds: a difference measured against a larger on-hand can exceed what remains at post time. That post is refused in full rather than capped ([`0019`](0019-adjustment-post-is-all-or-nothing.md)).
- The adjustment's value is the cost of the layers it consumes or creates, not `difference_qty × current price`, so valuation moves by what the stock actually cost.
- Because the difference is a measurement, posting the same sheet twice would double it. Idempotency is mandatory, not a nicety ([`0017`](0017-stock-adjustment-is-one-two-phase-document.md) §5).
