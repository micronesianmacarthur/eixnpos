# Inventory Adjustments — Implementation Spec

- **Implements:** [`../prd/inventory-adjustments.md`](../prd/inventory-adjustments.md) · ADRs [0016](../adr/0016-stock-adjustments-are-manager-posted.md), [0017](../adr/0017-stock-adjustment-is-one-two-phase-document.md), [0018](../adr/0018-adjustment-posts-measured-difference.md), [0019](../adr/0019-adjustment-post-is-all-or-nothing.md), [0020](../adr/0020-found-stock-cost-is-stated.md), [0022](../adr/0022-adjustment-causes-are-coded.md), [0023](../adr/0023-posted-adjustment-is-the-count-record.md), [0024](../adr/0024-count-is-blind-while-open.md), [0025](../adr/0025-one-open-adjustment-at-a-time.md)
- **Conventions:** [`README.md`](README.md) · **Django app:** `inventory` — two new tables, one new service module (`inventory.adjustments`); no new app
- **Depends on:** `users` (roles, approval-free), `app_settings` (shop timezone), `core` (sequences, money, audit base) · **Used by:** nothing calls in; the dashboard reads stock, which this changes

## 1. Models

**`StockAdjustment`**

| Column | Type | Notes |
| --- | --- | --- |
| `number` | int, null | `ADJ-` sequence, assigned inside the post transaction; null while `OPEN` or `CANCELLED` |
| `state` | enum | `OPEN`, `POSTED`, `CANCELLED` |
| `started_by`, `started_at` | FK, datetime | not null |
| `scope_kind`, `scope_category` | enum (`ALL`/`CATEGORY`/`NONE`), FK null | what the sheet was seeded with |
| `default_cause` | enum | one of the six codes |
| `note` | varchar(500), null | document note, uppercased |
| `posted_by`, `posted_at` | FK, datetime, null | set once |
| `cancelled_by`, `cancelled_at` | FK, datetime, null | set once |
| `cancel_reason` | varchar(500), null | optional |
| `version` | int | optimistic locking for header edits (scope, note); line counts are last-write-wins, as the PRD requires |

**`StockAdjustmentLine`**

| Column | Type | Notes |
| --- | --- | --- |
| `adjustment` | FK, `CASCADE` | |
| `product` | FK, `PROTECT` | archived products resolve |
| `expected_qty` | DECIMAL(10,3), null | written on the first count only (§5) |
| `state` | enum | `COUNTED` or `NOT_COUNTED` — stored, never inferred from a blank field |
| `counted_qty` | DECIMAL(10,3), null | required when `state = COUNTED` |
| `difference_qty` | DECIMAL(10,3), null | `counted − expected`, stored, never recomputed |
| `unit_cost` | DECIMAL(12,2), null | positive differences only |
| `cause_code` | enum, null until the line has a difference | |
| `note` | varchar(500), null | |
| `touched_by`, `touched_at` | FK, datetime | last writer wins |

Constraints:

- `CHECK (difference_qty IS NULL OR difference_qty = counted_qty - expected_qty)`
- `CHECK (counted_qty IS NULL OR expected_qty IS NOT NULL)`
- `CHECK (state = 'NOT_COUNTED' OR counted_qty IS NOT NULL)`
- `CHECK (state = 'COUNTED' OR (counted_qty IS NULL AND difference_qty IS NULL))`
- `CHECK (unit_cost IS NULL OR difference_qty > 0)`
- `UNIQUE (adjustment, product)` — one line per product per document (A1)
- `UNIQUE (number)`; `UNIQUE (open_guard)` where `open_guard` is a generated column `IF(state = 'OPEN', 1, NULL)` — MySQL has no partial unique index (A5)

`state` has no `DRAFT`; an `OPEN` row is the draft (ADR 0017). Immutability: `StockAdjustment.save()`/`delete()` raise when `state = 'POSTED'`, and every line write goes through the service which refuses unless `OPEN`; both models are registered read-only in the admin.

## 2. Counting: what the sheet shows

The serializer is **state-shaped**, not role-shaped:

| Field | `OPEN` sheet | `POSTED` / `CANCELLED` |
| --- | --- | --- |
| `product`, `sku`, `category`, `state` | yes | yes |
| `counted_qty`, `cause_code`, `note` | yes | yes |
| `expected_qty`, `difference_qty`, `unit_cost` | **omitted from the payload** | yes |

An `OPEN` payload carries coverage counts (`lines`, `counted`, `not_counted`) and no aggregate that could be inverted into the ledger figure. `preview` is the only endpoint that returns expected quantities before posting, and it is manager/admin-only.

## 3. Services

