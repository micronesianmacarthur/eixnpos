# Inventory Adjustments — Product Requirements Document

## Status

- **Status:** Draft for review
- **Date:** 2026-12-07
- **Owner:** Product / Engineering
- **Related:** [`../base.md`](../base.md), [`inventory.md`](inventory.md), [`users.md`](users.md), [`sales.md`](sales.md), [`../glossary.md`](../glossary.md), [`../spec/inventory-adjustments.md`](../spec/inventory-adjustments.md) (implementation spec)
- **ADRs:** [`../adr/0015-fresh-ledger.md`](../adr/0015-fresh-ledger.md), [`../adr/0016-stock-adjustments-are-manager-posted.md`](../adr/0016-stock-adjustments-are-manager-posted.md), [`../adr/0017-stock-adjustment-is-one-two-phase-document.md`](../adr/0017-stock-adjustment-is-one-two-phase-document.md), [`../adr/0018-adjustment-posts-measured-difference.md`](../adr/0018-adjustment-posts-measured-difference.md), [`../adr/0019-adjustment-post-is-all-or-nothing.md`](../adr/0019-adjustment-post-is-all-or-nothing.md), [`../adr/0020-found-stock-cost-is-stated.md`](../adr/0020-found-stock-cost-is-stated.md), [`../adr/0022-adjustment-causes-are-coded.md`](../adr/0022-adjustment-causes-are-coded.md), [`../adr/0023-posted-adjustment-is-the-count-record.md`](../adr/0023-posted-adjustment-is-the-count-record.md), [`../adr/0024-count-is-blind-while-open.md`](../adr/0024-count-is-blind-while-open.md), [`../adr/0025-one-open-adjustment-at-a-time.md`](../adr/0025-one-open-adjustment-at-a-time.md)
- **Back-office area:** Inventory (tab: Adjustments)

## Purpose

Define the v1 flow that brings recorded stock back into agreement with the shelf. A manager initialises an adjustment, anyone on the floor may fill its count sheet, and a manager posts it. Posting writes the stock movements and the costed FIFO layer change that Inventory's ledger already expects ([`inventory.md`](inventory.md) §3.4).

This is the document [`inventory.md`](inventory.md) §Deferred and [`sales.md`](sales.md) §Deferred point at. Anything not listed here is out of scope.

## Problem

The ledger will not stay equal to the shelf. Breakage, theft, personal use, samples and plain miscounts all remove or add stock with no supplier, no sale and no repack behind them. Today there is no way to record that:

- leaving it unrecorded makes on-hand, FIFO valuation and the low-stock list all wrong, and every downstream figure inherits the error;
- fabricating a receiving record invents a supplier purchase and a cost that never happened, and corrupts the receiving history that reporting trusts;
- adjusting the count instead of recording the difference hides the loss, which is the one number the owner needs.

Two events make this concrete. Cutover from the previous till is a physical count ([ADR 0015](../adr/0015-fresh-ledger.md)): opening stock enters a quantity, and only a count can confirm the shelf and the ledger agree. After trading starts, a damaged case or a missing unit is the daily case, and it needs a record that names the product, the quantity, the reason and the person who posted it.

## Goals

- One audited document for every stock change that is not a receive, opening stock, repack, sale or reversal.
- Count the shelf without stopping trade, and post the result later against the stock that is actually there.
- Manager authority over what reaches the ledger; the floor's labour is not gated on the manager being present.
- Costed: an adjustment consumes or creates FIFO layers, so valuation moves by a stated amount rather than a guessed one.
- Reportable: variance by product, reason, period and value.
- Usable from the till workstation, keyboard and mouse, in the same Inventory area as receiving and repack.

## Non-goals (v1)

- **Cashier-posted adjustments, and any supervisor-PIN or queued/remote approval path for stock** ([ADR 0016](../adr/0016-stock-adjustments-are-manager-posted.md)).
- **A separate top-level menu item** — the area lives inside Inventory's own navigation ([`../base.md`](../base.md) Navigation).
- Scheduled cycle-count programmes, count calendars or reminders.
- Barcode/RFID counting, count sheets on phones or tablets.
- Non-stock products: they carry no quantity and no layers, so they cannot be counted or adjusted.
- Editing a posted adjustment, or adjusting a counted figure to remove a difference. The difference is the record, exactly as the close register treats its cash difference ([`close.md`](close.md) §Definitions).
- Correcting a receiving record through an adjustment; receiving correction is its own deferred document ([`inventory.md`](inventory.md) §Deferred).

