# Sales Manager — Implementation Spec

## Status

- **Status:** Drafted
- **Date:** 2026-12-06
- **Implements:** [`../prd/sales-manager.md`](../prd/sales-manager.md) (the shortest PRD in the set, and the first one specced)
- **Related:** [`../prd/sales.md`](../prd/sales.md), [`../prd/users.md`](../prd/users.md), [`../prd/app-settings.md`](../prd/app-settings.md), [`../adr/0005-trading-session.md`](../adr/0005-trading-session.md), [`../adr/0006-single-sales-table-no-drafts.md`](../adr/0006-single-sales-table-no-drafts.md)
- **Django app:** `sales` (read-only surface; no new models)

This spec turns the PRD into something buildable: endpoints, query semantics, indexes, payloads, components and tests. Where the PRD states behaviour, this document states mechanism. Nothing here may contradict the PRD; a contradiction is a PRD change first.

## 1. Scope

**Built here:** the read-only ledger surface — list rows (sales **and** returns), search, filters, sort, pagination, footer totals, sale detail, return detail, receipt re-display, and the two hand-off checks that decide whether Void or Return is available.

**Not built here:** void and return execution (Sale screen, `sales.md` §9–§10), close, backups, exports, analytics, printing. This surface never writes a row.

## 2. Dependencies and boundaries

| Needs | From | Access rule |
| --- | --- | --- |
| `Sale`, `SaleLine`, `TenderLine`, `Reversal`, `ReversalLine`, `RefundLine`, `TradingSession` | `sales` app | same app; queries go through `sales.services.ledger` |
| Role and approval checks | `users` | `require_role(user, ...)`; never `user.has_perm` |
| Shop timezone, currency | `app_settings` | `settings_service.get()` — server-side only, never client-supplied |
| Receipt render model | `sales` | share `ReceiptSerializer` with the Sale screen so titles cannot drift |

Money and dates cross the API as **strings**: money `"1234.50"`, timestamps ISO-8601 with offset already converted to the shop timezone.

## 3. Data model decisions

**D1 — money columns are `DECIMAL(12,2)`, not strings.**
The PRDs originally said money is "stored as a string with 2dp". That rule was about *arithmetic in the app* (a `Decimal`, never a float), and it broke the moment the footer totals had to be summed in SQL over a filtered, paginated set. Decision (now project-wide, [ADR 0013](../adr/0013-money-storage.md)): `DECIMAL(12,2)` columns, MySQL `ROUND(x,2)` (half away from zero) for anything derived, and serializers emit 2dp strings. The external contract is unchanged; the storage stops fighting the query. *If this is rejected, the footer totals must be computed in Python over an unpaginated result — which fails at 50k sales.*

**D2 — one row type, two sources, one union.**
A list row is either a sale or a return. Implemented as a `UNION ALL` over two projections in one SQL statement so `ORDER BY … LIMIT/OFFSET` applies to the merged set (pagination over a Python merge is a correctness bug waiting for page 2).

**D3 — returned state is computed, never stored** (`ADR 0006`): `RETURNED` when every sale line's remaining quantity is 0, `PARTIALLY RETURNED` when some is, `VOIDED` overrides both.

**D4 — hand-off is a validated navigation, not a write.** `POST …/handoff` returns the till URL and mode, or a 409 with the reason. It performs no state change, so it cannot be used to void anything.

## 4. Query design

### 4.1 The row projection

```sql
-- sale side
SELECT  'SALE' AS kind,
        s.id, s.sale_number AS number, s.completed_at AS occurred_at,
        s.session_id, s.customer_id, s.cashier_id,
        s.total, s.state,
        v.returned_value, v.fully_returned
FROM sale s
LEFT JOIN (SELECT sale_id, SUM(amount) returned_value,
                  /* fully returned flag per D3 */ ... FROM reversal_line GROUP BY sale_id) v
       ON v.sale_id = s.id

UNION ALL
-- return side
SELECT  'RETURN' AS kind,
        r.id, r.return_number AS number, r.posted_at AS occurred_at,
        r.session_id, r.original_sale_id AS customer_id, r.posted_by_id AS cashier_id,
        -r.refund_total AS total, 'RETURN' AS state,
        NULL, NULL
FROM reversal r
WHERE r.kind = 'RETURN'
```

`ORDER BY occurred_at DESC, kind, number DESC` with `LIMIT :page_size OFFSET :offset`.

### 4.2 Predicates (one builder, used by list **and** totals)