| Function | Invariants |
| --- | --- |
| `start(actor, scope, default_cause, note)` | manager/admin; one `OPEN` row (409 `open_adjustment_exists` naming it); `ALL` seeds every active stocked product, `CATEGORY` one category, `NONE` nothing; lines start `NOT COUNTED`; one transaction |
| `count(actor, adjustment_id, product_id, counted_qty, cause, note)` | `OPEN` only (409); `counted_qty >= 0`, 3dp; upserts the product's line; **expected captured on the first count and kept on re-save**; `cause` defaults to the document's |
| `reset(actor, line_id)` | `OPEN` only; clears counted/expected/difference/cost ⇒ `NOT COUNTED`; the explicit way to re-measure |
| `cancel(actor, adjustment_id, reason)` | manager/admin; `OPEN` → `CANCELLED`; lines kept read-only; final |
| `preview(actor, adjustment_id)` | manager/admin; reads current on-hand; returns per line expected, counted, difference, unit-cost prefill, value, and every blocker the post would hit; writes nothing |
| `post(actor, adjustment_id, idempotency_key)` | manager/admin; §4; `Idempotency-Key` scope `inventory.adjustment` |
| `report(from, to, filters)` | `POSTED` documents only; summary by cause plus paginated lines; shop-timezone buckets |

`inventory.adjustments` imports `inventory.models` and `inventory.services` (its own app) only; it calls `core.sequences.next_number('adjustment')` and `app_settings.services.shop_tz()`.

## 4. Posting

`post()` — one transaction:

1. `SELECT … FOR UPDATE` the adjustment row; not `OPEN` → `409 not_open`; already `POSTED` with the same idempotency key → return it.
2. No `COUNTED` line → `422 nothing_counted`.
3. Validate each `COUNTED` line: cause present (`cause_required`); cause allowed for the direction (`cause_direction`); positive difference has `unit_cost` (`cost_required`); positive difference on a product with no `FifoLayer` row (`opening_stock_required`). All blockers collected before any write.
4. Per line, ordered by `product_id`, `delta = difference_qty`:
   - `delta = 0` → no movement;
   - `delta < 0` → guarded on-hand update (A3), then `consume_fifo(product, |delta|, source=('ADJUSTMENT', adjustment.id))`, which writes one movement **per layer consumed**;
   - `delta > 0` → guarded on-hand update, create one `FifoLayer` at `unit_cost`, write one movement;
   - a zero-row guarded update is a blocker: `{product, counted_qty, on_hand_qty, delta}`.
5. Any blocker → rollback, `422 adjustment_blocked` with `details.lines[]`; the sheet stays `OPEN` untouched.
6. `next_number('adjustment')` → `number`; `state = POSTED`, `posted_by`, `posted_at`; release the idempotency key.

Guarded update (A3, replaces the product-row lock ADR 0019 originally described):

```sql
UPDATE product SET on_hand_qty = on_hand_qty + :delta, version = version + 1
 WHERE id = :id AND on_hand_qty + :delta >= 0;
```

No explicit lock, so the check cannot race with a concurrent sale's `on_hand_qty` decrement and cannot deadlock against the `FifoLayer` locks `consume_fifo` takes. The `CHECK (on_hand_qty >= 0)` constraint stays as the last line of defence.

## 5. Numbering

`ADJ-` + 6-digit zero-padded integer from `core.sequences.next_number('adjustment')`, called inside the post transaction. `NumberSequence.name` gains `adjustment`. Stored as an integer; the pad widens past six digits and never wraps ([`sales.md`](sales.md) §2 is the same mechanism).

## 6. API

| Method | Path | Notes |
| --- | --- | --- |
| `POST` | `/api/adjustments` | `{scope:{kind,category_id?}, default_cause, note}`; 409 naming the open sheet |
| `GET` | `/api/adjustments` | 25/page; filters state, date range, started by, posted by |
| `GET` | `/api/adjustments/{id}` | state-shaped payload (§2) |
| `POST` | `/api/adjustments/{id}/lines` | count a product `{product_id, counted_qty, cause_code?, note?}`; upsert |
| `POST` | `/api/adjustments/{id}/lines/{line_id}/reset` | back to `NOT COUNTED` |
| `POST` | `/api/adjustments/{id}/preview` | manager/admin; differences, costs, totals, blockers |
| `POST` | `/api/adjustments/{id}/post` | manager/admin; `Idempotency-Key`; 422 with `details.lines[]` |
| `POST` | `/api/adjustments/{id}/cancel` | manager/admin; `{reason?}` |
| `GET` | `/api/adjustments/report` | `from`, `to`, `cause`, `product`, `direction`; summary + 25/page lines |
| `GET` | `/api/products?search=` | existing inventory list; the sheet's product picker |

Errors use the README envelope; codes are stable snake_case: `open_adjustment_exists`, `not_open`, `nothing_counted`, `cause_required`, `cause_direction`, `cost_required`, `opening_stock_required`, `adjustment_blocked`.

## 7. Permissions

| Capability | Cashier | Manager | Admin | Enforcement |
| --- | --- | --- | --- | --- |
| Start, cancel, post, preview | No | Yes | Yes | `require_role` in the service, not only the view |
| Count, reset a line, read the open sheet | Yes | Yes | Yes | service check on state, not role |
| Read posted documents and the report | Yes | Yes | Yes | role-agnostic read |

## 8. Frontend

