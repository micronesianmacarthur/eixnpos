# Requirements Summary — Non-Stock Product Pricing: Optional Unit Cost & Explicit Selling Price

**Decision (one line).** A **non-stock** product (`Product.non_stock = True`) gains two **writable-through-the-catalog API** monetary fields — an **optional Unit Cost** (`Product.cost`, `null` when blank) and an **explicit Selling Price** (`Product.price`, non‑null, default `0.00`) — so it can be priced directly on the catalog record without a receiving/FIFO flow. On a stock product those same fields stay exactly as they are today: **derived from the receiving flow / markup margin and read-only through the API.** Because `SaleLine.unit_cost` already snapshots `Product.cost` and `SaleLine.unit_price` already defaults to `Product.price`, wiring non-stock pricing through the existing columns captures `unit_cost` and `selling_price` directly on the sale line for accurate COGS and gross-profit reporting with no new sale-line fields.

**Task:** t_6fac6ecc — Data model + validation for T23 `t_fd6f10cd` non-stock pricing.
**Status:** requirements/spec only; **no production code changed** by this task.
**Baseline:** `wt/t_6fac6ecc` from `integration/pos-v1` (`a3169ac`).

**Grades.** `[sourced]` = observed in the repo at the baseline; `[inferred]` = reasoned consequence of the code; `[assumed]` = a decision this spec makes for implementers. Prescriptive requirements carry no grade.

---

## 1. Grounding facts (verified against the baseline)

- **`Product.cost` and `Product.price` are currently read-only catalog columns.** `ProductSerializer` declares both `read_only=True` fields and lists them in `Meta.read_only_fields = ('supplier', 'cost', 'price')` (`backend/products/views.py:36-37,56`). They are maintained by the receive action (`receive` sets `product.cost`/`product.price` at `views.py:345-347`) and by the `update()` margin hook (`views.py:121-131`). The model docstring says they are *derived*, not catalog inputs (`models.py:23-28`). `[sourced]`
- **A non-stock product cannot be priced anywhere today.** The receive action rejects non-stock products (`views.py:267-271` → 400 "Non-stock products cannot receive stock."); the stock-adjust action rejects them too (`backend/inventory/views.py:145-148`). Because cost/price are read-only through the product API and non-stock gets no receive, every non-stock product is permanently stuck at `cost=0.00, price=0.00`. **This is the T23 gap.** `[sourced]`
- **Contract tests pin the stock behavior.** `backend/tests/test_product_catalog_contract.py` asserts that submitting `cost`/`price` on a **stock** create is ignored (`test_create_ignores_submitted_supplier_cost_and_price`), that a PATCH to a **stock** product does not change cost/price (`test_patch_does_not_change_cost_or_price`), and that catalog records still expose cost/price readably. **These must keep passing** — the change must not relax the stock-product read-only contract. `[sourced]`
- **`SaleLine` already captures both values from the product at line creation.** `CartService.add_item` defaults `unit_price` to `product.price` (`backend/sales/services.py:148`); `SaleLine.save()` snapshots `unit_cost = self.product.cost` on first insert (`models.py:600-601`). Non-stock lines are **skipped** in FIFO consumption (`services.py:345-346` and `:400-401`), so the creation snapshot is *never* overwritten for non-stock. Therefore setting `Product.cost`/`Product.price` on a non-stock product flows automatically into `SaleLine.unit_cost` and `SaleLine.unit_price`. **No new sale-line columns are needed** for T23's "capture unit_cost and selling_price directly on the line." `[sourced]`
- **Reporting is null-cost safe.** `backend/sales/summary.py` computes COGS from each line's `unit_cost` snapshot and coerces missing/null snapshots to `Decimal('0')` while reporting them via `missing_cost_lines` (`summary.py:11-20`). A non-stock line whose cost was left blank therefore contributes $0 to COGS (gross profit = selling price) and is surfaced in `missing_cost_lines`, not dropped. `[sourced]`
- **Non-stock already bypasses inventory/FIFO at the service layer.** At completion, non-stock lines are skipped for stock-availability checks and FIFO consumption, produce no `StockMovement`, and take no `CostLayer`. **T23's "bypass inventory & FIFO" is already satisfied**; this spec adds no inventory logic. `[sourced]`
- **Monetary field convention.** All money is `DecimalField(max_digits=12, decimal_places=2)`, non-negative for costs/prices, validated at most 2 fraction digits (`ReceiveSerializer.unit_cost`/`price`, `views.py:153-160`). `[sourced]`
- **`markup_margin` derives price only for stock.** `Product.update()` re-derives `price_from_cost(product.cost, product.markup_margin)` whenever the margin changes (`views.py:121-131`). Non-stock must **not** re-derive — its selling price is explicit and authoritative. `[sourced]`
- **The non-stock checkbox already exists on the form**, with no cost/price inputs today (`frontend/src/ProductPage.tsx:573-580`); stock pricing is explained by the static note "Supplier, unit cost and retail price are recorded when stock is received" (`ProductPage.tsx:471-474`). `[sourced]`

