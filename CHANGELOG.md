# Changelog

Changes are listed under `Unreleased` until a release is cut.

## Unreleased

### Added

- **Price a non-stock product from the catalog.** A non-stock product can now
  carry an optional **Unit Cost** and an explicit **Selling Price**
  (`POST`/`PATCH /api/products/`). Both were read-only while receiving derived
  them; a non-stock product has no receiving flow, so the catalog is now the
  pricing surface for those products only. `Product.cost` is nullable
  (migration `products.0009_non_stock_unit_cost`): blank/`null` means "no cost
  recorded" and stays distinct from an explicit `0.00`. A blank selling price
  is stored as `0.00` (a free item); negative, over-precise, non-numeric and
  oversized amounts are rejected with a field-level 400. Stock products are
  unchanged — their cost and price remain derived by receiving, a catalog
  payload that submits them is still ignored, and `markup_margin` no longer
  re-derives a non-stock product's explicit price. Sale lines already snapshot
  both values, so a non-stock sale records `unit_cost` / `unit_price` for COGS
  and gross-profit reporting without any new sale-line column.

- **Remove a recorded payment before checkout.** Every row under *Recorded
  payments* in the cart now carries an `×` control, available to cashier,
  manager and admin. Removing a row calls
  `DELETE /api/sales/<id>/payments/<payment_id>/`, which neutralises the
  payment (`voided`, never deleted, so the audit trail survives) and returns
  the refreshed sale; the cart immediately recalculates the recorded total, the
  remaining balance and the change due, and a completed sale refuses the
  removal (400) because finalized sales are immutable. An invoice payment's
  receivable is reversed through the ledger, and the reversal is refused (400)
  when it would drive the customer's balance negative. Removed tenders no longer
  count toward completion coverage, the shift cash figure, payment-method
  summaries or the receipt, and every live cash tender's stored change due is
  re-derived from the live tenders when a payment is recorded or removed, so
  neither the receipt nor the cart can print a stale change after a removal. A
  retried tender whose row was removed records a fresh payment instead of
  replaying the voided row; a split tender retried under a key whose component
  set was partially removed is refused (409) with a request for a new
  idempotency key, because replaying the surviving components would report a
  tender the sale can never complete against.
- **Removing a payment records who removed it.** `Payment` gains a nullable
  `voided_by` audit ForeignKey (migration `sales.0016_payment_voided_by`),
  written by `void_payment` from the authenticated user — defaulting to the
  sale's cashier for service/shell callers — in the same atomic update as
  `voided`/`voided_at`. The sales API now returns `voided_by` and
  `voided_by_username`, the sales-manager Payments drawer shows
  `Removed by @<user> · <when>`, and the Django admin lists the operator.
  Payments voided before the column shipped keep `NULL`; receipts and cash-up
  still exclude removed tenders entirely, so no operator is printed there.
- **Child unit cost and selling price on repack.** A repack now values and
  prices the units it produces. `POST /api/inventory/repack/` accepts two
  optional per-unit amounts — `child_unit_cost` and `child_selling_price` — and
  derives them when omitted: the cost is the consumed FIFO value divided by the
  produced quantity (two decimals, half-up), and the price is that cost marked
  up by the **target product's own** margin (`cost / (1 - margin/100)`) rounded
  **up** to the next nickel (`0.05`). A supplied cost replaces the derived cost
  (and the price follows it unless a price is also supplied); a supplied price
  is stored verbatim, so it need not be a nickel multiple. The effective values
  are persisted on the new target `CostLayer` (`unit_cost`, and a new nullable
  `retail_price`), booked on the `repack_in` movement's `cost`, and mirrored
  onto `Product.cost`/`Product.price`, so selling a repacked unit no longer
  defaults to a zero price. Negative, non-numeric, overflowing, or
  more-than-two-decimal amounts return a field-level 400 and write nothing.
  Create responses and repack history echo the effective
  `child_unit_cost`/`child_selling_price`. Applying the update adds migration
  `inventory.0012`. See [the feature guide](docs/inventory-repack.md).
