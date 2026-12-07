# ADR 0013 — Money is `DECIMAL(12,2)` in the database, a 2dp string at the boundary

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../base.md`](../base.md), [`../prd/inventory.md`](../prd/inventory.md) §3.3, [`../prd/sales.md`](../prd/sales.md), [`../prd/customers.md`](../prd/customers.md), [`../prd/close.md`](../prd/close.md), [`../spec/sales-manager.md`](../spec/sales-manager.md)

## Context

Four PRDs state that money is "stored as a string with 2 decimal places" and handled as a 2dp
`Decimal` in the app. That rule exists to stop float arithmetic, and it is right about the app.
It is wrong about the database: the Sales Manager footer, the dashboard's session figures, the
close cash walk and every report sum money over a **filtered, paginated** set, and summing
strings means either casting in SQL or pulling the whole set into Python.

## Decision

1. **Money columns are `DECIMAL(12,2)`** (MySQL exact decimal), never `FLOAT`, `DOUBLE` or a
   `VARCHAR`.
2. **The API and every document render money as a 2dp string** (`"1234.50"`); the frontend parses
   to a decimal type and never uses binary floating point for money.
3. **Aggregations happen in SQL** on the decimal columns, so totals describe the filtered set
   rather than the loaded page.
4. **Rounding is half-up at money boundaries**, via `ROUND(x, 2)` on exact decimals; intermediate
   FIFO costs may carry more precision internally and are rounded only when stored as money.
5. Quantities stay `DECIMAL(10,3)` (3dp); percentages `DECIMAL(5,2)`.

## Consequences

- The four PRD sentences that say "stored as a string" are amended to "stored as `DECIMAL(12,2)`,
  rendered as a 2dp string".
- A 12,2 column caps a single amount at ~9.99 billion; that is far beyond a micro-retailer and is
  recorded here rather than discovered at month end.
- Any future multi-currency work must keep the currency code beside the amount; a naked decimal
  is only unambiguous while the shop has one currency.
- Python code still does money maths with `Decimal`, not float — the column type changes storage,
  not arithmetic discipline.
