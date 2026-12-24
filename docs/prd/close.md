# Close Register — Product Requirements Document

## Status

- **Status:** Draft for review
- **Date:** 2026-12-06
- **Owner:** Product / Engineering
- **Related:** [`../base.md`](../base.md), [`sales.md`](sales.md), [`customers.md`](customers.md), [`users.md`](users.md), [`../glossary.md`](../glossary.md), [`../spec/close.md`](../spec/close.md) (implementation spec)
- **ADRs:** [`../adr/0005-trading-session.md`](../adr/0005-trading-session.md), [`../adr/0007-close-is-the-only-posting-path.md`](../adr/0007-close-is-the-only-posting-path.md), [`../adr/0008-close-report-pdf.md`](../adr/0008-close-report-pdf.md), [`../adr/0035-close-report-written-as-json-for-the-accountant.md`](../adr/0035-close-report-written-as-json-for-the-accountant.md), [`../adr/0036-close-report-carries-no-denomination-sheet.md`](../adr/0036-close-report-carries-no-denomination-sheet.md), [`../adr/0037-close-report-combined-document-and-category-summary.md`](../adr/0037-close-report-combined-document-and-category-summary.md)
- **Back-office area:** Close

## Purpose

Define the v1 Close Register capability: the three-step end-of-day flow — **cash count**, **cash removal**, **reconcile and close** — that is the only way a trading session is posted; the close record it writes; and the reconciliation report it produces as a server-generated PDF.

The trading session itself, its sales and its reversals belong to [`sales.md`](sales.md). This document owns counting, removal, reconciliation, closing, the close record and its report.

## Problem

A session can currently accumulate sales indefinitely with no way to end it. Without this feature the shop cannot:

- stop trading on a batch and make it final;
- establish what cash should be in the drawer, or what actually is;
- take the day's takings out while leaving a float for tomorrow;
- see whether the drawer balanced, and if not, by how much;
- produce a report it can keep, print, or hand to an accountant;
- take a backup at the one moment the data is complete and stable.

## Goals

- One deliberate, counted path from `OPEN` to `POSTED` — no uncounted close.
- A **cash count sheet** that mirrors how money is actually held: coins and bills, by denomination, twice — counted, then removed.
- An expected-cash figure derived from the session's own data plus a declared opening float.
- A difference that is shown, never smoothed away, and closable with a written reason.
- A close record that is immutable and complete enough to regenerate the report years later.
- A backup offered at the moment it is most valuable, never blocking the close.

## Non-goals (v1)

- Card/cheque settlement reconciliation (card is a stub; there is no settlement feed).
- Bank deposits, deposit slips, bank reconciliation, or matching to a statement.
- Safe/vault balances, petty cash, or cash movement outside the drawer.
- Multiple drawers or tills open at once; per-cashier drawers.
- Denomination editing UI inside the app (the set is seeded data, administered in Django admin).
- Storing generated PDFs, e-signatures, or report versioning.
- Scheduled or automatic backups; backup retention policy.
- Re-opening a closed session; correcting a close record.
- Partial closes, closing part of a session, or closing without a cash count.
- Currency conversion; multi-currency.

## Users and permissions

| Capability | Cashier | Manager | Admin |
| --- | --- | --- | --- |
| Open the Close register | Yes | Yes | Yes |
| Count cash and record removal (steps 1–2) | Yes | Yes | Yes |
| Reconcile and close the session (step 3) | Yes | Yes | Yes |
| Close anyway with a discrepancy reason | Yes | Yes | Yes |
| Resume another user's in-progress close | Yes | Yes | Yes |
| View close records and download reports | Yes | Yes | Yes |
| Trigger a backup | Yes | Yes | Yes |

Notes:

- **Closing is available to every role**, because the shop trades without a manager on site and a session left open across days merges them into one batch. This supersedes `users.md`'s earlier expectation that sign-off is manager/admin only.
- Closing is one-way and irreversible; the confirmation in §4.4 says so explicitly.
- Nobody can close a session they are not permitted to see, and no role has extra powers here — the audit trail distinguishes who did it.

