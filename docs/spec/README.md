# Implementation Specs — Conventions

Cross-cutting decisions every spec in this directory inherits. A spec that contradicts this file is wrong; this file that contradicts a PRD is wrong.

## 1. Repository layout

```
manage.py                      Django entry point (uv-run)
src/eixnpos/                   project package: settings/, urls.py, asgi.py, wsgi.py
src/eixnpos/apps/users/        one Django app per feature (base.md architecture rule)
src/eixnpos/apps/app_settings/
src/eixnpos/apps/inventory/
src/eixnpos/apps/suppliers/
src/eixnpos/apps/customers/
src/eixnpos/apps/sales/
src/eixnpos/apps/close/
src/eixnpos/apps/dashboard/    no models; aggregates only
src/eixnpos/core/              shared kernel: money, sequences, events, audit base, auth helper
web/                           React 19 + MUI 9 SPA (Vite), built into static/ at image build
docs/                          PRDs, ADRs, specs, runbooks (ops/), glossary
```

Rules that follow from `base.md`: an app never imports another app's **models**; it calls that app's `services` module or reads a DTO. Cross-app foreign keys are allowed (a reference is data, not behaviour). One app owns each table.

**State-scoped uniqueness is never a partial index** — MySQL has none. One active owner, one open adjustment, one `RUNNING` backup and one PIN per active account are each a generated column carrying a value only in the guarded state, with a unique index over it; MySQL allows repeated NULLs, so the excluded rows do not collide.

## 2. Apps own these tables

| App | Tables |
| --- | --- |
| users | `User`, `UserAuditEntry` |
| app_settings | `StoreSettings`, `TaxCategory`, `TaxRate`, `ShortcutBinding`, `AppSettingsAuditEntry` |
| inventory | `Product`, `Category`, `FifoLayer`, `StockMovement`, `ReceivingRecord`, `ReceivingLine`, `RepackMapping`, `OwnerContribution`, `SettlementApplication`, `StockAdjustment`, `StockAdjustmentLine`, `InventoryAuditEntry` |
| suppliers | `Supplier` |
| customers | `Customer`, `CustomerPayment`, `CustomerAccountActivity`, `CustomerAuditEntry` |
| sales | `TradingSession`, `Sale`, `SaleLine`, `TenderLine`, `Reversal`, `ReversalLine`, `RefundLine`, `Approval`, `SaleAuditEntry`, `TradingSessionAuditEntry` |
| close | `Denomination`, `CloseAttempt`, `CloseRecord`, `CloseRecordLine`, `BackupRun`, `CloseAuditEntry` |
| dashboard | — |
| core (shared kernel) | `NumberSequence`, audit base (abstract), event signals — not a feature app |

`Product.supplier` is an inventory FK pointing at `suppliers`; everything beyond the id comes through `suppliers.services`.

## 2.1 Coupling budget

The app is a **modular monolith with declared edges**, not a set of independent services. This table is the whole of the coupling; an edge that is not here is a bug, and a review that adds one updates this table in the same change.

