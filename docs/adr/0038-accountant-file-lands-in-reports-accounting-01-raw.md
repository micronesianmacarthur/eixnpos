# ADR 0038 — The accountant's file lands in `reports/accounting/01-raw`

- **Status:** Accepted
- **Date:** 2026-12-25
- **Deciders:** Product owner, Engineering
- **Related:** [`0035-close-report-written-as-json-for-the-accountant.md`](0035-close-report-written-as-json-for-the-accountant.md) §4, §7, [`0037-close-report-combined-document-and-category-summary.md`](0037-close-report-combined-document-and-category-summary.md), [`../prd/close.md`](../prd/close.md) §6, [`../spec/close.md`](../spec/close.md) §5.2, [`../ops/deployment.md`](../ops/deployment.md) §3

## Context

[ADR 0035](0035-close-report-written-as-json-for-the-accountant.md) §7 put the accountant's JSON files
directly under `reports/` inside the export directory. The owner runs the accountant's agent as a
staged pipeline under `export/reports/accounting/` — `01-raw` (what the till writes),
`02-cleaned`, `03-categorized`, `04-reconciliations`, `05-reports` (the agent's own stages). Raw
input kept apart from the stages the agent works in means the agent reads one directory and never
has to tell a raw file from one it already transformed.

## Decision

1. **The file goes to `<export directory>/reports/accounting/01-raw/close-S-000012.json`** — same
   name, same bytes, same version-3 document as ADR 0037 writes today. Nothing else about the
   write changes: after the commit commits, best-effort, outcome on `CloseReportFile`, retry from
   the screen or `manage.py export_close_report`.
2. **The app creates its own drop directory** — `reports/accounting/01-raw/`, parents included —
   when the export directory exists, exactly as it created `reports/` before. It never creates the
   export directory above it, and it never creates, reads or cleans `02-cleaned` …
   `05-reports`: those are the accountant's agent's.
3. **Files already written at `reports/close-S-0000NN.json` stay where they are.** The app does not
   move or rewrite them, and `export_close_report` writes a record's file at the new path when it
   is asked to write it again. The owner moves legacy files into `01-raw` if the agent needs them
   there.
4. **ADR 0035 §7 is amended**: its `reports/` is now `reports/accounting/01-raw/`. The rest of
   ADR 0035 stands — including that the directory sits inside the export directory, so the restore
   listing still reads only the top level.

## Consequences

- The failure sentence names the full path the write could not reach
  (`…/reports/accounting/01-raw`); a missing export directory still fails with that sentence instead
  of being created.
- `CloseReportFile.filename` stays the bare name (`close-S-000012.json`); nothing on the API changes.
- The deployment runbook's host tree shows the stage layout under `export/reports/accounting/`.
- The shapes not taken: creating the whole `01`–`05` layout from the app (the later stages are not
  the till's); a setting for the drop path (one more panel to break — the export directory is the
  root of the pipeline); copying rather than leaving the old files (the app does not rewrite files
  it wrote under another rule).