## Definitions

| Term | Meaning |
| --- | --- |
| **Close register** | The three-step flow that counts, removes and closes an open trading session. |
| **Opening float** | The cash declared in the drawer when the session was opened. A session property, not a setting; the expected-cash figure is meaningless without it. |
| **Cash count** | The step-1 measurement: quantity entered per denomination, producing a counted total. |
| **Cash removal** | The step-2 movement: how many of each denomination leave the drawer, with the remainder kept as the next float. |
| **Kept float** | `counted − removed`; becomes the next session's opening float. |
| **Expected cash** | `opening float + cash tenders − cash refunded (voids and returns) + cash payments received on account` — what the drawer should hold if nothing was lost. |
| **Difference / over-short** | `counted − expected`, shown as `OVER`, `SHORT` or `BALANCED`. The counted value is never adjusted to remove it. |
| **Blind count** | Steps 1 and 2 hide the expected figure; it is revealed only in step 3. |
| **Close record** | The immutable result of a close: session, floats, counted and removed denominations, expected breakdown, totals, difference, reason, who and when. |
| **Close attempt** | A saved, resumable in-progress close for one session. Discarded when the close commits or after 24 hours of inactivity. |
| **Denomination** | One coin or note in the configured set: value, kind (coin/bill), label, display order. Seeded data, not code. |

## Functional requirements

### 1. Entry and preconditions

- Close Register is its own navigation entry, and the Dashboard links to it ([`dashboard.md`](dashboard.md)); the Sale screen and the Sales manager have no link and no post action ([ADR 0007](../adr/0007-close-is-the-only-posting-path.md)).
- The area lists the **open session** (reference, opened by, opened at, age, opening float, sales so far) and **closed sessions** with their close records.
- The flow requires an open session. With none: "No trading session is open — open one before closing." and the steps are unavailable.
- Any signed-in user may run the flow; one in-progress close exists per session (§8).
- An already-`POSTED` session has no Close action, only its report.

### 2. Step 1 — cash count

- A sheet built from the configured denomination set: coins first, then bills, each row showing the denomination label, a quantity input and a live subtotal, with a running total at the bottom.
- Quantities are whole numbers ≥ 0; an empty field counts as zero. No negative quantities, no fractional notes.
- The **opening float is displayed read-only** in the step header; it is a declared fact, not something being counted.
- The **expected cash figure is hidden** during steps 1 and 2 and appears only in step 3 (blind count).
- Keyboard-first: the sheet is one tab stop per denomination with `Enter` moving to the next, and the total updates on every keystroke.
- A zero total is permitted (an empty drawer is a valid, checkable fact).
- Step transitions save the attempt server-side; returning to the step shows the entered quantities.

### 3. Step 2 — cash removal

- The step shows the same denomination shape as step 1, with the counted quantities as context and a quantity to remove per denomination.
- **Kept float** is an input, prefilled with the session's opening float and editable. `removal total = counted total − kept float`.
- The system **proposes a removal breakdown** by denomination, largest first, using the counted quantities, so the default reaches the target total whenever the counted denominations allow it. The operator may adjust any line.
- Rules enforced server-side:
  - no denomination removes more than was counted: "You cannot remove more $5 bills than were counted.";
  - `sum(removed) = counted − kept float` exactly; otherwise "Removal must total X.XX — Y.YY still unaccounted.";
  - kept float cannot exceed the counted total: "You cannot keep more cash than was counted."
- The kept amount is displayed prominently: the operator is looking at tomorrow's opening float.
- Removal does not leave the shop's system in v1 — there is no bank, safe or vault record; the cash is simply no longer in the drawer (§Non-goals).

### 4. Step 3 — reconcile and close

#### 4.1 The reconciliation summary

