# Close Register — Implementation Spec

- **Implements:** [`../prd/close.md`](../prd/close.md) · ADRs [0007](../adr/0007-close-is-the-only-posting-path.md), [0008](../adr/0008-close-report-pdf.md), [0009](../adr/0009-backup-runs-are-recorded.md)
- **Conventions:** [`README.md`](README.md) · **Depends on:** `sales`, `customers`, `app_settings`, `users`

## 1. Models

| Model | Key columns |
| --- | --- |
| `Denomination` | `value` DECIMAL(12,2), `label`, `kind` (`COIN`/`BILL`), `display_order`, `is_active`, `version`, unique `(value, kind)` |
| `CloseAttempt` | `session` (unique), `started_by`, `step`, `keep_float`, `recounts`, `payload` JSON (counted/removed per denomination), `updated_at` |
| `CloseRecord` | `session` (unique), `opened_at`, `opened_by`, `closed_by`, `closed_at`, `opening_float`, `counted_total`, `kept_float`, `cash_tendered`, `cash_refunded`, `payments_received`, `expected_cash`, `difference`, `direction` (`OVER`/`SHORT`/`BALANCED`), `reason`, `recounts`, `denomination_set_version` |
| `CloseRecordLine` | `record`, `kind`, `label`, `value`, `counted_qty`, `removed_qty`, `kept_qty` |
| `BackupRun` | `started_at`, `finished_at`, `status`, `size_bytes`, `filename`, `triggered_by`, `trigger_source`, `error`, generated `running_marker` (§6) |
| `CloseAuditEntry` | extends `AuditBase`; subject is `sales.TradingSession` (`PROTECT`) — close started, committed and discarded |

`CloseRecord` and its lines are immutable (no update path; admin read-only). `CloseAttempt` is disposable.

Two columns this table did not list are added by the card that built the tables, because the PRD
already required them: `Denomination.version`, without which `CloseRecord.denomination_set_version`
would name nothing, and `CloseAuditEntry`, because "Data and audit requirements" makes close
started, committed and discarded audited and the register needs a trail of its own (Sales' table
audits opening and posting, not attempts).

## 2. Expected cash

`expected_cash(session, now)` — composed from two owner functions, never from tables:

```python
flow = sales.services.reporting.cash_flow_in_session(session)  # {"tendered": D, "refunded": D}
payments = customers.services.cash_payments_in_session(session.opened_at, now).total
expected = session.opening_float + flow["tendered"] - flow["refunded"] + payments
```

`cash_payments_in_session` takes the session's **`[opened_at, commit instant)` window** — the
built customers function is `cash_payments_in_session(start, end)` and answers a
`CashPaymentsInSession(count, total)`; `now` is the instant the commit transaction recomputes the
figure, so the window is half-open and two adjacent sessions cannot both claim the closing
instant (README §4).

`tendered` counts **every** cash tender written in the session, each net of the change handed
back; a sale voided later was in the drawer until the void paid it out. `refunded` counts cash
refunds from voids and returns **posted into this session**; `payments` counts cash received on
account (which the customer's own ledger records, so it is the customers app's number to give).
A void therefore nets to zero — its tender in, its refund out — rather than reading short by its
own value, which is PRD §4.1's cash walk to the letter ("+ Cash tenders — sales in the session",
"− Cash refunded — voids and returns in the session"). Computed **inside** the commit
transaction, so a sale completing mid-count is either included or waits.

The **takings by method** the summary also shows are a different view, for the same session:
`session_totals` excludes a voided sale entirely (its tender *and* its refund) and subtracts a
return's refunds by method, so the methods sum to `gross − void total − return total`. Both views
live in `sales.services.reporting`; neither caller composes them from tables.

## 3. The three steps

| Step | Endpoint | Behaviour |
| --- | --- | --- |
| 1 Count | `PUT /api/close/{session}/attempt` `{counted: {denomination_id: qty}}` | validates integers ≥ 0; **no** expected figure in the response |
| 2 Remove | `PATCH …/attempt` `{keep_float, removed: {...}}` | `sum(removed) = counted − keep_float`; `removed[q] ≤ counted[q]`; `keep_float ≤ counted` |
| 3 Preview | `GET …/attempt/summary` | the cash walk + takings by method + difference (first place expected appears) |
| 3 Commit | `POST /api/close/{session}/commit` `{reason?}` | transaction below |

