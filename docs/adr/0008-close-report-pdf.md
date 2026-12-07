# ADR 0008 — The close report is a server-generated PDF from the app's own HTML, not pandas

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/close.md`](../prd/close.md), [`../prd/sales.md`](../prd/sales.md)

## Context

The close register ends with a reconciliation report the shop wants to keep and print.
Three routes were live: render the summary screen and use the browser's print-to-PDF;
generate a PDF server-side; or compute the report in pandas and let it write the file.

The stack is Django + DRF + MySQL in Docker. `base.md` reserves a reporting escape hatch
for read-only SQLAlchemy Core queries and says nothing about data-frame tooling.

## Decision

1. **The numbers come from ORM aggregates over one session** — tender totals by method,
   cash tendered, cash refunded, payments received, counted cash by denomination. No pandas,
   no numpy: the report is a handful of sums, and a data-frame library in the request path
   buys nothing the database does not already do.
2. **The PDF is generated server-side from the same HTML template the summary screen uses**
   (WeasyPrint in the reference implementation), so screen and file cannot drift.
3. The PDF is produced **on demand**, not stored per close: `GET /close/<session>/report.pdf`
   regenerates it from the immutable close record.
4. If the container cannot carry the renderer's system libraries, the fallback is a
   programmatic PDF (`ReportLab`) against the same data contract — **not** pandas and **not**
   a stored document.

## Consequences

- The image gains the renderer's native dependencies (pango/cairo family). That is the price
  of one template rather than two; it must be pinned in the Dockerfile so a rebuild cannot
  silently change output.
- Because the PDF is regenerated from the close record, a report is only as stable as that
  record — so the close record must store the counted denominations, the float, the expected
  totals and the over/short exactly as computed at close time, not recompute them later from
  live sales data.
- No stored documents means no retention policy, no storage growth and no "which version did
  the bank see" ambiguity in v1. Filing reports is a later, separate decision.
- Reintroducing pandas for a future analytics feature is a separate decision with its own
  ADR; it does not belong in a request path that renders one page.