| Filter | SQL |
| --- | --- |
| `q` | digits extracted from the term; `sale_number = :n OR return_number = :n`; no match ⇒ empty result, never a scan |
| `session` | `session_id = :session` on both sides (returns match the session they were **posted into**) |
| `date` | `occurred_at >= :day_start_utc AND occurred_at < :day_end_utc`, boundaries computed in the shop timezone |
| `date_from` / `date_to` | inclusive local dates → half-open UTC range; mutually exclusive with `date` (setting one clears the other in the UI) |
| `payment` | `EXISTS (SELECT 1 FROM tender_line t WHERE t.sale_id = s.id AND t.method = :m)`; on returns, the same over `refund_line` |
| `state` | `COMPLETED` (no reversal, not voided), `VOIDED`, `PARTIALLY RETURNED`, `RETURNED` per D3 |
| `customer` | `customer_id = :id`; `WALK_IN` ⇒ `customer_id IS NULL` |
| `cashier` | sale: `cashier_id`; return: `posted_by_id` |
| `type` | `All` / `Sales` / `Returns` |

### 4.3 Totals

Same predicates, one aggregate query:

```sql
SELECT COUNT(*) FILTER (kind='SALE')   AS sales_count,
       SUM(total) FILTER (kind='SALE' AND state <> 'VOIDED') AS gross,
       COUNT(*)  FILTER (kind='RETURN') AS return_count,
       SUM(total) FILTER (kind='RETURN') AS return_total
```

`gross` excludes voided sales (they were reversed, not earned); `return_total` is negative by construction (D2).

### 4.4 Indexes (owner: `sales` migrations)

```
sale (completed_at DESC, id), (session_id), (state), (customer_id), (cashier_id), (sale_number UNIQUE)
tender_line (sale_id, method)
reversal (posted_at DESC), (original_sale_id), (session_id), (return_number UNIQUE)
reversal_line (sale_id), refund_line (reversal_id, method)
```

Every list query must `EXPLAIN` to index use on `completed_at`/`posted_at`; the union side without an index is where this screen gets slow first.

## 5. API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/sales-manager/rows` | list + totals |
| `GET` | `/api/sales-manager/sales/{sale_number}` | sale detail |
| `GET` | `/api/sales-manager/returns/{return_number}` | return detail |
| `GET` | `/api/sales-manager/sales/{sale_number}/receipt` | receipt render model |
| `GET` | `/api/sales-manager/sales/{sale_number}/handoff` | eligibility + target URL |

### 5.1 `GET /rows`

Query params exactly as §4.2, plus `sort` (`occurred_at|number|total|customer`, default `occurred_at`), `page` (1-based), `page_size` (default 25, max 100).

```json
{
  "count": 148,
  "page": 1, "page_size": 25, "pages": 6,
  "totals": {"sales": 142, "gross": "4310.25", "returns": 6, "return_total": "-210.00"},
  "results": [
    {"kind": "SALE", "number": "000123", "occurred_at": "2026-12-06T14:32:11+11:00",
     "session": {"ref": "S-000012", "state": "OPEN"}, "customer": null,
     "cashier": "A. JAMES", "payments": ["CASH", "ON ACCOUNT"], "total": "84.50",
     "state": "PARTIALLY RETURNED", "returned_value": "12.00"},
    {"kind": "RETURN", "number": "RET-000045", "occurred_at": "2026-12-06T15:02:00+11:00",
     "session": {"ref": "S-000012", "state": "OPEN"}, "customer": "ACME LTD",
     "cashier": "M. SMITH", "payments": ["CASH"], "total": "-12.00",
     "state": "RETURN", "original_sale": "000118"}
  ]
}
```

Notes: `count` is the filtered row count (not the page); `totals` is over the whole filtered set; `payments` is the distinct method list in tender order.

### 5.2 `GET /sales/{n}`

Header (`number`, `state`, `occurred_at`, `session`, `cashier`, `customer`), `lines[]` with `qty`, `unit_price`, `discount`, `line_total`, **`returned_qty`**, `tenders[]` with `method`, `amount`, `at`, `cashier`, `change_due`, `reversals[]` with `number`, `posted_at`, `amount`, `actor`, and, when voided, `void: {at, by, reason}`.

### 5.3 `GET /returns/{n}`

`number`, `posted_at`, `session`, `original_sale`, `lines[]` (`product`, `qty`, `unit_cost`, `restock`), `refunds[]` (`method`, `amount`), `reason`, `actor`, `approver`.

### 5.4 `GET /sales/{n}/receipt`

The same payload the Sale screen renders at completion, so `RECEIPT` / `INVOICE` titles and change-due lines cannot diverge: `{title, number, at, session_ref, cashier, customer, lines[], subtotal, tax_included, discounts, total, tenders[], change_due, voided?}`.

### 5.5 `GET /sales/{n}/handoff`

```json
{"action": "VOID", "url": "/sale?mode=void&sale=000123"}
{"action": "RETURN", "url": "/sale?mode=return&sale=000123"}
{"action": null, "reason": "This sale's session was posted — use Return instead."}
```

Return refuses when the sale's session is not `POSTED`; Void refuses when it is not `OPEN`. The Sale screen re-validates on load — the check here is a convenience, not the control.

## 6. Permissions

| Call | Cashier | Manager / Admin |
| --- | --- | --- |
| `/rows`, detail, receipt | allow | allow |
| `/handoff` → `VOID` | allow | allow |
| `/handoff` → `RETURN` | 403 | allow |

