# ADR 0009 — Backups are recorded as runs, not only logged

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/dashboard.md`](../prd/dashboard.md), [`../prd/close.md`](../prd/close.md), [`0008-close-report-pdf.md`](0008-close-report-pdf.md)

## Context

`close.md` §7 deliberately keeps the close record free of backup state, and says a backup's
outcome is "logged for diagnosis only". The dashboard needs a "last backup" tile, and a log
cannot answer it: entries rotate, and "no line" is indistinguishable from "never ran".

## Decision

1. **Every backup attempt writes a `BackupRun` row**: `started_at`, `finished_at`, `status`
   (`RUNNING` / `SUCCEEDED` / `FAILED`), `size_bytes`, `filename`, `triggered_by`,
   `trigger_source` (`CLOSE` / `DASHBOARD` / `SETTINGS`), and error detail on failure.
2. **The close record still carries nothing about backups.** `close.md` §7's sentence becomes
   "recorded as a backup run, not on the close record"; the record and the report are unchanged.
3. **The dashboard shows two facts only** — `Backup <timestamp> <status>`, or "No backup yet" —
   plus a **Back up now** action. Size, filename, who triggered it and from where belong to the
   App Settings backup panel ([`../prd/app-settings.md`](../prd/app-settings.md) §6); until then they are visible in Django admin.
4. Backup runs never block a close, and a failed run never changes a close's outcome
   (`close.md` §7 stands).

## Consequences

- There is now one authoritative answer to "did the backup run and did it work", for both the
  close prompt and the dashboard, and the two cannot disagree.
- `BackupRun` rows accumulate. At one close a day plus occasional manual runs this is a few
  hundred rows a year; retention is deferred, not a problem in v1.
- Because the row is written when the run *starts*, a crashed process leaves a `RUNNING` row —
  which the dashboard must render honestly ("backup did not finish") rather than as a success.
- The close report remains a record of the drawer, not of the machine, which is what makes it
  safe to hand to an accountant.