- **FIFO inventory consumption and valuation.** Sells, damages, negative count
  corrections and repacks now consume the oldest remaining receiving lot first
  (ordered by received date, then lot id), splitting an issue across lots when
  needed. The FIFO-weighted unit cost is snapshotted on the sale line, so COGS
  and profit follow the actual batches sold, and the stock movement records the
  same cost. Each lot's contribution is persisted as a `CostConsumption` row
  (layer, quantity, unit cost, sale line, movement) for audit. A partial lot
  consumption leaves the remainder intact, no lot can go negative, and a sale
  larger than on-hand is still rejected before any lot is touched. Positive
  count adjustments, repack outputs and refund/void restocks open a new lot at
  the appropriate cost instead of reordering history; legacy stock with no lot
  coverage is valued at its cost snapshot rather than blocking the issue. The
  lots endpoint also reports each lot's `remaining_value`. Applying the update
  adds migration `inventory.0010`. See
  [the receiving/FIFO design](docs/designs/catalog-receiving-fifo-design.md).
- **Decoupled stock receiving.** Stock is now received as a transaction
  separate from the product catalog: each receipt records the **supplier**,
  **unit cost**, **quantity**, **received date**, **reference/document
  number**, and an optional **lot/batch number**, and creates one receiving lot
  (a `CostLayer` linked to its `ReceiptLine`) while increasing on-hand. The
  catalog no longer stores supplier, cost, or price: `Product.supplier` is
  removed, `cost`/`price` are read-only derived values, and the product form
  no longer asks for them. The **Receive stock** dialog collects the full
  receipt, and `GET /api/products/{id}/lots/` lists a product's lots in FIFO
  order with remaining quantities. Applying the update adds migrations
  `products.0008` and `inventory.0009` (the latter backfills every existing
  cost layer to `remaining = quantity` and links it to its receipt line where
  unambiguous). See [the pricing guide](docs/pricing-settings.md).
- **Inline supplier creation and derived-price control on receiving.** The
  **Receive stock** dialog has a **+ New** button that opens a create-only
  **New supplier** modal (name required, trimmed and case-insensitively
  unique). The new supplier is added to the dropdown and auto-selected without
  losing the receipt form; a failed supplier list load shows **Try again** and
  blocks receiving until it succeeds. The dialog also shows **Retail price
  (derived)** as a read-only USD preview: the receipt stores the price derived
  from the received unit cost and the product's margin, ignores any submitted
  price, and returns the persisted `cost`/`price`/`markup_margin` in its 201
  response. Applying the update adds migration `suppliers.0002`. See
  [the guide](docs/receive-supplier-and-price.md).
- **Default target margin.** Managers and admins can set a store-wide
  **Default target margin (%)** in the new **Pricing** tab of Settings; fresh
  installs start at 15 and valid values are 0–100 with up to 2 decimal places.
  The product form pre-fills **Markup margin (%)** from it. The retail price is
  derived at receive time from the received unit cost and that margin
  (`unit_cost / (1 - margin / 100)`, a gross margin on the selling price, not a
  markup on cost), rounded to cents; a margin of 100 or more falls back to no
  markup. Applying the update adds migration `business.0004`. See
  [the guide](docs/pricing-settings.md).
- **Inventory repack.** Cashiers, managers, and admins can convert stock
  between a pack product and its unit product from the **Inventory** screen —
  split packs into units or merge whole units back into packs. Each conversion
  records one immutable repack and a balanced pair of stock-ledger movements
  atomically, so on-hand stays reconciled. A manager or admin first configures
  the pack mapping on the pack product; there is no feature flag or paid tier.
  Applying the update adds migrations `products.0007` and `inventory.0008`.
  See [the feature guide](docs/inventory-repack.md) and
  [the store-staff runbook](docs/runbooks/inventory-repack-runbook.md).
- **Global On Account Limit default.** Managers and admins can set a store-wide
  **On Account Limit** in the new **Customers** tab of Settings. A fresh
  install starts at 0 (no credit allowed); valid values are 0–9,999,999,999.99
  with up to 2 decimal places, and an invalid value is rejected before it is
  sent. The saved amount is the default that pre-fills the customer's limit
  field on the **New Customer** form (labelled **Credit limit** in this
  release) and can be overridden for each customer; it never changes the limit
  of an existing customer. If the form cannot read the default it starts from
  0 with an inline hint and still saves. The value is read and saved through
  `GET/PATCH /api/settings/customers/` and stored as the `AppSetting`
  `default_on_account_limit` (falling back to 0 when unset). Applying the
  update adds migration `business.0005`. See
  [the guide](docs/customer-settings.md).
