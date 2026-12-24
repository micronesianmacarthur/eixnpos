# Close Register — Implementation Spec

- **Implements:** [`../prd/close.md`](../prd/close.md) · ADRs [0007](../adr/0007-close-is-the-only-posting-path.md), [0008](../adr/0008-close-report-pdf.md), [0009](../adr/0009-backup-runs-are-recorded.md), [0035](../adr/0035-close-report-written-as-json-for-the-accountant.md)
- **Conventions:** [`README.md`](README.md) · **Depends on:** `sales`, `customers`, `app_settings`, `users`

## 1. Models

| Model | Key columns |
| --- | --- |
| `Denomination` | `value` DECIMAL(12,2), `label`, `kind` (`COIN`/`BILL`), `display_order`, `is_active`, `version`, unique `(value, kind)` |
| `CloseAttempt` | `session` (unique), `started_by`, `step`, `keep_float`, `recounts`, `payload` JSON (counted/removed per denomination), `updated_at` |
| `CloseRecord` | `session` (unique), `opened_at`, `opened_by`, `closed_by`, `closed_at`, `opening_float`, `counted_total`, `kept_float`, `cash_tendered`, `cash_refunded`, `payments_received`, `expected_cash`, `difference`, `direction` (`OVER`/`SHORT`/`BALANCED`), `reason`, `recounts`, `denomination_set_version`, `cogs` DECIMAL(12,2) NULL (§4 step 5), `sales_count`/`void_count`/`return_count` INT NULL, `tax_included` DECIMAL(12,2) NULL, `discount_total` DECIMAL(12,2) NULL, `categories` JSON NULL (§4 step 5, ADR 0037) |
| `CloseReportFile` | `record` (unique, `PROTECT`), `status` (`WRITTEN`/`FAILED`), `filename`, `error` (nullable), `at` — the accountant's file's outcome (§5.2) |
| `CloseRecordLine` | `record`, `kind`, `label`, `value`, `counted_qty`, `removed_qty`, `kept_qty` |
| `BackupRun` | `started_at`, `finished_at`, `status`, `size_bytes`, `filename`, `triggered_by`, `trigger_source`, `error`, generated `running_marker` (§6) |
| `CloseAuditEntry` | extends `AuditBase`; subject is `sales.TradingSession` (`PROTECT`) — close started, committed and discarded |

`CloseRecord` and its lines are immutable (no update path; admin read-only). `CloseAttempt` is disposable.

`CloseRecord.cogs` is `NULL` on a record written before the costs section existed (the PDF then prints no
costs section, §5.1) and `0.00` on a closed session that sold nothing — the two read differently on
purpose. `CloseReportFile` is **not** immutable: a retry updates the record's one row (§5.2).

The six columns added by ADR 0037 — `sales_count`, `void_count`, `return_count`, `tax_included`,
`discount_total` and `categories` — are `NULL` on a record written before that decision, and the
report and the JSON omit what they cannot draw (§5.1, §5.2). `categories` is an ordered JSON list of
`{"name", "units", "net_sales", "cogs", "gross_profit"}` with money as 2dp strings and units as a
3dp string, frozen at commit with the category names in force at that moment.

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
5. `breakdown = sales.services.reporting.session_breakdown(session)` — counts, `tax_included`, `discount_total` and the sorted `CategoryTotal` rows (sales spec §1; ADR 0037) — and `cogs = sales.services.reporting.session_cogs(session)`, which is the sum of the **rounded** category COGS figures so the printed category rows add up to the record's total to the cent (§8 K13); insert `CloseRecord` (carrying `cogs`, `sales_count`, `void_count`, `return_count`, `tax_included`, `discount_total` and `categories` — the category rows as `{"name", "units", "net_sales", "cogs", "gross_profit"}` strings, in the order `session_breakdown` returns them) + `CloseRecordLine`s (snapshotting labels, values and the denomination-set version);
6. `session.state = POSTED`, `posted_by`, `posted_at`;
7. emit `core.events.session_posted` (sender = the session) inside the same transaction; the `app_settings` listener sets `localisation_frozen_at`. Close imports `core`, not `app_settings` — the freeze happens without this app knowing who cares;
8. delete the attempt; audit; return the record id;
9. **after the transaction has committed** (`transaction.on_commit`), write the accountant's JSON (§5.2) and record its outcome in `CloseReportFile` — `WRITTEN`, or `FAILED` with the error sentence. The write is best-effort by design: no error from it reaches the close, which is already committed, and the retry is `manage.py export_close_report <session>`.