## Users and permissions

| Capability | Cashier | Manager | Admin |
| --- | --- | --- | --- |
| Start a stock adjustment (create an `OPEN` sheet) | No | Yes | Yes |
| Populate a stock count sheet (counted quantity, cause and note while `OPEN`) | Yes | Yes | Yes |
| Post an adjustment | No | Yes | Yes |
| View posted adjustments and the stock variance report | Yes | Yes | Yes |

Notes:

- These rows are the authority for the feature; [`users.md`](users.md) §Users and permissions carries the same rows and remains the single matrix for the whole app.
- A manager posting their own count needs no second account — posting is a role capability, not an approval (§4 of [`users.md`](users.md) is sales-only, per [ADR 0016](../adr/0016-stock-adjustments-are-manager-posted.md)).
- A cashier who finds breakage with no manager present cannot post it; the open sheet waits for a manager. There is no queuing, no remote approval and no cashier self-post in v1.
- The "view" row is a default, not an interview decision: cashiers already see the movement ledger and stock figures, and a variance they cannot see is one they cannot report.

## Definitions

Terms are defined in [`../glossary.md`](../glossary.md) under **Stock and operations** — stock adjustment, stock count sheet, adjustment difference, adjustment cause — and are not redefined here. **Opening stock** is the cutover-only path for stock this ledger has never held; an adjustment never substitutes for it.

## Functional requirements

### 1. The adjustment document

#### 1.1 Start

- A manager or admin starts an adjustment from Inventory › Adjustments; the document is created in `OPEN` state with an operator and a start time. A cashier has no start action.
- Starting posts nothing: an `OPEN` sheet that is never posted changes no stock, and cancelling it leaves its lines as a record (§1.4).

#### 1.2 Populate

- While `OPEN`, any signed-in user (cashier, manager, admin) may fill the count sheet: add a product, enter its counted quantity and a reason, edit an earlier entry, or save and return later.
- Each line stores the **expected quantity** — the on-hand the system reported when that line was counted — and the **counted quantity**, and fixes their difference at that moment.
- An `OPEN` sheet has no effect on stock, valuation, low stock or any dashboard figure ([ADR 0017](../adr/0017-stock-adjustment-is-one-two-phase-document.md)).
- Two users may fill the same open sheet; the last saved change to a line wins, and the sheet records who touched it and when. (Per-line edit attribution is confirmed in the spec.)

#### 1.3 Post

- Only a manager or admin posts. Posting is a single transaction: every line writes one stock movement with source `ADJUSTMENT`, applies its FIFO layer change, and the header moves to `POSTED`.
- Posting requires explicit confirmation naming the number of lines and the net quantity and value change.
- A posted adjustment is immutable: no edit, no delete, no un-post. A correction is a second adjustment.
- A duplicate submit, or a replayed `Idempotency-Key`, returns the first result rather than posting twice.

#### 1.4 Cancel, and one sheet at a time

- **At most one `OPEN` adjustment exists at a time.** Starting another while one is open is refused, naming the open sheet and who started it ([ADR 0025](../adr/0025-one-open-adjustment-at-a-time.md)).
- Cancelling is a manager or admin action, recorded with actor and time. It keeps the lines, posts nothing, and is final: a cancelled sheet is never reopened and stays in the list and history.
- Carrying a sheet across days is legitimate — there is no automatic expiry, and an open sheet does not vanish overnight.

### 2. Posting arithmetic

- Posting applies each line's measured difference to the on-hand at the moment of posting. It never sets on-hand equal to the counted quantity ([ADR 0018](../adr/0018-adjustment-posts-measured-difference.md)).
- Stock movements that happened while the sheet was open — sales, repacks, receipts, opening stock, reversals — are neither rewritten nor re-costed. The adjustment is additive to them.
- A negative difference consumes FIFO layers oldest-first, at the cost those layers carry. A positive difference creates a new layer at a cost settled in §3.
- The variance is reported as measured, with the time it was measured, so a loss belongs to the count that found it rather than to the post that filed it.
- Posting is one transaction, idempotent per `Idempotency-Key` scope `inventory.adjustment`: a replayed submit returns the first result, never a second movement.

### 3. Refusals