Attempt persistence: one row per session, `payload` written on every step change; a stale attempt (> 24 h) is deleted lazily on next read.

`POST …/discard` deletes the attempt (confirmation client-side).

### 3.1 The register's reads

The steps above are the writes. The screen also reads, and these are the routes it reads from —
all of them for every role, all of them `Cache-Control: no-store` because the drawer, the takings
and a run's status are live state:

| Endpoint | Answers |
| --- | --- |
| `GET /api/close` | the open session (reference, opener, opened at, age, float, sales so far), the active denomination sheet, and one page of closed sessions with their records |
| `GET /api/close/suggested-float` | the opening-float prefill Sales asks for: the newest close's `kept_float`, `"0.00"` before the shop's first close |
| `GET /api/close/{session}` | one session: its record and `can_close: false` once posted, or the live row and the draft's furthest step while open (PRD acceptance 2) |
| `GET /api/close/{session}/attempt` | the resume read: furthest step, quantities, who started it and when |
| `GET /api/close/history` | one page of close records: open/close times, who closed, counted, expected and difference (PRD "Reporting requirements") |

`{session}` is the trading session's **id**, the key the session bar returns; the public reference
(`S-000012`) names the PDF, not the URL. Lists use README §6's page shape. The entry read carries
the denomination sheet because PRD §18 draws the sheet from reference data and the register needs
it before the first saving step. Steps 1 and 2 answer the attempt's own numbers and nothing else
(§3, PRD §2): the expected figure, the difference and the direction appear only in the summary.

## 4. Commit transaction

1. `sales.services.lock_session_for_post(session_id)` — this app never issues `SELECT … FOR UPDATE` against a sales table (README rule 2); the lock is taken inside the owner's function; not `OPEN` → `409`;
2. recompute `expected_cash` and the denomination totals from the attempt;
3. `difference = counted_total − expected_cash`; direction accordingly;
4. `difference ≠ 0` requires a non-empty `reason` → else `422 reason_required`;
5. insert `CloseRecord` + `CloseRecordLine`s (snapshotting labels, values and the denomination-set version);
6. `session.state = POSTED`, `posted_by`, `posted_at`;
7. emit `core.events.session_posted` (sender = the session) inside the same transaction; the `app_settings` listener sets `localisation_frozen_at`. Close imports `core`, not `app_settings` — the freeze happens without this app knowing who cares;
8. delete the attempt; audit; return the record id.

After commit, `sales.complete_sale()` refuses the session (`409 session_posted`), which is the same lock path the PRD requires.

## 5. Report PDF

`GET /api/close/{session}/report.pdf` — WeasyPrint renders `close/report.html` from the **close record only** (never live sales). Responses: `Content-Type: application/pdf`, `Content-Disposition: inline; filename="close-S-000012.pdf"`, `Cache-Control: no-store`. If the renderer raises, `500 pdf_render_failed` with the exception logged — never a blank PDF.

## 6. Backups

