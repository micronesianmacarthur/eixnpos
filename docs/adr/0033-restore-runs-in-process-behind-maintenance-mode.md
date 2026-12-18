# ADR 0033 — A restore runs in-process, behind maintenance mode

- **Status:** Accepted
- **Date:** 2026-12-14
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/app-settings.md`](../prd/app-settings.md) §6.5–§6.6, [`../spec/close.md`](../spec/close.md) §6, [`0009-backup-runs-are-recorded.md`](0009-backup-runs-are-recorded.md), [`0026-mysql-is-its-own-container.md`](0026-mysql-is-its-own-container.md), [`0031-cutover-is-staged.md`](0031-cutover-is-staged.md)

## Context

The owner asked for a restore they can perform from the panel, because "I don't anticipate all users to be familiar with terminal commands" — and the person who needs a restore at 21:00 is not always the person who can type a `docker compose exec mysql` line correctly.

Restoring replaces the whole database under a running application. Three shapes were on the table: run the load inside the `app` process with the shop in maintenance mode; stage the file and let the next container start perform it; or keep the load manual and let the panel only list and verify dumps.

## Decision

1. **The restore runs inside the `app` process, in one click.** The admin confirms, the app enters maintenance mode, takes the safety dump, closes its ORM connections, loads the file with the MySQL client as a subprocess, reconnects and verifies — then leaves maintenance mode.
2. **Maintenance mode is a server-side flag, not a screen state.** While it is on, business endpoints answer `503` with one plain sentence, so a cashier mid-sale is stopped rather than writing into a database that is being replaced; the restore's own status endpoint answers so the panel can poll, and so does the health check.
3. **The load is a subprocess, never SQL through the ORM.** `MYSQL_RESTORE_BIN` (default `mysql`) reads the dump, exactly as `MYSQLDUMP_BIN` writes it (ADR 0026 §4): the client that can dump is the client that can load, and one prerequisite covers both.
4. **The safety dump comes first and its failure stops everything.** It is a `BackupRun` with source `RESTORE`, named on the screen, and it is the recovery path if the load fails half-way.
5. **A failed restore is a loud, sticky failure.** The shop stays in maintenance mode, the screen says the load did not complete and names the safety dump. Nothing retries automatically and nothing pretends to have succeeded.
6. **Verification is part of the restore, not a separate step.** After the load the app compares the sale count and the last sale number against what the dump reported; a mismatch is a failure (§5), not a warning.
7. **The caller's session ends with the load.** The database the admin signed in to is not the one that answers afterwards: a session created after the dump is gone with the load, and Django's session middleware would turn its failed save into a `400 SessionInterrupted` *after* a load that succeeded. The route therefore ends the caller's session itself once the load verifies (`request.session.flush()`), so a successful restore answers its `SUCCEEDED` status and the operator signs in again. Found in the upgrade rehearsal: a restore from a dump taken before the sign-in answered 400 although the database was fully restored.
8. **The drill uses this path.** The quarterly drill ([`../prd/app-settings.md`](../prd/app-settings.md) §6.5) restores a dump into a scratch install through the same code, so the recovery path is exercised on a schedule rather than during an incident.

## Consequences

- **One prerequisite covers both directions**: the `app` image must carry the MySQL client, which ADR 0026 already requires for dumps.
- **The restore is unavailable when the app is down** — a broken container still needs the command line, and [`../ops/restore.md`](../ops/restore.md) keeps its manual procedure for exactly that case.
- **The finest risk is a load that dies mid-way.** It leaves the database partially replaced; the safety dump is the answer, and the panel names it before the load starts so the operator knows the way back.
- **No restart is needed for the common case** (a bad migration or a wrong import), which is the case the shop actually meets.
- The `app` process must genuinely close its connections before the load and re-open them after; a pooled connection held across the load is reading a database that no longer exists.