- A difference larger than the stock on hand is refused, never capped: the post fails in full, the sheet stays `OPEN` with its lines intact, and the error lists each offending line with the counted quantity, the current on-hand and the quantity that cannot be applied ([ADR 0019](../adr/0019-adjustment-post-is-all-or-nothing.md)).
- The remedy is a re-count of the affected lines, then post again. There is no override, no exclusion and no partial post in v1.
- A positive difference on a product with **no FIFO layers at all** is refused: stock this ledger has never held enters through Opening Stock, not through a count ([`inventory.md`](inventory.md) §5, [ADR 0015](../adr/0015-fresh-ledger.md)). The error names Opening Stock. A product that has layers may still be adjusted upward, because found stock is a real case.
- Nothing is half-written: a posted adjustment always equals a complete count that was true when it was taken.

### 4. Cost

- A positive line carries a unit cost entered by the manager at posting, prefilled with the newest remaining layer's cost, or the product's catalog cost when it has no layers ([ADR 0020](../adr/0020-found-stock-cost-is-stated.md)).
- The prefill is a hint; the value stored is what the line carried when the post succeeded, and the new FIFO layer is created at that cost. A positive line with no cost cannot post.
- A negative line carries no entered cost: it consumes layers oldest-first and its value is what those layers cost.
- The report shows quantity and value per line, so found stock reads as value appearing rather than as a quantity-only change.

### 5. Cause

- Every posting line carries one **cause code** from a fixed seeded list: `BROKEN`, `MISSING`, `EXPIRED`, `SAMPLE`, `COUNT ERROR`, `OTHER` ([ADR 0022](../adr/0022-adjustment-causes-are-coded.md)). A line without a code cannot post.
- The manager picks a **default code** when starting the sheet (`COUNT ERROR` for a count, `BROKEN` for a single write-off); each line inherits it and may override it. The optional note carries detail a code cannot.
- Codes carry an **allowed direction**: `BROKEN`, `MISSING`, `EXPIRED` and `SAMPLE` describe stock leaving, so they are refused on a positive difference; `COUNT ERROR` and `OTHER` may go either way. A line whose code contradicts its difference cannot post.
- The variance report groups by code, product, category, period and operator.
- **Personal use is not an adjustment.** The owner taking stock is a sale on account to the owner customer, so revenue is recorded and the owner balance takes the charge ([`customers.md`](customers.md) §3).

### 6. The count sheet

- When starting a sheet the manager chooses its initial content: **all active stocked products**, **one category**, or **nothing** — and products may be added at any time while the sheet is `OPEN`. A full count starts as the first, a write-off as the third, a spot check as the first narrowed by category.
- Non-stock products never appear: they carry no quantity and no layers.
- Each line's expected quantity is read **when that line is counted**, never at sheet start, so a sheet filled over hours does not carry a stale figure from lunchtime.

### 7. What a posted document contains

- Every product on the sheet at posting appears on the document: counted (with expected, counted and difference) or marked `NOT COUNTED` ([ADR 0023](../adr/0023-posted-adjustment-is-the-count-record.md)).
- A counted line with no difference and a `NOT COUNTED` line each write no stock movement. The ledger records changes, not confirmations.
- The cause code is required on every line whose difference is not zero; a `NOT COUNTED` line carries no cause and no cost.
- A line's state is stored, never inferred from a blank field. The detail screen filters between differences, not counted, and all.
- An uncounted line stays uncounted: a posted document is immutable, so that product is counted on a later sheet.

### 8. Counting

- The count sheet is **blind** while open: no expected quantity and no difference is shown to anyone, whatever their role. Products are identified by name, SKU and category ([ADR 0024](../adr/0024-count-is-blind-while-open.md)).
- The differences are revealed on the **posting confirmation** — expected, counted and difference per line, with the net quantity and value — and published afterwards on the document and the variance report.
- There is no reveal control in v1, not even for a manager filling the sheet.
- Blindness is a UI rule, not a secret: on-hand stays visible on the Inventory product list, as it already is for every role.

### 9. Number

- Posting assigns the document its public number: `ADJ-` plus a zero-padded integer, allocated inside the post transaction from the shared sequence (`NumberSequence` name `adjustment`), following the pattern of `RET-` and `PAY-` ([`../spec/sales.md`](../spec/sales.md) §1, [`../spec/customers.md`](../spec/customers.md) §2).
- The stored value is an integer; the pad is presentation only and widens past six digits rather than wrapping.
- An open sheet has no public number — only one can be open, so "the open count" is unambiguous — and a cancelled sheet never consumes one. The sequence therefore has no gaps from work that was never posted.