- **Takings by method** for the session: cash, card (stub), cheque, on account — each from sale tenders, net of voids and returns.
- **Cash walk**, itemised so the arithmetic can be checked by eye:

  | Line | Source |
  | --- | --- |
  | Opening float | The session |
  | + Cash tenders | Sales in the session |
  | − Cash refunded | Voids and returns in the session |
  | + Cash payments received on account | Customers (pay-account payments taken in cash) |
  | = Expected cash | Computed |
  | Counted cash | Step 1 |
  | Difference | Counted − expected, as `OVER` / `SHORT` / `BALANCED` |

- **Denomination table**: counted, removed and kept quantity per denomination, with amounts.
- Only **cash** is compared; card, cheque and on-account are informational (§Non-goals).

#### 4.2 Balanced

- Difference = 0 → the primary action is **Close session**, with a confirmation that states the session reference, the counted total and that closing is irreversible.

#### 4.3 Discrepancy

- Difference ≠ 0 → two actions, **Recount** and **Close anyway**.
- **Recount** returns to step 1 with the entered quantities preserved, increments the attempt's recount counter, and changes nothing else.
- **Close anyway** requires a written reason (non-empty after trimming; up to 500 characters) and states the difference being accepted.
- The counted total is **never** adjusted to match the expected figure.
- The reason is recorded on the close record and printed on the report.

#### 4.4 Close

- Close commits in one transaction: the session becomes `POSTED` (stamped with who and when), the close record and its denomination lines are written, and the attempt is deleted.
- The confirmation states: "Close session S-000012? 47 sales · cash counted $1,842.10 · SHORT $3.45. Closing is irreversible — the session and its sales cannot be edited or voided."
- After commit the screen becomes the **closed state**: the report, the backup prompt (§7), and the download action.
- A sale completing after the commit is rejected with "The session was just closed — this sale was not completed"; a sale completing during the count is included if it commits before the close transaction, and the summary is computed inside that transaction.

### 5. The close record

Immutable once written; never edited, never deleted, and complete enough to regenerate the report without reading live sales data.

| Field | Notes |
| --- | --- |
| Session | Reference, opened by/at, closed by/at. |
| Opening float | As declared at session open. |
| Counted total | Sum of the counted denominations. |
| Kept float | `counted − removed`. |
| Denomination lines | One per denomination: kind, label, value, counted qty, removed qty, kept qty. |
| Takings by method | Cash, card, cheque, on account — net of voids and returns. |
| Cost of goods sold | The FIFO cost of the units the session sold, net of voids and returns, frozen at commit from the unit cost each sale line captured. `NULL` on a record written before the costs section existed. |
| Cash walk components | Cash tenders, cash refunded, payments received on account. |
| Expected cash | Computed at close; stored. |
| Difference | Amount and direction (`OVER` / `SHORT` / `BALANCED`). |
| Reason | Required when the difference is non-zero. |
| Recounts | How many times the operator recounted before closing. |
| Denomination set version | What the sheet was built from, so the PDF renders correctly later. |
| Sales, voided sales and returns | The session's activity counts, frozen at close. `NULL` on a record written before the counts existed. |
| Sales tax included | The tax extracted from the session's net takings (tax-inclusive prices), net of voids and returns, frozen at close. `NULL` on a record written before the section existed. |
| Discounts extended | The discounts given on the session's non-voided sales, frozen at close. `NULL` on a record written before the section existed. |
| Category totals | Per product category: units, net sales (excluding tax), cost of goods sold and gross profit, net of voids and returns, with the category names in force at close. `NULL` on a record written before the section existed. |

### 6. The report