---

## 2. Data model changes

Only one column changes type; the rest of the design reuses existing columns.

| Column | Current | After | Rationale |
|---|---|---|---|
| `Product.cost` | `DecimalField(12,2, default=0)` (NOT NULL) | add **`null=True, blank=True`** | A non-stock unit cost is **optional**; blank must be stored as `NULL` (distinct from an explicit `0.00`), matching the nullable-cost precedent on `SaleLine.unit_cost`. |
| `Product.price` | `DecimalField(12,2, default=0)` (NOT NULL) | **unchanged** (still NOT NULL, default `0`) | The selling price must always have a concrete value (a non-stock sale line requires a non-null `unit_price`). `0.00` = free item is a valid explicit price. |
| `Product.non_stock` | `BooleanField(default=False)` | unchanged | Already the discriminator. |

**Migration:** one additive `AlterField` on `products.Product.cost` (new `null=True, blank=True`). No data backfill required — existing rows keep their current (non-null) cost values, and all existing behavior for non-null rows is unchanged. New migration bumps the current head (`0008_catalog_receiving_decouple` → `0009...`).

**Semantics by stock type (documented on the model):**
- **Stock product:** `cost`/`price` remain *derived* (receiving + margin) and **read-only** through the product API. Unchanged.
- **Non-stock product:** `cost`/`price` become *catalog inputs* — **writable** through the product create/update API. `cost` nullable (blank → `NULL`); `price` non-null (blank → `0.00`).

---

## 3. The zero-markup / separate service-fee representation

**There is no `margin`/`markup` concept on a non-stock product.** The explicit Selling Price fully determines what the customer pays; the Unit Cost independently determines gross profit. Therefore:

- **Zero markup** on a non-stock item is represented by **Selling Price == Unit Cost** on that same product (e.g. `cost = $5.00`, `price = $5.00`). Gross profit = `price - cost = $0.00`. This is just a data state — no special flag, no margin value, no derived formula.
- **A separate service-fee item is a *separate non-stock product record***, with its own Unit Cost and its own Selling Price (e.g. the utility token at cost $5 / price $5, plus a *distinct* "Service fee" product at cost $0.00 / price $1.00). Nothing in the pricing model couples the two; at the till the cashier adds whichever are needed.
- **`Product.markup_margin` is NOT used to derive a non-stock price, and is never applied to a non-stock product.** It remains meaningful only for stock products (receiving/repack derivation). The form hides it for non-stock (§7); the backend **never re-derives `Product.price` from `Product.cost` for non-stock** (§4).

> The form must never imply that "selling price is auto-computed from cost for non-stock" or that the service fee is part of the token's price. They are independent products.

---

## 4. API / schema contract

### 4.1 Serializer changes (`backend/products/views.py`, `ProductSerializer`)

1. **Remove `cost` and `price` from `Meta.read_only_fields`** (leaving `('supplier',)`).
2. **Declare them writable, optional:**
   ```python
   cost  = serializers.DecimalField(max_digits=12, decimal_places=2,
           min_value=Decimal('0'), required=False, allow_null=True)
   price = serializers.DecimalField(max_digits=12, decimal_places=2,
           min_value=Decimal('0'), required=False, allow_null=False)
   ```
   - `cost`: optional and `allow_null=True` (blank → `None`); when present must be `0 ≤ cost ≤ 9_999_999_999.99`, ≤ 2 fraction digits.
   - `price`: optional but **not null** (`allow_null=False`); when present must be `0 ≤ price ≤ 9_999_999_999.99`, ≤ 2 fraction digits. Absent on create → model default `0.00` (a free item is valid).