## UI/UX requirements

- The Inventory area gains an **Adjustments** tab: a list of documents showing the open sheet pinned at the top with **Resume**, then posted and cancelled documents with `ADJ-` number (or "open"), scope, who started, who posted and when. **Start count** is manager-only.
- Starting is a small dialog: scope (all stocked products / one category / nothing), the default cause code, and an optional document note. Starting opens the sheet immediately.
- The sheet is one table — product, quantity, cause, note — built for a keyboard: search-or-add a product in a single field, `Enter` to save the row and move down, `Tab` across quantity and cause. A row saves on entry, so walking away loses nothing.
- **No expected quantity and no difference is shown anywhere on the sheet** ([ADR 0024](../adr/0024-count-is-blind-while-open.md)); product name, SKU and category are shown instead.
- Posting opens a confirmation panel: expected, counted, difference and value per line, the net quantity and value, and how many lines will post. A refusal lists the offending lines and leaves the sheet open on the same screen.
- The document detail opens on **differences only**, with filters for not counted and all ([ADR 0023](../adr/0023-posted-adjustment-is-the-count-record.md)).
- A blank quantity is `NOT COUNTED`, never zero. Archived products render "(archived)". All text input is uppercased per [`../base.md`](../base.md) Input conventions, the note included.
- Accessibility: labelled inputs, focus order following the table, dialog semantics on the start and post confirmations, and keyboard-only operation end to end.

## Data and audit requirements

Inventory owns both tables and posts into the ledger it already owns.

| Table | Columns |
| --- | --- |
| `StockAdjustment` | `number` INT unique, null until posted; `state` (`OPEN`/`POSTED`/`CANCELLED`); `started_by`, `started_at`; `default_cause`; `note`; `posted_by`, `posted_at`; `cancelled_by`, `cancelled_at`; `version` |
| `StockAdjustmentLine` | `adjustment` FK; `product` FK `PROTECT`; `expected_qty` DECIMAL(10,3), null until counted; `counted_qty` DECIMAL(10,3) null; `difference_qty` DECIMAL(10,3) null; `unit_cost` DECIMAL(12,2) null, positive lines only; `cause_code`; `note`; `state` (`COUNTED`/`NOT_COUNTED`); `touched_by`, `touched_at` |

- Money 2dp, quantity 3dp, half-up at money boundaries ([`../adr/0013-money-storage.md`](../adr/0013-money-storage.md)). Timestamps stored UTC; every displayed time and every report range uses the shop timezone ([`../base.md`](../base.md) Time conventions).
- Stock movements carry `source_type = ADJUSTMENT` and `source_id` the adjustment, operator the posting manager, and the line's cause code and note so the product's history explains itself without a second lookup. A loss writes one movement per layer consumed, a gain writes one; a zero difference and a `NOT COUNTED` line write none.
- Posted documents and lines are immutable, including in the Django admin, where both are registered read-only. A cancelled sheet keeps its lines read-only. An open sheet is editable, with `touched_by`/`touched_at` on every line.
- One `OPEN` adjustment per store, enforced in the database by a unique index over a generated column that is set only while `OPEN` — MySQL has no partial indexes — and not only by a service check ([ADR 0025](../adr/0025-one-open-adjustment-at-a-time.md)).
- Every post and cancellation is audited with actor and time; posted lines keep resolving archived products.

## Dependencies

| Dependency | Why |
| --- | --- |
| Inventory | FIFO consumption and creation, the movement ledger, the no-negative invariant, the on-hand denormalisation ([`inventory.md`](inventory.md) §3). |
| Users | The capability rows for start, populate and post, and operator attribution on every document, line and movement ([`users.md`](users.md) §Users and permissions). |
| Core | `NumberSequence` name `adjustment`, money rounding, the audit base. |
| App Settings | The shop timezone, for displayed times and report bucketing. |
| Sales | No code dependency; sales move stock while a sheet is open, which is what forces re-validation at posting ([ADR 0018](../adr/0018-adjustment-posts-measured-difference.md), [ADR 0019](../adr/0019-adjustment-post-is-all-or-nothing.md)). |

## Reporting requirements (v1 minimum)

- **Variance report**: a summary strip — value lost, value found, net, and a row per cause code — above the line list for the selected range, defaulting to the current month and bucketed in the shop timezone. Filters: product, category, cause, direction.
- **Count coverage**: per document, how many lines were counted, how many were not, and which products were skipped.
- **Stock movement history**: adjustment movements appear beside sales, receives and repacks, each naming its `ADJ-` number, cause and note.

