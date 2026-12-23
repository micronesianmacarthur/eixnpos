# ADR 0036 — The close report carries no denomination sheet

- **Status:** Accepted
- **Date:** 2026-12-24
- **Deciders:** Product owner, Engineering
- **Related:** [`0008-close-report-pdf.md`](0008-close-report-pdf.md), [`0035-close-report-written-as-json-for-the-accountant.md`](0035-close-report-written-as-json-for-the-accountant.md), [`../prd/close.md`](../prd/close.md) §6, [`../spec/close.md`](../spec/close.md) §5.1–§5.2

## Context

The close report's second page is the denominations sheet: counted, removed and kept quantity and
amount per denomination, printed from the close record's lines. The owner read a rendered report
on a live install and said the page is not needed: the report is the figures a manager checks
and an accountant files, and the sheet is the detail of the count itself.

The record keeps the lines either way, and the close screen shows the sheet where the count was
made. Only the paper and its machine-readable copy are in question.

## Decision

1. **The report prints no denominations table.** `report.html` renders the masthead, the meta
   rows, takings by method, the costs section, the cash walk with its difference and reason, and
   the stamps — nothing else. `_context` passes no lines for a sheet. The counted / removed /
   kept sheet stays on `CloseRecordLine` and on the close screen.
2. **The accountant's JSON drops its `denominations` array and its `version` goes 1 → 2.** The
   file carries every figure the PDF prints; with the sheet gone from the PDF the array has no
   counterpart, and dropping a contract key bumps the version (close spec §5.2). Files already
   written under version 1 keep their shape and are not rewritten.
3. **The close record is untouched** — no migration, no column, no change to the close
   transaction. The lines are still frozen at commit, as ADR 0008's consequences require.
4. **ADR 0035 clause 4 is amended**: the file carries everything the PDF prints; "and the
   denomination lines" is struck from it. The rest of ADR 0035 stands.

## Consequences

- The PDF is one A4 page for a normal session (a long difference reason may still wrap onto a
  second page).
- The summary screen and the PDF no longer carry the same sections; they agree on the figures
  (PRD acceptance 14 says so).
- The accountant's agent can tell the two shapes apart by `version`: version 1 carries
  `denominations`, version 2 does not.
- The shapes not taken: keeping the sheet only in the JSON (two shapes of one report to keep in
  step, and a field the human copy no longer explains); setting the sheet in smaller type on the
  same page (the owner did not want it on the paper at all); removing the sheet from the summary
  screen as well (it is where the count is read back and checked before closing).