- A **server-generated PDF** rendered from the same HTML template as the summary screen, produced on demand from the close record and never stored ([ADR 0008](../adr/0008-close-report-pdf.md)).
- **One combined document, at most three pages** ([ADR 0037](../adr/0037-close-report-combined-document-and-category-summary.md)). Page 1 is the management page: business name and session header; the session's activity — sales, voided sales, returns and average sale; takings by method with a tender count per method; **the costs section** (below); the cash walk with expected, counted and difference; the reason line when non-zero; the drawer outcome — **cash removed** and **kept float**; and "closed by" and "generated at" stamps. Page 2 is the **category summary** (below). A long category table or reason may run onto page 3; nothing else does. The **denominations sheet** — counted, removed and kept quantity and amount per denomination — is **not printed**: the sheet belongs to the close record and the close screen where the count was made, not to the paper ([ADR 0036](../adr/0036-close-report-carries-no-denomination-sheet.md)). There are **no sign-off or signature lines**; a signed cash count worksheet is deferred until a need arises.
- **The costs section** prints **revenue**, **sales tax included**, **net revenue**, **discounts extended**, **cost of goods sold**, **gross profit** and **gross margin**, in that order, from the close record alone. Revenue is the session's takings — tax-inclusive, because retail prices include tax — the sum of the takings rows' net; sales tax included is the tax extracted from those takings, net of voids and returns; net revenue is `revenue − sales tax included`; discounts extended is the discounts given on the session's non-voided sales; cost of goods sold is the FIFO cost of the units the session sold, net of voids and returns, frozen into the record at commit; gross profit is **`net revenue − cost of goods sold`** and it is not a profit-and-loss figure (rent, wages and every other cost lie outside the close record); gross margin is gross profit as a percentage of net revenue, one decimal place, `0.0%` when net revenue is zero.
- **The category summary** (page 2) prints one row per product category the session sold — category name, units, net sales (excluding tax), share of net sales, cost of goods sold, gross profit and margin — net of voids and returns, sorted by net sales; a product with no category appears under **Uncategorised**; the total row ties to net revenue and cost of goods sold on page 1 to the cent. The names and figures are frozen on the close record at commit: renaming or archiving a category later does not change an old report.
- A record written before the activity, tax, discount and category figures existed (all `NULL` on the record) prints page 1 as it was written — revenue, cost of goods sold and gross profit, without the activity strip, the sales-tax, net-revenue, discount or margin rows, and no category page. The drawer outcome prints on old records too, since counted total and kept float were always on the record.
- Available from the closed state and from the closed-session list, as `close-S-000012.pdf`: both places offer **Open** — the PDF in a new browser tab, readable and printable — and **Download**, which saves the file. The download goes through the app rather than the browser's own download, because a browser may hand a download to a download manager that re-requests the URL without the session and gets a `401`; saving must work whatever the operator's browser does with downloads.
- Regenerating later must produce the same figures, because they come from the close record rather than a fresh query.
- No printing integration: the file is downloaded and printed by whatever the operator uses.
- **The accountant's file.** Every committed close also writes the report as **JSON** for the accountant's agent: `<export directory>/reports/accounting/01-raw/close-S-000012.json` — the raw drop of the accountant's pipeline; the later stages (`02-cleaned`, `03-categorized`, `04-reconciliations`, `05-reports`) are the agent's and the app never touches them ([ADR 0038](../adr/0038-accountant-file-lands-in-reports-accounting-01-raw.md)) — one file per closed session, built from the close record alone and carrying the accounting figures the PDF prints — trimmed to what the accountant's agent uses ([ADR 0035](../adr/0035-close-report-written-as-json-for-the-accountant.md), [ADR 0037](../adr/0037-close-report-combined-document-and-category-summary.md)): `revenue`, `sales_tax_included`, `net_revenue`, `discounts_extended`, `cogs`, `gross_profit`, `gross_margin_percent`, `takings` by method, the `cash_walk`, `kept_float`, `cash_removed`, the `difference` with its reason, and `categories` (`name`, `net_sales`, `cogs`, `gross_profit` per category). The session's activity counts, the average sale, the per-method tender count and the category units are on the paper for the owner only and are not in the file; the change of `gross_profit` to net revenue less cost of goods sold is why the contract is **version 3**, and a record written before version 3 keeps writing the version-2 file. It is written after the close commits and **never changes the close outcome**. There is no format choice on screen and no download route: the PDF is the human copy and the JSON the machine one. The write's outcome is recorded beside the record (`CloseReportFile` — written, or failed with the reason) and a failure is shown on the closed screen and beside the record in the closed-session list, **only when it failed**; a written file shows no notice anywhere. `manage.py export_close_report <session>` writes a failed file again. Where the failure is shown, so is a **Write again** action — on the closed screen and beside the record in the closed-session list — that writes the file again from the record; when it succeeds the notice goes and nothing else is said. There is no dismiss: the notice clears when the file is written, never by hiding it. The `reports/accounting/01-raw/` directory sits inside the export volume and is not rolled back by a restore.

