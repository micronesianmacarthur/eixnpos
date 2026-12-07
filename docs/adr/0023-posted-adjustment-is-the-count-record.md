# ADR 0023 — A posted adjustment is the record of the count, not only of the changes

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md), [`0017-stock-adjustment-is-one-two-phase-document.md`](0017-stock-adjustment-is-one-two-phase-document.md), [`0018-adjustment-posts-measured-difference.md`](0018-adjustment-posts-measured-difference.md)

## Context

A full sheet ends with products nobody reached and products that matched exactly. The post could keep only the lines that change stock (a movement list, with coverage reduced to two header numbers), or it could keep every line the sheet held.

Only the second answers the question a shop asks about a count afterwards — not "what changed" but "was the whole shop counted, and did this shelf agree?" The difference between a product counted and found equal and a product never looked at is exactly the evidence needed when the same product goes missing twice. A header count of "280 of 300" cannot say *which* 20 were skipped.

## Decision

1. A posted document carries a line for **every product on the sheet at posting**: either counted (with its expected, counted and difference) or explicitly **`NOT COUNTED`**.
2. Counted lines with a zero difference and `NOT COUNTED` lines **write no `StockMovement`**. The ledger records changes, never confirmations.
3. **Nothing is inferred from absence.** A line's state is a stored fact, not the silence of a missing row.
4. The **cause code** is required on every line whose difference is not zero; a `NOT COUNTED` line carries no cause and no cost.
5. Because a posted document is immutable, an uncounted line is left uncounted for good and is counted later on a new sheet.

## Consequences

- Posting a full count produces a **long, mostly empty document** (a 300-product shop posts ~300 lines for 8 movements). The detail screen must filter — differences only, not counted, all — and open on differences.
- Coverage is **queryable per product**, which is what makes a repeated shortage visible across two counts.
- The variance report reads differences; the coverage question reads the document. They are two views of one record, not two records.
- Storage is trivial; the cost is interface, not database.