- `POST /api/backups` `{source}` → creates a `BackupRun` (`RUNNING`), spawns `mysqldump` to the configured export directory via a management command, updates the row on exit. One run at a time: a unique index over a generated column `running_marker = IF(status = 'RUNNING', 1, NULL)`, since MySQL has no partial index.
- **A missing client names its remedy.** When `mysqldump` cannot be started, the `FAILED` row's `error` is not just the `FileNotFoundError`: it names the binary and the two ways out — *"could not run 'mysqldump': the MySQL client is not on PATH. Install it (package `mysql-client` or `mariadb-client`), or point `MYSQLDUMP_BIN` at it (docs/ops/deployment.md §3); the deployed image carries `/usr/local/bin/mysqldump`."* The same sentence covers `mysql` on restore. A developer running the app straight from the host meets this first, and the sentence is the whole difference between "backups are broken" and "this machine has no client" — every FAILED row on a host without one must be readable by the person who caused it.
- `POST /api/backups/{id}/export` → copies to the export directory, re-reads it and compares SHA-256 before returning success (`422 export_unverified` otherwise).
- `GET /api/backups/{id}/download` → streams the file; **admin, or manager/admin approving a cashier** through the standard approval modal; audit with actor, approver, hash.
- `GET /api/backups` → one page of runs, newest first, in README §6's page shape; **manager and admin only** (the operational panel of app-settings §6.1). Every role may trigger a run (§7's prompt); reading the list is the supervisors' view.
- `GET/PATCH /api/backups/destination` → the export directory in force — `settings.BACKUP_EXPORT_DIR` unless this app's `BackupDestination` row overrides it — and its change. PATCH is **admin only**, validates the path (absolute, exists, a directory, writable) with the same function the dump uses, saves only on success, and audits old → new (app-settings PRD §6.3). The override lives here, not in `app_settings`: `close` owns backups, and no app writes another app's tables.
- `GET /api/backups/files` → the files in that directory: name, size, modified time, SHA-256 (app-settings PRD §6.6).
- A successful load **retires the dump run it overtook**: any `BackupRun` still `RUNNING` that began before the load is written `FAILED` with that reason. The completion such a run would have written dies with the database it was written to — a dump contains its own run as `RUNNING`, because the row is created before `mysqldump` runs and finished after it — and left `RUNNING`, `running_marker` would hold the one-at-a-time index for ever, so every later backup and every later restore's safety dump would answer `409 backup_already_running` (§7 "Backup runs").
- `POST /api/backups/restore` → `{filename | upload, confirm: "RESTORE"}`; **admin only**; `409` while a trading session is open or a restore is already running; takes the safety dump first and refuses if it fails (app-settings PRD §6.6). **The load runs in-process behind maintenance mode** — business endpoints answer `503`, the ORM connections are closed before the `mysql` subprocess and reopened after, and the sale count and last sale number are verified against the dump before maintenance clears (ADR 0033). `GET /api/backups/restore/status` answers the panel while it runs, including from inside maintenance mode. **A successful load ends the caller's session**: the reloaded database is not the one they signed in to, so the route flushes the session itself and answers its `SUCCEEDED` status — never a `400` from Django's session save (ADR 0033 §7) — and the operator signs in again.

## 7. Tests

| Invariant | Test |
| --- | --- |
| Step 1 blind | the response body contains no expected figure or difference |
| Step 2 arithmetic | `counted − keep` enforced; over-removal and over-keep rejected with the PRD's messages |
| Expected cash | voids and returns in the session reduce it; cash payments increase it; non-cash ignored |
| Discrepancy | non-zero difference without a reason is 422; with a reason it commits and the reason is on the report |
| Recount | increments the counter, preserves the quantities, changes nothing else |
| Commit atomicity | a failure after step 5 leaves the session `OPEN` with no record |
| Freeze hook | committing sets `localisation_frozen_at` in the same transaction |
| Post-commit | completing a sale on that session is 409; a close report regenerates identical figures |
| PDF | bytes begin `%PDF`, filename is `close-S-000012.pdf`, no storage on disk |
| Backup | one run at a time; export verifies by hash; a missing directory fails loudly; a missing client names its remedy and the two settings that point at one |
| Backup destination | a missing path, a file and an unwritable path are each refused with the sentence the dump would fail with; a valid one saves and the next run writes there; the change is audited old → new |
| Restore rails | a manager, a wrong confirmation and an open trading session each refuse; the safety dump runs first and a failure stops the restore; a verification mismatch is reported as a failure, not a success |
| Authority | every role may run the three steps; managers see the run list; cashier download needs approval |
| Coupling | `import close.services` imports no other app's models; cross-app reads go through the caller's named service functions only |

## 8. Decisions where the PRD is silent

| # | Decision | Why |
| --- | --- | --- |
| K1 | Attempt stored as JSON on one row | the shape is per-denomination and changes with the set; a child table for a disposable draft is overkill |
| K2 | Expected cash recomputed inside the commit transaction | a sale completing mid-count must not produce a stale difference |
| K3 | PDF generated from the record, not from live queries | the report must not change after posting |
| K4 | A generated-column unique index for a running backup | MySQL has no partial index; "one run at a time" is enforced by the database, not a boolean in the service |
| K5 | Export verified by SHA-256 re-read | "copied" must mean the bytes arrived, not that a write call returned |
