# ADR 0035 — The close report is also written as JSON for the accountant's agent, and freezes its costs

- **Status:** Accepted; clause 1's gross-profit definition amended by [ADR 0037](0037-close-report-combined-document-and-category-summary.md) (gross profit is net revenue less cost of goods sold, with tax split out); clause 4 amended by [ADR 0036](0036-close-report-carries-no-denomination-sheet.md) (the JSON carries no `denominations` array, `version` 2) and [ADR 0037](0037-close-report-combined-document-and-category-summary.md) (`version` 3, trimmed to the accountant's figures); clause 7 amended by [ADR 0038](0038-accountant-file-lands-in-reports-accounting-01-raw.md) (the file lands in `reports/accounting/01-raw/`)
- **Date:** 2026-12-22
- **Deciders:** Product owner, Engineering
- **Related:** [`0008-close-report-pdf.md`](0008-close-report-pdf.md), [`../prd/close.md`](../prd/close.md) §6, [`../spec/close.md`](../spec/close.md) §4–§5, [`0027-plain-http-on-shop-lan.md`](0027-plain-http-on-shop-lan.md)

## Context

[ADR 0008](0008-close-report-pdf.md) decided the close report is a PDF produced on demand from the immutable close record and never stored. The owner now hands each closed session to an accountant agent that parses, categorises, reconciles and summarises it. A PDF is the worst format for that agent to read, and a browser download has no fixed place to land — so the document existed only as a human one, and the operator would have to remember to fetch and deliver it every day.

Two gaps in the report followed. The costs were absent: the report showed what the drawer took, not what the goods sold had cost, so neither cost of goods sold nor gross profit could be read from it. And the report was only ever a page.

The data for the costs is already captured. `SaleLine.unit_cost` holds the FIFO cost of the units on the line — the weighted average of the layers the sale consumed, half-up to 2dp — and `ReversalLine.unit_cost` the cost a void or return restores at. The session's cost of goods sold is therefore a read of sales' own tables, not a new capture; and `close → sales` is an already-declared edge (`session_totals`, `cash_flow_in_session`). The report itself must still come from the frozen record alone (close spec §8 K3).

## Decision

1. **The costs are frozen into the close record at commit.** `CloseRecord.cogs` (DECIMAL(12,2), nullable) is the session's cost of goods sold, computed inside the commit transaction through a new `sales.services.reporting.session_cogs(session)`: the exact sum of `qty × unit_cost` over the session's sale lines **minus** the same over its reversal lines (voids and returns), quantized **once**, half-up, to 2dp. Revenue is the takings rows' own sum and gross profit is `revenue − cogs`; neither gets a column.
2. **The PDF gains a costs section** — revenue, cost of goods sold, gross profit, in that order — printed from the record alone, like everything else on it. A record whose `cogs` is `NULL` was written before this decision: the PDF omits the section entirely and no notice appears anywhere. A closed session with no sales carries `0.00` and prints zeros.
3. **The PDF stays as ADR 0008 decided**: produced on demand, never stored.
4. **Every committed close also writes one JSON file**: `<export directory>/reports/close-S-000012.json`, after the transaction commits, built from the close record alone. It carries everything the PDF prints — header facts, the costs figures, takings by method, the cash walk, the difference and the denomination lines — money as 2dp strings and timestamps ISO-8601 with the shop's offset. Its keys and version are in close spec §5.
5. **There is no HTTP download route and no format choice on screen.** The operator chooses nothing and remembers nothing; the accountant's agent reads the directory the export volume already exposes on the host.
6. **A failed write never fails the close.** The outcome is recorded per record on `CloseReportFile` (`WRITTEN`, or `FAILED` with the error sentence) — never on the close record, which stays immutable. A failure is shown on the closed screen and beside the record in the closed-session list **only when it failed**; a written file is silent. `manage.py export_close_report <session>` writes a failed file again.
7. **The reports directory lives inside the existing export directory** — `reports/` under `BACKUP_EXPORT_DIR` (or the admin's stored export destination) — so the one volume the owner already copies off the machine carries dumps and reports alike, with no new setting and no new panel. The restore panel lists only the top level of that directory, so a report never appears as a restorable dump.
8. **A restore does not roll the reports directory back, and that is accepted.** A report written after a restored dump describes a session the restored database no longer has. Each file is a truthful record of what was reported at that moment; the accountant reconciles against the database's sessions.

## Consequences

- One nullable column on `CloseRecord` (an additive migration on any install) and one small table for the write outcome; the close record stays immutable — a file's fate is not a close fact.
- The close transaction reads one more sales figure through an already-declared edge; the coupling table's `close → sales` row gains `session_cogs`.
- The accountant's feed is a directory of immutable JSON documents — one per session, append-only, no credentials, no polling of the API.
- The shapes not taken: a **separate FIFO/COGS report** (a second document per session to generate and remember, and a new ownership question between `sales`' money and `inventory`'s layer trail); an **on-demand CSV/JSON download** (a browser download has no fixed home, and the operator has to deliver it); **per-product cost detail** in the file (totals are what the accountant asked for; the layer trail stays a query over `StockMovement`).