- **Remove a recorded payment before completing a sale.** Each row under
  **Recorded payments** in the cart panel has a **×** button. Cashiers, managers,
  and admins can use it to drop a wrongly recorded payment while the sale is
  still open; the other rows stay in place and the remaining balance and change
  are recalculated immediately. The control is not available after **Complete
  sale**, and removal never leaves a negative balance or invalid total, so a
  wrong payment no longer forces a void and a full re-ring. See
  [the store-staff runbook](docs/runbooks/remove-recorded-payment-runbook.md).

### Changed

- **Completing a sale with no live payments after a removal now needs an
  explicit confirmation.** If every recorded tender on an open sale was removed,
  `POST /api/sales/<id>/complete/` refuses (400) instead of silently recording
  the full total as one cash payment that was never collected. Retender in the
  cart (Complete stays disabled while the positive balance is uncovered), or
  pass `confirm_zero_tender=true` to accept the back-compatible cash tender
  deliberately. Sales that never had a recorded tender keep the previous
  automatic-cash completion.
- **The product form asks for catalog facts only.** **Supplier**, **Cost**,
  **Retail price**, the **Suggested price** hint, and **Initial stock** are
  gone from **New product** / **Edit product**. Supplier and unit cost are
  entered when stock is received; the retail price is derived from them and the
  product's margin, so the catalog can no longer drift from what was actually
  bought. The **Markup margin (%)** field still starts at the store-wide default
  from **Settings → Pricing**; a margin typed before the setting loads is kept,
  and the edit form keeps the product's saved margin. See
  [the guide](docs/pricing-settings.md).
- **The sales screen is a compact, single-screen checkout.** On a two-column
  layout (desktop, laptop, tablet in landscape) the Product Lookup panel is
  capped to the Cart panel's height, both lists scroll internally, and the page
  itself no longer scrolls at any window height, including short laptop
  viewports. When partial payments grow the payment section, **Complete sale**
  stays pinned to the bottom of the Cart panel's visible box instead of
  scrolling out of reach, and keyboard focus is never hidden underneath that
  bar — a focused control scrolls fully into view above it. On narrow screens
  the panels stack and the product list scrolls inside a capped area. Search,
  cart editing, and payment behaviour are unchanged.
- **Register sessions are manual-close only, with multi-day carryover.** No
  automatic or scheduled close runs at day-end, midnight, or on a timer, and
  there is no feature flag to enable one. A shift opened before midnight stays
  open across days until a cashier, manager, or admin with access to the
  register closes it from the **Close** screen. While it is open, the same shift
  stays the register's active session on later days: next-day sales link to it,
  `current/` returns it with `carriedOver: true` (so no start-shift modal
  appears), and `POST /api/sessions/` returns `409` until it is reconciled. The
  business day is fixed when the session opens. See
  [the lifecycle guide](docs/register-session-lifecycle.md),
  [the API reference](docs/api/sessions-api.md), and
  [the runbook](docs/runbooks/session-lifecycle-runbook.md).
- **Pack mapping is optional when you add a product.** The **New product** form
  saves a standard product with both pack-mapping fields left blank; you only
  set a unit product and units per pack for a pack SKU you intend to repack. A
  pack can be created before its unit product exists and mapped later. See
  [the feature guide](docs/inventory-repack.md).
- **Invoicing a registered customer no longer needs manager approval.** A
  cashier, manager, or admin can invoice a customer already in the customer
  list directly from the sales screen; the manager username/password prompt was
  removed from the invoice tender. Walk-in customers still cannot be invoiced
  (HTTP 400), and users without an invoicing role are rejected (HTTP 403). The
  customer's credit limit is still enforced; exceeding it requires an admin
  account exception. See
  [the admin reference](docs/cashier-invoice-permission.md) and
  [the store-staff runbook](docs/runbooks/cashier-invoice-runbook.md).

### Added

- `Payment.policy_authorized` records whether an invoice was admitted by role
  policy rather than by explicit manager approval, so the two cases can be
  told apart in the sale/payment audit trail.
- An invoice amount is capped at the sale's outstanding balance, and a sale's
  customer is frozen once a non-voided payment exists.