3. **Gate writability on the resulting stock type** in `ProductSerializer.validate(attrs)` (or an equivalent serializer hook). Compute the *resulting* `non_stock` from the request/instance:
   ```python
   proposed_non_stock = attrs.get('non_stock', instance.non_stock if instance else False)
   ```
   - **Stock (`proposed_non_stock` is falsy):** `attrs.pop('cost', None)` and `attrs.pop('price', None)` — silently ignore any submitted values, preserving the existing read-only contract. (Do **not** raise; the current contract "silently ignores," and the existing tests assert 201/200, not a 400.)
   - **Non-stock (`proposed_non_stock` is truthy):** keep `cost` (nullable) and `price` (non-null) in `attrs`; validate as above (a submitted `price: null` on a non-stock product → replace with `Decimal('0')` or 400; **recommend** treating `null`/blank price as `0.00` to keep the API forgiving, and rejecting negative/over-precision values with a field-level 400).
4. **Suppress the margin re-derivation for non-stock.** In `ProductSerializer.update()` (the `markup_margin` hook at `views.py:121-131`), guard on stock only:
   ```python
   if not self.instance.non_stock and 'markup_margin' in validated_data:
       ...  # existing price_from_cost re-derivation
   ```
   A non-stock product's explicit `price` is never overwritten by margin or by a change in `cost`.

### 4.2 Endpoint behavior (unchanged shape)

| Endpoint | Stock product | Non-stock product |
|---|---|---|
| `POST /api/products/` | `cost`/`price` in payload ignored (as today) | accepts `cost` (blank→`null`) and `price` (blank→`0.00`); stored |
| `PATCH/PUT /api/products/{id}/` | `cost`/`price` in payload ignored; name/other edits apply (as today) | accepts `cost`/`price`; stored verbatim |
| `GET /api/products/{id}/` | returns `cost`/`price` (derived) read-only semantics | returns `cost` (`null` if not set) and `price` |
| `POST /api/products/{id}/receive/` | as today | **unchanged 400** (non-stock can never receive — pricing is via the product API) |
| Stock adjust, repack, receiving, FIFO | unaffected | unaffected (all already skip non-stock) |

**Response serialization:** unchanged format — `cost`/`price` are already in the response (numeric strings, `cost` now `null` when non-stock blank). No new endpoint.

### 4.3 Toggling stock type (edge, explicitly scoped out)

- **Stock → non-stock on an existing product** with live on-hand stock: allowed by today's code but semantically risky (the quantity column stays populated). **Out of scope for T23**; recommend the coder preserve existing behavior and **not** add a guard here (a separate requirements task should own transition rules). This spec only ensures that whichever direction is saved, the writable-ness of `cost`/`price` follows the *resulting* `non_stock` flag.
- **non-stock → stock** on a product whose `cost` was left `NULL`: the product becomes a stock product with a null cost until the next receive sets it. Acceptable (receiving is the next step); existing code paths (`price_from_cost(None)` → treats as 0; `SaleLine` snapshot of `None`) already tolerate null.

---

## 5. Validation rules

Elementwise, mirroring the `ReceiveSerializer.unit_cost` / `price` policy (`views.py:153-160`):

| Rule | `cost` (Unit Cost) | `price` (Selling Price) |
|---|---|---|
| Pretty optional | Yes (blank/absent → `NULL`) | Yes (blank/absent on create → `0.00`) |
| Nullable in the store | Yes (`null` = no cost recorded) | No (always a number; `null` submitted → `0.00`) |
| Lower bound | `0` | `0` |
| Upper bound | `9_999_999_999.99` | `9_999_999_999.99` |
| Fraction digits | ≤ 2 | ≤ 2 |
| Negative | reject (field-level 400) | reject (field-level 400) |
| Non-numeric / NaN / Inf / bool | reject (DecimalField) | reject (DecimalField) |
| Stock product | **ignored** (never validated/ stored) | **ignored** |
| Margin-derived on edit | only via existing stock `update()` hook | never for non-stock |

Both are plain currency inputs in the UI. There is **no** relation required between `cost` and `price` (a selling price below cost is allowed — a loss leader or a genuinely priced-under-cost service is a legitimate data state; gross profit is simply negative).

---

## 6. Edge cases