### 7. Backup prompt

- After the close commits, the closed state offers **Back up now** and **Skip**.
- **Back up now** triggers a server-side database dump to the configured backup path or mounted volume, showing running, succeeded or failed, with a retry action on failure.
- The prompt **never blocks** and never changes the close outcome: a failed dump leaves a closed, reconciled session.
- The backup outcome is **never on the close record** and never on the report; it is recorded as a `BackupRun` ([ADR 0009](../adr/0009-backup-runs-are-recorded.md)) so the dashboard can answer "did last night's backup work".
- The dump runs after the close has committed, so the backup contains the posted session.

### 8. Resuming and abandoning an attempt

- A close in progress is saved against the session (one attempt per session) at every step transition and on every field change that survives debounce.
- Returning to Close on any device resumes at the furthest step reached, with all entered quantities.
- An attempt is discarded when the close commits, when a user explicitly discards it (confirmation required), or after 24 hours of inactivity.
- A second user opening the same attempt is told who started it and when, and may continue or discard it.
- Leaving the flow changes nothing; the session stays `OPEN` and remains sellable.

## UI/UX requirements

- Three clearly numbered steps with the current step marked; no skipping backwards past step 1 (returning is allowed, skipping is not).
- The denomination sheet is a compact grid, not a long form; money columns right-aligned, monospace numerals.
- Totals are the largest typography on the screen; the difference in step 3 is the largest element on the page and carries text as well as colour (`OVER` / `SHORT` / `BALANCED`).
- Keyboard-first: tab order follows the sheet, `Enter` advances, `Shift+Enter` goes back one step.
- The blind count is absolute: no expected figure, no "difference so far", no colour hint in steps 1–2.
- Mobile clients can complete the whole flow; the sheet adapts to one column with the total pinned.
- Loading, error and empty states; a failed save of the attempt is visible and retryable rather than silent.
- Confirmation dialogs for close, discard, and close-anyway.

## Data and audit requirements

- Owned models: `CloseRecord`, `CloseRecordLine` (per denomination), `CloseAttempt`. `TradingSession` gains `opening_float` (owned by Sales, set at open).
- `Denomination` is reference data: value, kind (coin/bill), label, display order, version; seeded with the US set for the store's single currency and administered in Django admin in v1.
- Money is stored as `DECIMAL(12,2)` and rendered as a 2dp string at the API boundary, handled as a 2dp `Decimal` in code, half-up at money boundaries; quantities are integers ([ADR 0013](../adr/0013-money-storage.md)).
- The close record is immutable and complete: report generation reads it, never the live sales tables.
- `CloseRecord.cogs` (DECIMAL(12,2), nullable) freezes the session's cost of goods sold at commit; it is `NULL` on records written before the column existed.
- The accountant's file's outcome is recorded per close record on `CloseReportFile` — written, or failed with the reason — never on the close record itself. A failed write is shown; a successful one is silent.
- Deleting or editing a close record is impossible through any path, including the Django admin.
- Audit entries: close started (who/when), close committed (with the difference), close discarded, backup triggered and its outcome (log only).
- The close record and the session's `posted_at`/`posted_by` must be written in the same transaction, or a session could be posted without a record.