After commit, `sales.complete_sale()` refuses the session (`409 session_posted`), which is the same lock path the PRD requires.

## 5. The report

### 5.1 PDF

`GET /api/close/{session}/report.pdf` — WeasyPrint renders `close/report.html` from the **close record only** (never live sales). Responses: `Content-Type: application/pdf`, `Content-Disposition: inline; filename="close-S-000012.pdf"`, `Cache-Control: no-store`. If the renderer raises, `500 pdf_render_failed` with the exception logged — never a blank PDF.

**What it prints.** One combined document of **at most three pages** (ADR 0037). Page 1, the
management page: the masthead (logo, business name, session reference); the meta rows (opened and
closed by and at, recounts, denomination set version); the **activity strip** — sales, voided
sales, returns and average sale; **takings by method** with a tender count per method beside
tendered, refunded and net; the **costs section** (below); the **cash walk** with its difference
box and the reason when non-zero; the **drawer outcome** — cash removed (`counted_total −
kept_float`) and kept float; and the stamps. Page 2, the **category summary**: category, units,
net sales, % of sales, cost of goods sold, gross profit, margin, with a total row and a footnote
that net sales excludes tax and agrees with net revenue. A long category table or reason may run
onto page 3; no other section moves. It prints **no denominations table** (ADR 0036, §8 K10) and
**no sign-off or signature lines**: the counted / removed / kept sheet stays on `CloseRecordLine`
and the close screen, and a signed cash count worksheet is deferred (ADR 0037).

**The costs section.** Seven rows, in this order: `revenue` — the record's takings rows' `net`
summed (tax-inclusive); `sales tax included` — the record's `tax_included`, printed as a
subtraction; `net revenue` — `revenue − tax_included`; `discounts extended` — the record's
`discount_total`; `cost of goods sold` — `CloseRecord.cogs`; `gross profit` — `net_revenue −
cogs`; `gross margin` — `gross_profit / net_revenue` as a percentage, half-up 1dp, `0.0%` when
net revenue is zero. All from the record (K3). When `cogs` is `NULL` (a record written before the
costs section existed) the section is omitted entirely; a closed session with no sales carries
`0.00` and prints zeros.

**The category summary.** Rows from `CloseRecord.categories`, in the stored order (net sales
descending, name ascending), one per category with `Units`, `Net sales`, `% of sales` (`net_sales
/ net_revenue`), `Cost of goods sold`, `Gross profit`, `Margin` (`gross_profit / net_sales`);
units printed with trailing zeros trimmed. The total row is the record's `revenue − tax_included`,
`cogs` and their difference, which equal the sum of the printed rows (K13). Absent when
`categories` is `NULL`; a session with no sales has `categories` `[]` and prints no category page.

**Old records.** A record whose new columns are `NULL` prints page 1 as it was written before ADR
0037 — no activity strip, no tax / net revenue / discount / margin rows (revenue, cost of goods
sold and gross profit only) — and no category page. The drawer outcome boxes print on old records
too, since `counted_total` and `kept_float` were always on the record.

**Downloading it.** The closed state and each row of the closed-session list offer **Download** beside the link that opens the PDF in a new tab: the app fetches `/api/close/{session}/report.pdf` through its own client (frontend §4, §7) and saves the bytes as the record's `report_filename` — `close-S-000012.pdf` — from a `blob:` URL. The viewer link stays a plain anchor (`target="_blank"`, `rel="noopener noreferrer"`): it displays the PDF and the browser can print it. The route, its headers and the bytes are unchanged; why a download must go through the app — a download manager reading a bare `401` for a cookie-less re-request — is frontend §7's.

### 5.2 The accountant's file