| Case | Behavior |
|---|---|
| **Blank cost, non-blank price** (service charge) | `cost=null`, `price=$1.00`. Line `unit_cost=null` → `$0` COGS, reported in `missing_cost_lines`; gross profit = `$1.00`. |
| **Explicit zero cost, priced item** (free-to-source fee sold at `$1`) | `cost=0.00`, `price=$1.00`. Line `unit_cost=0.00` → `$0` COGS (clean, not "missing"); gross profit `$1.00`. |
| **Zero markup** (utility token) | `cost=$5.00`, `price=$5.00`. Line `unit_cost=$5.00`, `unit_price=$5.00` → `$0` gross profit. |
| **Separate service-fee item** | A *distinct* non-stock product with its own cost/price. No coupled math. |
| **Brand-new non-stock product, both blank** | `cost=null`, `price=0.00` (free item). Saleable. |
| **Negative / over-precision / huge values** | Field-level 400, nothing written. |
| **Price below cost** | Allowed; negative gross profit is legitimate (explicit contract, no cross-field constraint). |
| **Editing margins on a non-stock product** | `markup_margin` accepted/stored but **never** used; `price` not re-derived. |
| **PATCH to a stock product that submits cost/price** | Ignored (existing tests keep passing). |
| **Non-stock product sold** | No `StockMovement`, no `CostLayer`, line keeps the `product.cost`/`price` snapshot. Already true today. |
| **Later edit to `Product.cost`/`price` after a sale** | Historical `SaleLine.unit_cost`/`unit_price` snapshots never restate (existing `save()`/FIFO semantics). |
| **Toggling stock→non-stock / non-stock→stock** | Writable-ness follows the resulting flag; live-stock toggling is explicitly **out of scope** (see §4.3). |

---

## 7. UI contract (Non-stock product form)

Work from `frontend/src/ProductPage.tsx`. When **`non_stock` is checked**, replace the stock-only "Margin & stock" fields with a concise non-stock pricing group; keep everything else unchanged.

- **New fields shown only for non-stock products** (a new "Pricing" section):
  - **Unit Cost** — optional currency input (HTML number, `step="0.01"`, `min="0"`). **Blank → `null`.** Placeholder/help: *"Optional. The cost you pay for this item. Leave blank if there is no cost, enter 0 for a zero-cost fee."*
  - **Selling Price** — currency input (default `0.00`, `min="0"`, `step="0.01"`), required-in-practice but blank allowed → `0.00`. Help: *"The price charged to the customer."*
- **For stock products** keep the existing static note ("Supplier, unit cost and retail price are recorded when stock is received") and the Markup margin (%) input — **do not** change stock behavior.
- **Hide the Markup margin (%) input for non-stock** (it is meaningless there and would invite the cost/price conflation T23 warns against). Do not remove the server field.
- **Zero-markup / service-fee guidance, kept brief** (T23: "Keep Form UI Concise"). One short helper line under the Selling Price, e.g.: *"Selling price is set directly, not derived from cost. For zero markup, set price equal to cost. Add a separate product for a service fee."* Keep it to one sentence — do not clutter.
- **Validation (inline):** non-negative, ≤ 2 decimals, numeric for both; clear suppressed message if a stock product attempts cost/price (not rendered). No cost↔price relationship enforced.
- **Currency formatting:** `$`+2-dp formatting consistent with the rest of the form; blank cost submitted as `null`, blank price as `0.00`.
- **Payload:** submit `cost` (number or `null`) and `price` (number) **only when `non_stock` is true**; when a non-stock product is submitted with a blank cost, send `cost: null`. Do **not** send cost/price for stock products (keeps the read-only contract and existing tests green).

---

## 8. Acceptance criteria

### Backend / API
- **AC-1 (create non-stock with cost & price).** `POST /api/products/` with `non_stock: true`, `cost: "5.00"`, `price: "5.00"` returns 201 and persists `Product.cost == 5.00`, `Product.price == 5.00`.
- **AC-2 (create non-stock, blank cost).** `POST` with `non_stock: true`, `cost: null` (or omitted) and `price: "1.00"` persists `cost is None`, `price == 1.00`; `GET` returns `"cost": null`.
- **AC-3 (create non-stock, zero values).** `cost: "0.00"`, `price: "0.00"` persist as zero (a $0 free/zero-cost fee) — distinct from null.
- **AC-4 (PATCH non-stock pricing).** `PATCH` on a non-stock product updates `cost`/`price` verbatim (e.g. cost stays as typed, price not margin- or nickel-rounded).
- **AC-5 (margin ignored on non-stock).** PATCH a non-stock product's `markup_margin` (e.g. to 50) does **not** change `price` (explicit price authoritative).
- **AC-6 (stock unaffected — regression).** All existing `test_product_catalog_contract.py` cases pass: stock create ignores submitted cost/price (201, cost/price stay 0), stock PATCH ignores cost/price, catalog returns derived cost/price.
- **AC-7 (invalid values rejected).** Negative `cost`/`price`, values with > 2 fraction digits, and values over `9_999_999_999.99` on a non-stock product each return a field-level `400` and write nothing.
- **AC-8 (serialization).** `GET /api/products/{id}/` on a non-stock product returns `cost` (null when blank) and `price`; both numeric-string or null.
- **AC-9 (no inventory side effects).** Creating/saving a non-stock product creates no `CostLayer`, `Receipt`, `StockMovement`, or `Repack`; the receive action on a non-stock product still returns 400.
- **AC-10 (sale-line capture).** Adding a non-stock product to a cart and completing the sale stores `SaleLine.unit_cost == product.cost` (or null) and `SaleLine.unit_price == product.price`; COGS/z-report handles null cost as $0 (reported in `missing_cost_lines`) without error.

