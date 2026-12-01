# Requirements Summary — Decouple Catalog Definition from Stock Receiving & FIFO Inventory (T15)

**Decision (one line).** A product record defines the catalog item only;
supplier, unit cost and batch identity are captured on each receipt, and stock
issues consume those batches oldest-first so COGS follows the batches actually
sold.

**Task:** t_9d3703af (T15). Implemented across the receiving, catalog-form and
FIFO change set: `wt/t_7abd58be @ 0069886`, `wt/t_247208b2 @ d4b0887`,
`wt/t_3d95a74c @ 101f811`; combined at `wt/t_2906b00f @ c47a8c6`. Integration
into `integration/pos-v1` is tracked by the parent task. This summary describes
the implemented behavior at those tips, not a proposal.

**Audience.** Store managers recording deliveries, and developers maintaining
the product, inventory or sales APIs. Reader-facing procedures live in
[Receiving stock and FIFO inventory valuation](inventory-receiving-fifo.md);
the margin formula lives in
[Pricing settings and derived retail price](pricing-settings.md).

**Grades.** `[sourced]` = read from the implementation at the branch tips above;
`[tested]` = asserted by a test in that change set; `[superseded]` = an earlier
requirement that no longer holds. Requirement statements are prescriptive even
when the grade is sourced.

---

## 1. Product catalog definition

**R1.1 — Catalog-only form.** **New product** and **Edit product** expose only
Name, Category, Markup margin (%), Min stock, Pack mapping (manager/admin),
Active and Non-stock. SKU remains generated/read-only. `[sourced]`
(`frontend/src/ProductPage.tsx`)

**R1.2 — Removed from the form.** Supplier, Cost, Retail price, the Suggested
price helper, and Initial stock are removed from both product forms. No
create-time `POST /receive/` is issued, so creating a product creates no
inventory. `[sourced]` (`ProductPage.tsx`, `frontend/tests/unit/productCatalogForm.test.tsx`)

**R1.3 — Read-only derived values.** `ProductSerializer` exposes `cost` and
`price` as read-only: they are returned for existing records but neither
required nor accepted on create/update. `Product.supplier` is dropped; the
supplier fact lives on `Receipt`. `markup_margin` stays writable and changing it
re-derives `price` from the stored cost. `[sourced]` (`backend/products/views.py`,
`backend/products/migrations/0008_catalog_receiving_decouple.py`)

**R1.4 — Superseded suggested-price requirement.** The T10 helper on the
product form, and its live cost binding, no longer exist there; the Receive
dialog now has a read-only suggested-price helper while the retail price itself
is typed or, when blank, derived at receive time.
`[superseded]` by
[Requirements Summary — Suggested Price UI Display (T10)](requirements-summary-suggested-price-ui-display.md).

## 2. Receiving stock

**R2.1 — One transaction per receipt.** `POST /api/products/{id}/receive/`
writes a `Receipt`, its `ReceiptLine`, a `receive` `StockMovement` (which raises
on-hand through `F()`) and one `CostLayer` lot atomically, under a product row
lock. It then sets `Product.cost` to the received unit cost and sets
`Product.price` to a typed price when the receipt carries one, otherwise derives
it from the unit cost and margin. `[sourced]` (`products/views.py:receive`)

**R2.2 — Captured fields.** Supplier (required PK), unit cost (required,
non-negative, 2dp), quantity (1..1,000,000), received date (defaults to now),
reference / document no., optional lot number, note, and an optional `price`
(nullable, 0..9,999,999,999.99, 2dp) saved on `ReceiptLine.retail_price`.
`source_reference` is kept as a legacy alias for `reference`. Non-stock products
are rejected with 400. `[sourced]` (`ReceiveSerializer`, `ReceiptLine`)

**R2.3 — Receiving UI.** The **Receive stock** dialog on the Inventory screen
collects all of R2.2, including a blank-by-default **retail price** input and a
read-only suggested-price helper; the supplier list is loaded from
`/api/suppliers/`. The Receive button is manager/admin-only in the UI. `[sourced]`
(`frontend/src/InventoryPage.tsx`)

**R2.4 — Lot identity.** Each receipt line is one lot. Its identity is the
recorded lot number, otherwise `L<receipt line id>`; a legacy layer with no
receipt line uses `C<layer id>`. `[sourced]`
(`ReceiptLine.lot_identity`, `ProductViewSet.lots`)

**R2.5 — Price derivation.** With no typed price on the receipt,
`price = unit_cost / (1 - markup_margin / 100)`, rounded half-up to cents, with
zero markup when the margin is outside `0 <= m < 100` (including the saved
100%). A typed price is saved verbatim instead, including `0` and values below
cost. A receipt at `0.00` with a blank price derives `0.00`; a product never
received stays `0.00`. `[sourced]`/`[tested]`
(`backend/products/pricing.py`, `backend/products/tests.py`, pricing guide
examples)

## 3. FIFO consumption

**R3.1 — Order.** Lots are consumed by `(received_at, id)` ascending: oldest
received first, ties broken by lot id. The order is explicit in the allocation
query, not only in model meta. `[sourced]`/`[tested]` (`inventory/fifo.py`)

**R3.2 — Split issues.** An issue drains each lot up to its `remaining` and
moves to the next, so one sale can span several lots. A lot is never overdrawn:
the allocation uses a conditional `remaining >= take` update and a database
CHECK as the final guard. `[sourced]`/`[tested]` (`apply_fifo`,
`CostLayer` constraints)