## Dependencies

| Dependency | Why |
| --- | --- |
| Sales | The trading session, its sales, tenders, voids and returns; and the `POSTED` transition this flow performs. See [`sales.md`](sales.md) §1–§10. |
| Customers | Cash payments received on account, which increase the expected cash in the drawer. |
| Users / RBAC | Any signed-in user may close; operator attribution on the close record. |
| App Settings | Business name and logo for the report header, currency formatting, the single currency, and the denomination set this register counts. See [`app-settings.md`](app-settings.md). |
| Dashboard | The entry link into Close and the backup card that reads `BackupRun` rows. See [`dashboard.md`](dashboard.md). |

## Reporting requirements (v1 minimum)

- **Close report** per session as one PDF of at most three pages (§6), with the category summary on page 2.
- **Accountant's file**: one JSON file per closed session (§6), written at close into `reports/accounting/01-raw/` under the export directory, carrying the accountant's trimmed set of the report's figures — revenue, sales tax included, net revenue, discounts extended, cost of goods sold, gross profit, gross margin, takings by method, the cash walk, kept float, cash removed, the difference and the category totals.
- **Close history**: sessions with open/close times, who closed, counted, expected, and difference.
- **Daily takings**: takings by method per session, net of reversals, from close records rather than live data.

## Deferred / Future

| Item | Why deferred | Follow-up |
| --- | --- | --- |
| Card/cheque settlement reconciliation | No settlement feed; card is a stub | Card integration spec |
| Bank deposits, deposit slips, bank reconciliation | Out of scope for a single drawer | Banking spec |
| Safe/vault and petty cash tracking | Money outside the drawer is unmodelled | Cash management spec |
| Denomination editor UI | Delivered by [`app-settings.md`](app-settings.md) §7 | Done |
| Stored PDF archive, e-signature, report versions | Regeneration from the close record is sufficient | Reporting v2 |
| Category summary | Delivered by [ADR 0037](../adr/0037-close-report-combined-document-and-category-summary.md) | Done |
| Signed cash count worksheet (count and removal grid with clerk sign-off) | The accountant's agent reads totals, not per-denomination quantities; the grid stays on the close screen | Cash handling spec, if the need arises |
| Per-product cost detail and the FIFO layer trail in the accountant's file | Totals are what the accountant asked for; the layer trail stays a query over the stock ledger | Reporting v2 |
| Scheduled / automatic backups, retention | Manual prompt is proportionate | Ops spec |
| Multiple drawers or per-cashier tills | One drawer per store in v1 | Multi-till spec |
| Re-opening a closed session | Closing is the immutability boundary | Not planned |

## Cross-PRD notes

- [`sales.md`](sales.md) §1.3 is replaced: posting happens **only** here, and the session bar has no Post action or link ([ADR 0007](../adr/0007-close-is-the-only-posting-path.md)).
- [`sales.md`](sales.md) §1.2 gains the opening float, declared at session open and defaulted from the previous close's kept float.
- [`users.md`](users.md)'s "Close / Reconciliation — sign-off expected manager/admin" row is superseded: any signed-in user may close.
- [`customers.md`](customers.md) §4.5 gains the statement that cash payments received on account are part of the drawer's expected cash, not merely reported alongside it.
- Close Register has its own navigation entry, and the Dashboard links to the same place ([`dashboard.md`](dashboard.md)); no other area links to it, and the Dashboard never offers a one-click close.

## Acceptance criteria