| From → To | Allowed for | Kind |
| --- | --- | --- |
| sales → inventory | `consume_fifo`, `restore_stock`, `assert_stockable` | service call, inside the sale transaction |
| sales → inventory | `search_products` | read (the till's capped product search, sales.md §6) |
| sales → inventory | `category_names` — the product category labels the close record's category totals snapshot | read (ADR 0037) |
| sales → customers | `charge_account`, `release_credit` | service call, inside the sale transaction |
| sales → customers | `get` | read (the ledger's customer existence check and purchase history) |
| sales → app_settings | `tax_rate_for`, `shop_tz` | read |
| sales → users | `verify_approver` | service call, inside the sale transaction |
| close → sales | session read (`current_session`, `session_dto`), session lock and post, `session_totals`, `cash_flow_in_session`, `ledger_figures` — the two figures a restore verifies (ADR 0033 §6), `session_cogs` — the cost of goods sold the record freezes (ADR 0035), `session_breakdown` — the counts, sales tax, discounts and category totals the record freezes (ADR 0037) | service call + event emission |
| close → customers | `cash_payments_in_session` | read (aggregate function) |
| close → app_settings | business name, logo, currency, shop timezone — the report header | read |
| close → users | `verify_approver` — the backup download's approval | service call |
| close → core | next sequence, emit `session_posted` | call |
| inventory → app_settings | tax categories, default margin, shop timezone | read |
| dashboard → sales, inventory, close, app_settings | reporting aggregates, low-stock count, backup state | read only |
| app_settings → sales | receives `session_posted` (freeze) | event listener |
| app_settings → close | denomination set read, create and retire — the editor relays `close.services` | service call, late import |
| suppliers → inventory | product count and list, receiving history | read, late import |
| inventory → suppliers | `assert_active`, `display_names` | read |
| inventory ↔ customers | contributions ⇄ settlement credit | **two-way, lock order inventory → customers** |
| every app → core | money rounding, number sequences, events, audit base, `require_role` | shared kernel |

Rules, in order of how often they are broken:

1. **No cross-app model imports.** `import sales.services` must not import `inventory.models`. Enforced by one test per app (§9).
2. **No cross-app SQL.** A feature never joins another app's tables; it calls that app's service function and receives a DTO. The dashboard and the close register are the two places this keeps tempting, and both are now written against `sales.services.reporting.*` and `customers.services.*`.
3. **Aggregates are owned by the data owner.** `sales.services.reporting` returns session totals, the session breakdown and category totals, cost of goods sold, top products and a daily revenue series; if those later outgrow the ORM, SQLAlchemy Core changes *inside* that module and no caller notices (`base.md` escape hatch).
4. **Events, not calls, for after-the-fact facts.** "Session posted" is emitted by the transition and consumed by whoever cares (today: `app_settings` freezing localisation). Signals fire inside the emitting transaction, so the freeze stays atomic.
5. **Transactions may span apps; they may not span boundaries that require compensation.** A sale consuming stock and charging credit is one transaction because the alternative is a saga, and a shop's drawer cannot reconcile against eventual consistency.
6. **Two-way edges are named, not accidental.** Only `inventory ↔ customers` exists, and only because the owner's contribution and the owner's credit balance are one business fact split across two owners. Writers take the inventory row lock before the customer row; both directions are audited.

**What this does not buy.** Any of these apps could be *changed* or *tested* alone; none could be *deployed* alone without replacing its neighbours' service contracts first. That is the intended target for a single-shop till — see `base.md`'s architecture goal, which asks for change/test/replace-in-principle, not independent deployment.

## 3. Money, quantities, percentages (ADR 0013)

- Columns: `DECIMAL(12,2)` money, `DECIMAL(10,3)` quantity, `DECIMAL(5,2)` percentage.
- Serializer field `MoneyField` writes `str(quantize(0.01))`; the API never emits a float.
- Arithmetic in Python uses `Decimal`; `round_half_up()` lives in `eixnpos.core.money` and is the only rounding helper.
- SQL aggregation is allowed and preferred for totals; `SUM()` over `DECIMAL` is exact.

## 4. Time (base.md "Time conventions")

- `USE_TZ = True`; all timestamps are UTC in the database.
- `app_settings.services.shop_tz()` returns the configured `ZoneInfo`; `shop_day_bounds(date)` returns a half-open UTC range.
- Serializers emit ISO-8601 with the **shop offset** applied; the frontend never converts.
- Any bucketing (`GROUP BY day`) uses `CONVERT_TZ(col, '+00:00', :shop_offset)` or a Python-side range per bucket — never `DATE(col)` on UTC.

## 5. Auth and transport (ADR 0014)

- Session cookie + CSRF; `/api/*` is the only API prefix; unknown API paths return JSON 404.
- `eixnpos.core.auth.require_role(user, *roles)` is the single authorisation helper; views call it, serializers use it only to shape output.
- `MustChangePasswordMiddleware` redirects (HTML) or returns `403 must_change_password` (API) except for the change-password endpoint and logout.
- Session idle window comes from `StoreSettings.idle_timeout_minutes`; the absolute 12-hour cap is enforced by middleware against a session start stamp.

## 6. Errors, pagination, idempotency

```json
{"error": {"code": "insufficient_stock", "message": "OIL 5L has 2.000 left.", "fields": {"qty": "…"}}}
```

Codes are stable snake_case; `fields` is present only for validation errors. HTTP: 400 validation, 401 unauthenticated, 403 permission, 404 missing, 409 conflict (state changed underneath), 422 business rule.

Lists: `page` (1-based), `page_size` (default 25, max 100, clamped), response `{count, page, page_size, pages, totals?, results[]}`.

Every state-changing POST accepts `Idempotency-Key`. The table is `(scope, key) → (status, result_ref, created_at)`; a replay returns the stored result, a key reused with a different body returns 409. Submission scope strings are `<app>.<operation>`.

## 7. Audit

Each app has its own audit table extending `eixnpos.core.audit.AuditBase`: `actor`, `at`, `action`, `field`, `old_value`, `new_value`, `reason`, plus the subject FK. Append-only: no update or delete path exists, including the Django admin, where every audit model is registered read-only. One row per changed field.

## 8. Testing

`pytest-django` + `factory_boy`; `pytest --reuse-db` locally, `-p no:randomly` for the money and FIFO suites. Every spec lists the invariants it must prove, not just the endpoints it exposes. A spec's acceptance table maps 1:1 to PRD acceptance criteria; a criterion with no test is a missing test, not a satisfied one.

## 9. Build order

```
users → app_settings → suppliers → inventory → customers → sales → close → dashboard
```

Each app's migrations must run on an empty database before the next begins; `users` first because `AUTH_USER_MODEL` is a now-or-never decision (ADR 0001). Inventory adjustments are part of `inventory` — the same app, its own tables, no separate build step.

## 10. Specs in this directory

| Spec | Status |
| --- | --- |
| [`core.md`](core.md) | drafted — shared kernel, no PRD |
| [`frontend.md`](frontend.md) | drafted — the SPA shell, no PRD |
| [`users.md`](users.md) | drafted |
| [`app-settings.md`](app-settings.md) | drafted |
| [`suppliers.md`](suppliers.md) | drafted |
| [`inventory.md`](inventory.md) | drafted |
| [`inventory-adjustments.md`](inventory-adjustments.md) | drafted |
| [`customers.md`](customers.md) | drafted |
| [`sales.md`](sales.md) | drafted |
| [`sales-manager.md`](sales-manager.md) | drafted |
| [`close.md`](close.md) | drafted |
| [`dashboard.md`](dashboard.md) | drafted |