**R3.3 — Valuation.** The issue is booked at the weighted cost of its lots:
`sum(take × unit_cost) / quantity`, rounded half-up to cents. That value is
written to `SaleLine.unit_cost` and the `StockMovement.cost` of the sale row.
`[sourced]`/`[tested]` (`sales/services.py:complete_sale_stock`)

**R3.4 — Lineage.** Each take writes a `CostConsumption(layer, quantity,
unit_cost, sale_line?, movement?)` row, so a COGS figure can be traced to the
batches that funded it. The sale line and movement links are nullable for
non-sale issues; the layer is protected. `[sourced]` (`inventory.0010`)

**R3.5 — Oversell guard.** The existing on-hand check remains the authority. A
sale larger than on-hand is rejected and no movement or lot is touched; a
concurrent-lot race raises a retryable error instead of silently spending
stock. `[tested]` (`test_fifo_consumption.py`)

**R3.6 — Legacy stock.** Units without lot coverage are valued at the sale
line's cost snapshot, else `Product.cost`, rather than blocking the issue. No
`CostConsumption` row is written for uncovered units and no historical COGS is
restated. Non-stock products skip FIFO entirely. `[sourced]`/`[tested]`
(`inventory/fifo.py:plan_from_layers`)

## 4. Other stock movements and COGS

**R4.1 — Downward adjustments.** Damage write-offs and negative count
corrections consume FIFO and book the weighted cost. `[sourced]`/`[tested]`
(`inventory/views.py:_apply_adjustment`)

**R4.2 — Upward adjustments and restocks.** Positive count corrections open a
new lot at `Product.cost`; refund and void restocks open a new lot dated now at
the reversed sale line's cost. Stock is never pushed back into older lots.
`[sourced]`/`[tested]` (`inventory/fifo.py:add_lot`, `sales/services.py:_restock`)

**R4.3 — Repack.** Repack out consumes the source's FIFO lots; repack in opens a
target lot valued at consumed value ÷ target quantity (rounded to cents). Both
movements carry the weighted costs. `[sourced]`/`[tested]`
(`inventory/services.py:_write_rows`)

**R4.4 — Superseded repack requirement.** The earlier rule that repack must not
create or consume cost layers, and must snapshot `Product.cost` on both
movements, is superseded by R4.3.
`[superseded]` by
[Requirements Summary — Inventory repack](requirements-summary-inventory-repack.md).

**R4.5 — Reporting.** COGS in `sales/summary.py` reads `SaleLine.unit_cost`, so
Z-reports and dashboards use the FIFO-weighted snapshot without a summary
rewrite. On-hand valuation by lots is `sum(remaining × unit_cost)`.
`[sourced]`/`[tested]` (`inventory/fifo.py:inventory_value`)

## 5. API and migrations

**R5.1 — Lots endpoint.** `GET /api/products/{id}/lots/` is read-only and
returns lots in FIFO order, including the additive `remaining_value` per lot.
`[sourced]`/`[tested]` (`products/views.py:lots`)

**R5.2 — Migrations.** `products.0008` removes `Product.supplier`.
`inventory.0009` adds lot fields and constraints and backfills
`remaining = quantity` with a best-effort receipt-line link. `inventory.0010`
adds the `CostConsumption` ledger with no backfill. Existing sale-line cost
snapshots are not changed. `[sourced]` (migration files)

**R5.3 — Upgrade behaviour.** FIFO is go-forward only. Historical layers may
show more `remaining` than current on-hand because the backfill assumed layers
were intact; this is not reconciled by the migration. `[sourced]`
(`inventory.0009`, `test_fifo_consumption.py`)

---

## 6. Acceptance evidence

- Backend full suite on the FIFO branch: **925 tests OK (2 skipped)**; the
  dedicated FIFO suite has **27 tests** covering ordering, splits, rounding,
  fallback, lot constraints, sales, adjustments, repack, refunds and the lots
  endpoint. `python manage.py makemigrations --check` reported no changes and
  `django check` was clean. Those full-suite and check runs were recorded by the
  implementation task and were not repeated here.
- The documentation task independently re-ran the 27-test FIFO suite against an
  isolated copy of the merged union branch (`wt/t_2906b00f`): **27/27 passed**.
  It also exercised the guide's receive and lots examples through the API in a
  fresh test database (HTTP 201, 201, 200) and matched the returned fields,
  derived price (`10.59`) and UTC datetimes to the documented output.
- Catalog-form change set: backend **887 tests OK**, frontend **291 unit tests**,
  `tsc -b` clean, product Playwright spec **9/9**.
- Receiving change set: frontend build clean, **282** unit tests, product and
  inventory Playwright specs **14/14**.
- Worked receive/sale/valuation example in the
  [reader guide](inventory-receiving-fifo.md) uses the values asserted by
  `backend/tests/test_fifo_consumption.py` (4 @ 5.00, 6 @ 9.00, sell 5 →
  5.80 weighted cost, 45.00 remaining value).

## 7. Out of scope

- Weighted-average or LIFO costing, multiple locations, fractional quantities,
  and per-branch costing.
- Restating COGS for sales completed before FIFO; editing or deleting
  `CostConsumption` rows.
- Entering supplier or cost on the product form, or starting stock without a
  receipt.
- Service/non-stock product pricing: a product with no receiving transaction
  keeps a `0.00` price until a product decision defines another source.
