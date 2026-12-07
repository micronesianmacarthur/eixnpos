# ADR 0024 — A count is blind while the sheet is open

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md), [`../prd/close.md`](../prd/close.md) §2, [`0018-adjustment-posts-measured-difference.md`](0018-adjustment-posts-measured-difference.md)

## Context

The system knows the expected quantity, and showing it beside the input is the obvious interface. It also changes what a count is: a counter who sees "12" and has counted 9 has been told they are wrong, and the cheap response is to count again until the numbers agree or to type 12. That converts a measurement into a confirmation and quietly deletes the shortage the feature exists to find.

The close register already resolves the same tension for cash: [`../prd/close.md`](../prd/close.md) §2 hides the expected figure during the counting steps and reveals it only at reconciliation.

The limit is worth stating plainly: on-hand quantity is visible on Inventory's product list to every role, so blindness here removes an accidental anchor. It is not a security boundary and does not pretend to be one; making it one would mean hiding stock levels across the whole app.

## Decision

1. While the sheet is `OPEN`, the count-sheet payload **omits the expected quantity and the difference for every user, whatever their role.**
2. The sheet shows **product name, SKU and category** so products are identified from the label, not from a number that suggests an answer.
3. The **posting confirmation shows** expected, counted and difference per line, with the net quantity and value change, before the manager confirms.
4. **After posting**, the document and the variance report publish all three figures.
5. **No reveal control exists in v1** — not for a cashier, not for the manager filling the sheet themselves.

## Consequences

- The serializer is **shaped by document state**, not only by role: the same line carries `expected_qty` when `POSTED` and must not when `OPEN`. A test pins that the open payload has no such field.
- The manager posting a count is also working blind until the confirmation screen, which is intended: they are counting, not auditing.
- A counter cannot tell from the number that they are at the wrong shelf; the label does that job.
- Blindness is **not enforced** against the product list, where on-hand remains visible by design.