### UI
- **AC-11 (fields shown conditionally).** Checking "Non-stock product" reveals **Unit Cost** (optional) and **Selling Price** (`0.00` default) and hides **Markup margin (%)**; unchecking hides them and restores the stock margin/stock-note layout.
- **AC-12 (blank/zero flows).** A user can save a non-stock product with a blank cost and a zero price; a blank cost round-trips as null; typing `0` saves as `0.00`.
- **AC-13 (validation feedback).** Entering a negative value, non-numeric, or > 2 decimals shows an inline error and blocks save; valid saves succeed and navigate as today.
- **AC-14 (no conflation).** The form shows the single-sentence zero-markup/service-fee helper and never labels the Selling Price as derived from cost; no service-fee field is introduced on the token product.
- **AC-15 (concise).** The added helper text is at most one short sentence; no lengthy description is added (T23 UI constraint).

---

## 9. Files to change (map for implementers)

| File | Change |
|---|---|
| `backend/products/models.py` | `Product.cost` → add `null=True, blank=True`; update the class docstring to note cost/price are derived for stock but catalog-input for non-stock. |
| `backend/products/migrations/` | new `0009_...` `AlterField` on `Product.cost` (`null=True, blank=True`). |
| `backend/products/views.py` (`ProductSerializer`) | Remove `cost`/`price` from `read_only_fields`; declare writable optional; gate writability in `validate()` on resulting `non_stock`; guard the margin hook on `not non_stock`. |
| `frontend/src/ProductPage.tsx` | Conditionally render Unit Cost + Selling Price and hide Markup margin for non-stock; send `cost`/`price` only for non-stock; inline validation; one-sentence helper. |
| `backend/tests/test_product_catalog_contract.py` | Keep existing cases; add non-stock create/PATCH/validation cases (AC-1…AC-8). |
| `frontend/tests/unit/*` | Add non-stock pricing form cases (AC-11…AC-15); keep existing stock cases green. |

## 10. Outstanding decision for the owner

1. **Blank Selling Price on a non-stock product** — spec **recommends** treating blank/`null` price as `0.00` (a free item) so the API is forgiving and a sale line always has a price. The alternative — **rejecting** a blank/`null` price with a 400 and making Selling Price *required* for non-stock — is stricter and surfaces an un-priced item immediately. Both satisfy T23 ("explicit"); the recommended option matches the existing *forgiving* money-validation style. Only the coder's validator differs (blank→0 vs blank→error); everything else is unchanged. `[assumed — flag to owner if the store wants Selling Price to be mandatory for non-stock]`.

## Files referenced
- `backend/products/models.py` (`Product.cost`/`price`) and `backend/products/pricing.py` (`price_from_cost`).
- `backend/products/views.py` (`ProductSerializer`, `ProductSerializer.update` margin hook, `ReceiveSerializer` validation precedent).
- `backend/tests/test_product_catalog_contract.py` — stock read-only contract that must keep passing.
- `backend/sales/models.py` (`SaleLine.unit_cost` snapshot / `unit_price`), `backend/sales/services.py` (FIFO skip for non-stock, `add_item` price default).
- `backend/sales/summary.py` (null-cost COGS + `missing_cost_lines`).
- `backend/inventory/views.py` (non-stock cannot adjust).
- `frontend/src/ProductPage.tsx` (non-stock checkbox, stock pricing note, form structure).
- Prior art: `docs/requirements-summary-repack-child-cost-price.md` (field/rounding conventions), `docs/designs/catalog-receiving-fifo-design.md` (derived-cost rationale), `research/product-creation-margin-suggested-price.md` (form/margin wiring).