1. **Only path to POSTED**: no other screen offers a post/close action or links here; the Sale screen's session bar shows status only.
2. **Preconditions**: with no open session the flow is unavailable and says so; a posted session offers its report and no Close action.
3. **Step 1**: the sheet renders from the configured denominations, takes whole-number quantities, totals live, treats empty as zero, and shows the opening float but never the expected figure.
4. **Blind count**: no screen in steps 1–2 reveals expected cash, the difference, or a hint of it.
5. **Step 2 arithmetic**: removal is `counted − kept`, the kept float is prefilled from the opening float and editable, and the proposal is largest-denomination-first.
6. **Step 2 validation**: removing more than counted, keeping more than counted, or a removal total that does not match `counted − kept` are each rejected with the stated message.
7. **Step 3 walk**: the summary itemises float, cash tenders, cash refunds, payments received, expected, counted and the difference, and shows takings by method with non-cash methods as expected only.
8. **Balanced close**: a zero difference offers Close session with an irreversible-confirmation that states the session and counted total.
9. **Discrepancy**: a non-zero difference offers Recount and Close anyway; Close anyway requires a reason; Recount preserves the entered quantities and increments the recount count.
10. **Count integrity**: the counted total is never adjusted to remove a difference, in any path.
11. **Commit**: closing stamps the session `POSTED` with actor and time, writes the close record and lines in the same transaction, deletes the attempt, and is audited.
12. **Race**: a sale completing after the commit is rejected; a sale completing before the commit is included in the summary; the summary is computed inside the close transaction.
13. **Record**: the close record holds floats, counted and removed denominations, expected breakdown, totals, difference, reason, recounts and the denomination set version; it cannot be edited or deleted by any path including Django admin.
14. **Report**: the PDF regenerates from the close record alone, is one combined document of at most three pages, prints the management page (activity counts, takings by method with tender counts, costs, cash walk, difference, reason, cash removed and kept float) and the category summary, carries no denomination sheet and no sign-off lines, is named `close-S-000012.pdf`, and is never stored.
15. **Backup**: the closed state offers Back up now and Skip; a failure never affects the close; nothing about the backup appears on the close record or the report; the dump runs after the commit.
16. **Resume**: an interrupted close resumes on any device at the furthest step with all quantities intact; the attempt is discarded on commit, on explicit discard, or after 24 hours of inactivity.
17. **Permissions**: every role can open, count, remove, close, view records and download reports; the operator and closer are both recorded.
18. **No currency or denomination hardcoding**: the sheet is built from reference data, and swapping the denomination set changes the screens without a code change.
19. **Costs on the record**: the close record freezes the session's cost of goods sold, sales tax included, discounts extended, activity counts and category totals; a void or return in the session reduces them as §6 says; the PDF prints revenue, sales tax included, net revenue, discounts extended, cost of goods sold, gross profit (`net revenue − cost of goods sold`) and gross margin from the record alone; a record written before the section existed prints none of it and no category page.
20. **Accountant's file**: every committed close writes `close-S-000012.json` under `reports/accounting/01-raw/` in the export directory, from the close record alone, carrying the accounting figures of the report (revenue, sales tax included, net revenue, discounts extended, cogs, gross profit, gross margin, takings, cash walk, kept float, cash removed, difference, categories) and not the activity counts, average sale, per-method counts or category units, `version` 3; a record written before those figures keeps its `version` 2 file; a failed write never affects the close and is shown on the closed screen only when it failed; a written file shows no notice.
21. **Download**: the closed state and the closed-session list each offer Open (the PDF in a new tab) and Download (the file saved as `close-S-000012.pdf`), and the download succeeds even when the browser routes its downloads through a download manager.
22. **Write again**: a failed accountant's file is written again from the closed state or from beside the record in the closed-session list; the success clears the notice and the file lands under `reports/accounting/01-raw/` with the bytes a retry would write, a second failure leaves the notice carrying the new sentence, and no path dismisses the notice while the file is missing.
23. **Category summary**: page 2 lists each product category the session sold — units, net sales excluding tax, share, cost of goods sold, gross profit and margin — net of voids and returns, with uncategorised products under `Uncategorised`; its rows add up to the net revenue and cost of goods sold printed on page 1 to the cent; the names are those in force at close; a record written before the section existed prints no category page.

## Open questions

None. Any implementation-detail ambiguity should be captured in a follow-up implementation/spec document, not as a PRD open question.