Implemented with `require_role` at the view, plus a serializer that omits the Return action for cashiers rather than rendering a disabled button. No object-level scoping: every signed-in user may read every sale (they can already see receipts at the till).

## 7. Frontend

- Route `/sales-manager`; filter state lives in the URL (`?session=&q=&date=&payment=&state=&customer=&cashier=&sort=&page=`), so a view is bookmarkable and the back button works.
- **Table** (MUI `Table` with a sticky header): columns as the PRD; state badges are text + colour; money right-aligned, tabular numerals; negative totals render with the app's negative style.
- **Filter bar** above the table with removable chips and **Clear all**; `date` and `date_from/date_to` clear each other.
- **Two tiers**: the primary row holds Search, Date, Payment, State and Type; an **Advanced** `Button` (`aria-expanded`, `aria-controls`) reveals a second region holding Session, From, To, Customer name and Cashier. The region starts open when any of those five is present in the URL, and the button carries the active count (`Advanced (2)`) so a collapsed card never hides that the list is narrowed. Collapsing clears nothing — the URL, the chips and the request stay exactly as they were.
- **Search** field debounced 250 ms, digits normalised before the request (`RET-45` → `45`).
- **Footer** under the table: `142 sales · $4,310.25 · 6 returns · −$210.00`, from `totals` — never summed client-side.
- **Pagination** 25/page with page position; any filter change resets to page 1.
- **Detail**: right-hand drawer on ≥1280 px, full page below that; receipt tab reuses the Sales receipt component in read-only mode.
- **Keyboard**: `/` focuses search, `↑/↓` move row focus, `Enter` opens detail, `Esc` closes it.
- **States**: skeleton rows while loading; "No sales yet in this session." vs "No sales match these filters."; a failed fetch keeps the last good rows and shows a retry banner (same rule as the dashboard).

## 8. Performance and caching

- Target: p95 < 300 ms for the list at 50k rows, 100k tender lines, on the shop's workstation.
- `page_size` capped at 100; a request above the cap is clamped, not rejected.
- `Cache-Control: no-store` on every endpoint — the open session changes constantly and a stale list is worse than a slow one.
- No materialised views, no denormalised counters in v1; the indexes in §4.4 are the whole optimisation budget until measurement says otherwise.

## 9. Tests

| PRD criterion | Test |
| --- | --- |
| 1 Opens populated | fixture with sales + returns ⇒ first page ordered by time desc |
| 2 Numbers matchable | `q=123` and `q=RET-45` resolve; `q=zzz` returns empty |
| 3 Returns as rows | return row present with `kind=RETURN` and `original_sale` link |
| 4 Filters | one test per filter, plus payment matching **any** tender line, plus date/range mutual exclusion |
| 5 Footer totals | totals equal an independently computed sum over the same filter, with `page=2` |
| 6 Pagination | 26 fixtures ⇒ 2 pages, page 2 has 1 row, filter change resets to 1 |
| 7 Sale detail | returned quantities and reversals present; no write endpoints called |
| 8 Return detail | refunds, restock flags, approver present |
| 9 Receipt | mixed-tender sale renders both titles; void marker on a voided sale |
| 10 Void hand-off | open-session sale → VOID URL; cashier allowed |
| 11 Return hand-off | posted sale → RETURN URL; cashier 403 |
| 12 Race | session posted between calls ⇒ 409 with the "use Return" message |
| 13 Read-only | no `POST/PATCH/DELETE` route exists on the surface |
| 14 Badges | text present on every state badge (snapshot test) |
| 15 Filter tiers | the five advanced inputs are not rendered until Advanced is pressed; pressing it shows them; collapsing keeps an applied session filter (chip, count, request) intact; a URL carrying `session=` renders expanded; the chips and **Clear all** still clear an advanced filter |

Plus: a union/pagination regression test (page 1 + page 2 have no duplicates and no gaps with ties on `occurred_at`), and a timezone test — a sale at 23:40 local must be returned by `date=<that day>` and excluded from the next day.

## 10. Decisions this spec makes (PRD silent)

| # | Decision | Why |
| --- | --- | --- |
| S1 | `DECIMAL(12,2)` storage, 2dp strings at the boundary | SQL sums for footer totals (D1) |
| S2 | `UNION ALL` rather than a database view | index hints and predicates stay visible; a view hides the plan |
| S3 | Offset pagination, not keyset | 25/page on a shop's data; keyset costs a composite cursor for no measured gain |
| S4 | Sort default `occurred_at DESC`, tie-break `kind, number DESC` | stable across pages when two rows share a timestamp |
| S5 | Hand-off validated server-side, executed in the till | one eligibility rule, two screens |
| S6 | Search normalises to digits before matching | `RET-45`, `000045` and `45` all find the same return |

## 11. Rollout

No migrations of its own beyond the indexes in §4.4 (owned by `sales`). The surface is read-only, so it can ship behind the `sales_manager` nav flag and be enabled once the list, detail and receipt smoke tests pass against real session data.
