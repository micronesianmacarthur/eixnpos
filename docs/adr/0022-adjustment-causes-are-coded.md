# ADR 0022 — Adjustment causes are a fixed code list with an optional note

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md), [`0002-fixed-role-capabilities.md`](0002-fixed-role-capabilities.md), [`0021-adjustment-note-not-coded-cause.md`](0021-adjustment-note-not-coded-cause.md) (superseded)

## Context

[ADR 0021](0021-adjustment-note-not-coded-cause.md) recorded free-text causes, and was reversed during the same interview, before any code existed. The reason is the report the owner actually wants: "we lost $47 of stock last month — to what?" A free-text note cannot answer it, because nothing sums prose. Six codes can.

This supersedes 0021 rather than editing it: the reversal is part of the record.

## Decision

1. Every adjustment line carries exactly one **cause code**, from a fixed seeded list of six:
   - `BROKEN` — damaged, unsellable
   - `MISSING` — gone, cause unknown (theft, unexplained loss)
   - `EXPIRED` — past use-by, destroyed
   - `SAMPLE` — given away: promo, staff use, tasting
   - `COUNT ERROR` — the count or an earlier record was wrong
   - `OTHER` — anything the five above do not name
2. **The code is required on every posting line.** A line without one cannot post, under the same all-or-nothing rule as the rest of the document ([ADR 0019](0019-adjustment-post-is-all-or-nothing.md)).
3. An **optional free-text note** sits beside the code for the detail a code cannot carry.
4. A **sheet-level default code** is chosen by the manager when starting the sheet; each line inherits it and may override it. A full count defaults to `COUNT ERROR`, a single write-off to `BROKEN`.
5. The list is **code, not settings** — it ships seeded and is changed by a document change, not a screen ([ADR 0002](0002-fixed-role-capabilities.md) is the same principle).
6. **Personal use is not a cause code.** The owner taking stock is a sale on account to the owner customer, so the goods leave through a sale and the revenue is recorded.
7. The variance report **groups by code**.

## Consequences

- "How much did we lose, and to what" becomes a summable column, which is the whole point of the list.
- A code on every line is friction on a large count; the sheet-level default is what makes that one keystroke rather than three hundred.
- The vocabulary is **fixed for the shop**: no renaming, no shop-specific causes. `OTHER` plus the note absorbs what does not fit; if a cause recurs, adding it is a document change.
- Codes and direction are separate facts, so a validation rule can refuse nonsense (a `BROKEN` line that adds stock). That rule is set in the PRD.