- `/inventory/adjustments` — list with the open sheet pinned and **Resume**; **Start count** for manager/admin.
- Start dialog: scope, default cause, note. 409 surfaces as a message naming the open sheet.
- `/inventory/adjustments/:id` — the sheet or the document, same route. `OPEN`: blind table (product, quantity, cause, note) with a search-or-add field, `Enter` saving the row, no expected figure anywhere. `POSTED`: detail opening on differences, filters for not counted and all.
- Post flow: confirm panel from `preview`, then `post`; a 422 renders blockers against their rows and leaves the sheet open.
- `/inventory/adjustments/report` — summary strip (lost, found, net, per cause) above the filtered line list, default range the current month.
- Reuses the Inventory shell and MUI theme; no new navigation item ([`../base.md`](../base.md) Navigation).

## 9. Tests

| Invariant | Test |
| --- | --- |
| Start scope | `ALL` seeds one line per active stocked product; `CATEGORY` only that category; non-stock and archived excluded |
| One open sheet | a second start is 409 naming the open sheet; two concurrent starts, one wins |
| Authority | cashier start/cancel/post/preview each 403 server-side; count and reset allowed |
| Open sheet is inert | on-hand, FIFO valuation, low stock and the dashboard are unchanged after counting |
| Blind payload | `GET` on an `OPEN` sheet has no `expected_qty`, `difference_qty` or `unit_cost`, for every role |
| Expected snapshot | counting at 10:00 then editing at 14:00 keeps the 10:00 `expected_qty`; `reset` clears it and the next count captures a new one |
| Measured difference | counted 9 against 12, three sales in between, post ⇒ on-hand 6; the three sale movements are untouched |
| Refusal | counted 2 against 12 with eight sold ⇒ 422 listing the line, sheet still `OPEN`, no movement, no number consumed |
| Cost | prefill equals the newest layer's cost; the stored cost is the one typed; a gain with no `unit_cost` cannot post |
| Opening-stock boundary | a gain on a product with no layers ⇒ 422 `opening_stock_required` naming Opening Stock |
| Cause | missing cause blocks; `BROKEN` on a gain blocks; the sheet default is inherited and overridable |
| Posted document | every sheet line appears, `NOT COUNTED` included; zero-difference and not-counted lines add no movement |
| Movement shape | a loss spanning two layers writes two movements, both `source_type = ADJUSTMENT` with the document's id |
| Immutability | edit, delete or re-post a `POSTED` document through API and admin all fail |
| Numbering | first post `ADJ-000001`; a cancelled sheet leaves no gap; concurrent posts get distinct numbers |
| Cancel | manager-only, keeps lines, final, excluded from the report |
| Report | summary by cause equals the sum of its lines; a 23:40 local post lands in that local day |
| Idempotency | replaying the post returns the same document and writes no second movement |
| Concurrency | a sale and a post on the same product serialise on `on_hand_qty`; neither can leave it negative |
| Coupling | `import inventory.adjustments` imports no other app's models; the report aggregates only `POSTED` rows |

## 10. Decisions where the PRD is silent

| # | Decision | Why |
| --- | --- | --- |
| A1 | One line per product, `UNIQUE (adjustment, product)`, re-count updates it | two lines for one product would double-post one measurement |
| A2 | `expected_qty` is written on the first count and kept on re-save; `reset` is the only way to re-measure | refreshing it on every save silently re-absorbs later sales into the difference (ADR 0018) |
| A3 | Posting applies each delta through a **guarded conditional UPDATE**, not a product row lock | MySQL-legal, race-safe against a concurrent sale, and it cannot deadlock with FIFO's layer locks — the lock-order claim in ADR 0019 was wrong and is corrected here |
| A4 | Movements are **per layer**, as the ledger already does for sales | one movement per line would break the layer↔movement link the ledger relies on |
| A5 | The "one open sheet" rule uses a generated column with a unique index | MySQL has no partial unique index; the close spec's `RUNNING` rule needs the same treatment |
| A6 | A post needs at least one `COUNTED` line; an all-zero count may post | "we counted and nothing differed" is a valid record; posting an untouched sheet is not |
| A7 | Sheets are seeded at start rather than built by search | coverage (what was skipped) is only knowable from a seeded sheet |
| A8 | `preview` is a separate manager-only endpoint | blinding is enforced by omission in the sheet payload, not by a client-side flag |
| A9 | Line-level attribution is `touched_by`/`touched_at`, and post/cancel are on the header | inventory has no audit table in the doc set; this spec does not invent one (open gap, §11) |
| A10 | The report reads `POSTED` documents only and buckets in the shop timezone | an open sheet is not a fact; a UTC bucket files a 23:40 post under tomorrow |

## 11. Known gaps outside this spec

- `spec/inventory.md` lists no audit table for the app, while `README.md` §7 requires one per app and its own test table asserts product-master edits are audited. Unresolved in the doc set; this feature records attribution on its own rows and depends on none of it.
- `spec/sales-manager.md` is marked `Drafted` on the owner's instruction; nobody has read it end to end against its PRD, so it is the one spec whose status is a label rather than a review.