## Deferred / Future

| Item | Why deferred | Follow-up |
| --- | --- | --- |
| Scheduled cycle-count programme, count reminders | A routine, not a rule; v1 counts on demand | Adjustments v2 |
| Barcode/RFID counting, count sheets on phones | v1 is a workstation | Hardware integration |
| Cause codes configurable in settings | The list is document-level ([ADR 0022](../adr/0022-adjustment-causes-are-coded.md)) | Adjustments v2 |
| Partial post, line exclusion, override of a refusal | The refusal is the safeguard ([ADR 0019](../adr/0019-adjustment-post-is-all-or-nothing.md)) | Not planned |
| Reopening a cancelled sheet, editing a posted adjustment | Immutability is what the ledger's trust rests on | Not planned |
| Multiple stock locations, per-shelf counts | No location model in v1 | Locations spec |
| Personal use recorded as an adjustment | Personal use is a sale on account to the owner customer | Not planned |

## Cross-PRD notes

- [`inventory.md`](inventory.md): the "stock counts, cycle counts, damage/shrinkage (deferred)" non-goal is replaced by a pointer here; §3.4 gains `stock adjustment` as a movement source; the two deferral rows are removed; the permissions notes gain the adjustment rows and the open-sheet exception to "no inventory session gate".
- [`sales.md`](sales.md): the blind-return deferral row now points here.
- [`users.md`](users.md): three capability rows added (start, populate, post); §4.1 records that supervisor approval is not extended to inventory; Related updated.
- [`../base.md`](../base.md): feature list, product-requirements list and "Next up" point here; "an approver" is read as the manager's post ([ADR 0016](../adr/0016-stock-adjustments-are-manager-posted.md)).
- [`../glossary.md`](../glossary.md): physical inventory count, stock adjustment, count sheet and adjustment difference added, with the stock difference explicitly not the close register's over/short.
- [ADR 0015](../adr/0015-fresh-ledger.md): the stale "counting flow not yet specified" sentence now points here.
- [`../spec/README.md`](../spec/README.md): the app-to-table table gains `StockAdjustment` and `StockAdjustmentLine`, and the spec list gains this feature's spec.

## Acceptance criteria

1. **Start**: a manager starts a count choosing all stocked products, one category or nothing, and the sheet opens. A second start while one is open is refused, naming the open sheet. A cashier has no start action and a direct request is refused server-side.
2. **Populate**: a cashier opens the open sheet, adds products, enters counted quantities, causes and notes, and saves. Stock, valuation, low stock and the dashboard are unchanged.
3. **Blind**: the open sheet's payload carries no expected quantity and no difference, for every role.
4. **Measured difference**: a line counted 9 against 12, posted after three further sales, leaves stock at 6 and reports −3; the three sales are untouched.
5. **All-or-nothing**: a line whose difference exceeds the current on-hand refuses the whole post, lists that line with its counted quantity and current on-hand, and leaves the sheet open with every line intact.
6. **Cost**: a positive line is prefilled with the newest layer's cost and is editable; posting creates the layer at the stored cost; a positive line without a cost cannot post.
7. **Cause**: every line with a difference needs a cause code; `BROKEN` on a positive difference is refused; the sheet default applies to new lines and can be overridden.
8. **Posted document**: every line on the sheet appears, counted or `NOT COUNTED`; a zero-difference line and a not-counted line write no movement; the detail screen opens on differences.
9. **Immutable**: a posted adjustment cannot be edited, deleted or un-posted through the API or the admin; a correction is a second adjustment.
10. **Numbering**: the number is assigned at posting as `ADJ-` plus a zero-padded integer, gapless across the store; an open or cancelled sheet has no number.
11. **Opening-stock boundary**: a positive difference on a product with no layers is refused, with an error naming Opening Stock.
12. **One open sheet**: the open sheet is visible and resumable on every device; cancelling is a manager action that keeps the lines, posts nothing and is final.
13. **Report**: the variance report shows value lost, value found, net and a row per cause code above the line list, defaults to the current month, and buckets ranges in the shop timezone.
14. **Idempotency**: a replayed post submit returns the first result and writes no second movement.
15. **Coupling**: the adjustment surface calls only inventory's own ledger services and imports no other app's models; a test pins it.

## Open questions

None. What remains is mechanism, and it belongs in the implementation spec rather than here.