Every committed close writes `<export directory>/reports/accounting/01-raw/close-S-000012.json` after the transaction commits (§4 step 9), into the export directory in force — `settings.BACKUP_EXPORT_DIR`, or the admin's stored destination (§6) — never another path and with no new setting or panel. `01-raw` is the till's stage of the accountant's pipeline under `reports/accounting/`: the later stages (`02-cleaned`, `03-categorized`, `04-reconciliations`, `05-reports`) belong to the accountant's agent and the app neither creates, reads nor cleans them (ADR 0038). The drop directory `reports/accounting/01-raw/` is created if missing, parents included; the export directory above it never is. The file is written under a temporary name in the same directory and renamed into place, so a reader never sees a partial document.

The document is built from the close record alone (K3) and carries the accounting figures the PDF
prints, trimmed to what the accountant's agent uses (ADR 0037): the session's activity counts, the
average sale, the per-method tender count and the per-category units stay on the paper and are
**not** in the file.

```json
{
  "report": "close", "version": 3,
  "business_name": "MY STORE", "currency": "USD",
  "session": "S-000012",
  "opened_at": "2026-12-22T08:00:00+11:00", "opened_by": "Cashier",
  "closed_at": "2026-12-22T14:35:00+11:00", "closed_by": "Administrator",
  "recounts": 0, "denomination_set_version": 1,
  "revenue": "120.00", "sales_tax_included": "9.23", "net_revenue": "110.77",
  "discounts_extended": "5.00",
  "cogs": "73.50", "gross_profit": "37.27", "gross_margin_percent": "33.6",
  "takings": [{"method": "CASH", "tendered": "120.00", "refunded": "0.00", "net": "120.00"}],
  "cash_walk": {"opening_float": "40.00", "cash_tendered": "120.00", "cash_refunded": "0.00",
                "payments_received": "0.00", "expected_cash": "160.00", "counted_total": "160.00"},
  "kept_float": "100.00", "cash_removed": "60.00",
  "difference": {"amount": "0.00", "direction": "BALANCED", "reason": null},
  "categories": [
    {"name": "BEVERAGES", "net_sales": "110.77", "cogs": "73.50", "gross_profit": "37.27"}
  ],
  "generated_at": "2026-12-22T14:35:00+11:00"
}
```

- Money is a 2dp string (`"73.50"`), `recounts` is an integer, timestamps are ISO-8601 with the shop's offset; `gross_margin_percent` is a percentage string to 1dp (`"33.6"`) and `0.0` when net revenue is zero; no quantities appear anywhere — the per-denomination array was dropped in version 2 (ADR 0036) and category units are paper-only.
- `"report": "close"` and `"version": 3` are the contract: a change to a key or its meaning bumps `version`. Version 1 files (with a `denominations` array) and version 2 files keep their shape and are never rewritten. Version 3 adds `sales_tax_included`, `net_revenue`, `discounts_extended`, `gross_margin_percent`, `kept_float`, `cash_removed` and `categories`, and moves `gross_profit` from `revenue − cogs` to `net_revenue − cogs`.
- **Which version a record writes.** A record carrying the ADR 0037 columns (`tax_included` not `NULL`) writes the version-3 document; a record that has `cogs` but predates those columns writes the version-2 document (its keys as they were, `gross_profit = revenue − cogs`); a record with `cogs` `NULL` is `FAILED` as above. `"version"` in the file always names the shape it carries.
- `takings` holds one row per stored takings row, in the record's order, without the tender count; `categories` holds one row per frozen category in the record's order (net sales descending, name ascending) with `name`, `net_sales`, `cogs` and `gross_profit`; `cash_removed` is `counted_total − kept_float`; `difference.amount` is the record's signed `difference`, `direction` restates it and `reason` is `null` when balanced.
- `revenue`, `cogs` and `gross_profit` are always present in either version — the file is only written for records that carry `cogs`.

**The outcome.** One `CloseReportFile` row per record: `WRITTEN` with the filename, or `FAILED` with the error sentence — the same shape as `BackupRun`'s. A failure changes nothing about the close; its sentence reaches the screen through `RecordRowSerializer.report_file_error` — the error when `FAILED`, `null` otherwise — so the closed state and the closed-session list show it only when it failed. `manage.py export_close_report <session>` writes a failed record's file again and updates its row; `--all` covers every record that has no `WRITTEN` row. The record is the only input, so a second write is byte-identical.

