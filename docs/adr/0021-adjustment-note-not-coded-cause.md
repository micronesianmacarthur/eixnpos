# ADR 0021 — An adjustment line carries a note, not a coded cause

- **Status:** Superseded by [ADR 0022](0022-adjustment-causes-are-coded.md)
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md), [`../base.md`](../base.md) "Next up", [`0020-found-stock-cost-is-stated.md`](0020-found-stock-cost-is-stated.md)

## Context

[`../base.md`](../base.md) "Next up" requires an adjustment to carry "a reason". The choices were a free-text note, a fixed seeded set of cause codes (BROKEN, MISSING, EXPIRED, SAMPLE, COUNT ERROR, OTHER) that the variance report could group, or a configurable list in App Settings.

The owner chose free text. That is a real trade, recorded here so it is not rediscovered as a defect: a coded cause makes "we lost $47 — to what?" answerable by summing a column; free text makes it answerable only by reading, and only to whoever typed it.

## Decision

1. Each line carries a **free-text note**. There is no cause code table, no enumerated reason and no grouping field.
2. The note follows the input conventions of [`../base.md`](../base.md) — uppercased as typed, because it is ordinary text input and not one of the four exceptions.
3. **The variance report shows the note verbatim** alongside product, quantity, value, operator and time. It groups by product, category, period, operator and direction — never by cause.
4. **Personal use is never an adjustment.** The owner taking stock is a sale on account to the owner customer, so the goods leave through a sale and the revenue is recorded ([`../prd/customers.md`](../prd/customers.md) §3). An adjustment cannot stand in for it.
5. Rows that post a zero difference need no note, because there is no change to explain. Whether such a row posts at all is decided in the PRD.

## Consequences

- **No grouped cause reporting in v1.** "How much was breakage last quarter" cannot be answered from the data; it can be answered by reading the notes for that period. If the shop later wants the number, it needs structured entry added by a new decision, and the existing notes cannot be converted into codes automatically.
- The same loss will be described in different words by different people, and a search finds only what was typed.
- Nothing in the ledger is unexplained, provided a note is required on every posting line — the requirement itself is the next question.
- A reason code table is not precluded by the schema: a future decision can add one, and new lines can carry it while old lines keep the note.
