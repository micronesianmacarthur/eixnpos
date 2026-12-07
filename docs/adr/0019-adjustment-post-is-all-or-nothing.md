# ADR 0019 — An adjustment post is all-or-nothing and re-validated in its transaction

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md), [`0018-adjustment-posts-measured-difference.md`](0018-adjustment-posts-measured-difference.md), [`../prd/inventory.md`](../prd/inventory.md) §3.5

## Context

A difference measured at 10:00 can exceed the stock still on hand at 18:00: counted 2 with 12 expected is a −10 difference, and if eight units sold in between, only 4 remain to remove. The options were to post what fits (cap the line at zero), allow a negative on-hand as an adjustment-only exception, or refuse the post.

Capping writes a loss nobody counted and silently drops the part that would not fit. A negative exception contradicts [`../prd/inventory.md`](../prd/inventory.md) §3.5, which rejects negative stock for every other path, and the `CHECK (on_hand_qty >= 0)` guard that enforces it — one table with two contradictory rules is worse than a refusal.

The check also cannot be done when the sheet is built. Between the last line entered and the post, a sale can consume the stock the adjustment was about to remove, so the arithmetic has to run at posting time against rows that cannot move underneath it.

## Decision

1. At post, one transaction applies each line's difference through a **guarded conditional update** on `on_hand_qty` (`SET on_hand_qty = on_hand_qty + :delta WHERE id = :id AND on_hand_qty + :delta >= 0`), treating a zero-row result as a refusal. No explicit product-row lock is taken.
2. If any line's difference would take on-hand below zero, the transaction **rolls back and the post is refused** — `422`, listing each offending line with product, counted quantity, current on-hand and the difference it cannot apply. The sheet stays `OPEN` with every line intact.
3. **No line is capped, excluded or forced, and v1 has no override.** The remedy named in the error is to re-count the line and post again.
4. **Partial posting does not exist.** Either every line posts or none does.

## Consequences

- A stale sheet must be re-counted, not massaged. That is the intended cost: the refusal is evidence that the sheet no longer describes the shelf.
- The no-negative invariant keeps **one rule for every path** — sale, repack, adjustment — and one check constraint.
- The guard is a **compare-and-set, not a lock**: two writers cannot both pass it, and an adjustment posting while a sale is in flight cannot deadlock against the `FifoLayer` locks `consume_fifo` takes. An earlier revision of this ADR claimed that product-row locking ordered "the same as FIFO consumption"; that was wrong — FIFO locks layers, not products — and the mechanism is corrected at the source rather than left standing.
- Nothing is ever half-written, so a posted document always equals a count that was true when it was taken, in full.
- How often this fires is a function of how long sheets stay open. The UI's job is to make posting soon after counting the normal case, not to offer a way around the check.