**Writing it again from the screen.** `POST /api/close/{session}/report-file` — every role may call it, since a retry writes only the derived file from the immutable record — loads the closed session's record, calls `services.report.write(record)` (the same function the commit's post-commit step and the management command call) and answers `200` with the record row in the shape every record route returns (`RecordRowSerializer`, as `GET /api/close/{session}`): `report_file_error` is `null` when the write succeeded and the new sentence when it failed again. An open session is `404`, like the PDF's; nothing on the record changes. The screen shows **Write again** only where it shows the notice (`report_file_error` set) — the closed state and the closed-session row — disabled while the retry runs and gone with the notice once the row turns `WRITTEN`. There is no dismiss and no other route by which the notice clears.

**Restore.** The reports directory is a host directory beside the dumps and is not rolled back with the database (ADR 0035 §8): after a restore to an earlier dump, files for later sessions remain, and that is accepted.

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
| Report contents | the PDF prints the masthead, meta rows, activity strip (sales, voided sales, returns, average sale), takings with tender counts, the costs section (revenue, sales tax included, net revenue, discounts extended, COGS, gross profit, gross margin), the cash walk, difference, reason, drawer outcome (cash removed, kept float), the category summary and stamps, and no denominations table — the rendered HTML carries no `Denominations` heading, no counted / removed / kept column and no sign/name line, whatever the record's lines; it renders at most three pages |
| Old records | a record whose ADR 0037 columns are `NULL` prints revenue, COGS and gross profit only — no activity strip, no tax / net revenue / discount / margin rows, no category page — and the drawer outcome boxes; a record with `cogs` `NULL` still prints no costs section |
| Report download | the Download action on the closed state and on a closed-session row fetches the PDF through the app's client, saves it as `record.report_filename` from a `blob:` URL and revokes the URL, and shows the error table's notice when the fetch fails; the viewer link stays a plain anchor to `/api/close/{session}/report.pdf` |
| COGS frozen | the record's `cogs` is the sum of the rounded per-category `qty × unit_cost` sums (sale lines less reversal lines, net of voids and returns); a void or a return reduces it by the cost of the goods it took back; a session with no sales carries `0.00`; a record written before the column existed carries `NULL` and the PDF prints no costs section |
| COGS rounding | a line whose `qty × unit_cost` carries a third decimal is not rounded individually — each category's exact sum is quantized half-up once to 2dp and the record's `cogs` is the sum of those rounded figures, so the printed category rows add up to the printed total to the cent |
| Costs on the report | the PDF prints revenue (the takings rows' net sum), sales tax included, net revenue = revenue − sales tax included, discounts extended, COGS, gross profit = net revenue − COGS and gross margin (1dp, 0.0% on zero net revenue), from the record alone; regenerating twice prints the same figures |
| Activity and tax figures | the record freezes `sales_count`, `void_count`, `return_count`, `tax_included` and `discount_total` from `session_breakdown`; sales tax included nets a void to zero and reduces by the tax on a return's returned value; discounts extended sums the non-voided sales' discounts |
| Category summary | the record freezes the category rows sorted by net sales descending then name; units, net sales (tax-exclusive, after discount) and COGS are net of voids and returns; a product with no category lands under `Uncategorised`; the rows' net sales and COGS sum to the record's net revenue and cogs; a category renamed after the close leaves the record and the report unchanged |
| Accountant's file | a committed close writes `reports/accounting/01-raw/close-S-000012.json` under the export directory from the record alone with the documented keys — `"report": "close"`, `"version": 3`, `sales_tax_included`, `net_revenue`, `discounts_extended`, `gross_margin_percent`, `kept_float`, `cash_removed` and `categories` (`name`, `net_sales`, `cogs`, `gross_profit`), no `denominations` key, no activity counts, average sale, per-method count or category units; money is 2dp strings and timestamps carry the shop's offset; a second write from the same record is the same bytes |
| Accountant's file version | a record predating the ADR 0037 columns writes the version-2 key set (`gross_profit = revenue − cogs`); a record carrying them writes version 3 (`gross_profit = net_revenue − cogs`); `cogs` `NULL` stays `FAILED` |
| Accountant's file failure | an unwritable or missing drop directory leaves the session closed and the record written, records the row `FAILED` with the sentence naming the path, and the closed state carries `report_file_error`; a written file leaves it `null` |
| Accountant's file retry | `export_close_report <session>` writes a failed record's file and turns the row `WRITTEN`; `--all` covers records with no row; the notice clears |
| Write again | `POST /api/close/{session}/report-file` rewrites `reports/accounting/01-raw/close-S-000012.json` from the record alone — the same bytes the management command writes — and answers the record row with `report_file_error` `null` and `CloseReportFile` `WRITTEN`; a failed retry answers the new sentence and leaves the notice; every role may call it; an open session is `404`; the closed state and the closed-session row show the Write again action only when `report_file_error` is set, and no dismiss exists |
| Drop directory | the write creates `reports/accounting/01-raw` under an existing export directory (parents included) when it is missing and creates nothing else under `reports/` — `02-cleaned` … `05-reports` are never created; a missing export directory fails `FAILED` with the sentence naming the path and is not created |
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
| K6 | COGS computed from the sale lines' captured `unit_cost`, not re-read from layers | the captured cost is what the sale froze and what a reversal restores; the layer ledger stays inventory's to explain (ADR 0035 §1) |
| K7 | Sum exact, round once, half-up, to 2dp; the **category** is the rounding boundary for COGS since ADR 0037 (K13) | per-line rounding drifts by up to half a cent a line and the report prints totals only (ADR 0035 §1); rounding each category once and summing keeps the printed category rows equal to the printed total |
| K8 | The write's outcome lives on `CloseReportFile`, not on the record | the close record is immutable and a file's fate is not a close fact (ADR 0035 §6) |
| K9 | `reports/accounting/01-raw/` inside the export directory, no new setting | the export volume is already mounted and admin-settable, one copy off the machine carries both, and the restore list reads only the top level (ADR 0035 §7, ADR 0038) |
| K10 | No denomination sheet on the report or in its JSON; the JSON contract goes 1 → 2 | the counted / removed / kept sheet is the record's detail, read on the close screen; the paper and the accountant's file are the figures, and dropping a contract key bumps the version (ADR 0036) |
| K11 | The failed accountant's file is repaired by writing it again, not dismissed | the row is the source of truth — a written file clears the notice by itself, while a dismiss would hide a document that is still missing; `write(record)` is deterministic from the immutable record, so the retry is the fix and the screen button is the same call as the command (ADR 0035 §6) |
| K12 | One combined report of at most three pages: management page 1, category summary page 2; no denomination grid, no sign-off lines, no separate cash count worksheet | the owner's settled shape (ADR 0037): one file to open and file, trimmed to the accountant's needs; the grid stays on the close screen and a signed worksheet is deferred until a need arises |
| K13 | Each category's COGS is its exact `qty × unit_cost` sum quantized half-up once to 2dp; the record's `cogs` is the sum of those rounded figures | the printed category rows must add up to the printed total to the cent; a single whole-session rounding leaves a visible one-cent disagreement on some sessions (supersedes the whole-session boundary of K7) |
| K14 | A category is the product category of the line's product at close, frozen by name; no category is `Uncategorised`; a return line's money is recomputed by sales' S9 telescoping rule, never stored on the line | the record must regenerate years later without reading the catalogue, so the name is snapshotted; the S9 rule is deterministic over immutable rows, so adding a sales column would buy nothing |
| K15 | The accountant's file is version 3 and trimmed: no activity counts, average sale, per-method tender count or category units; pre-ADR-0037 records keep the version-2 document | the owner's "trim to what the accountant will use"; the agent reads `version` to know which keys exist, and a record written under a shape is never rewritten into another |
| K16 | Gross profit is `net revenue − cogs` and gross margin is `gross_profit / net_revenue` at 1dp (0.0% on zero net revenue) | retail prices include tax, so the tax extracted is a liability, not revenue; the margin is what the accountant posts from (amends ADR 0035 clause 1) |
| K17 | The till writes only its own stage, `reports/accounting/01-raw/`; `02-cleaned` … `05-reports` are the accountant's agent's and the app never creates, reads or cleans them; legacy files in `reports/` are left where they are | one directory for the agent to read as raw input; the stages after the raw drop are the agent's working files, and the app does not touch files it wrote under another rule (ADR 0038) |
