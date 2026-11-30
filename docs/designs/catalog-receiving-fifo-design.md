# Design: Decouple catalog definition from receiving, add FIFO costing

**Decision this design serves.** Split what belongs on a **product catalog record**
from what belongs on a **receiving transaction**, and make the cost of goods sold
(COGS) follow a first-in-first-out (FIFO) lot order instead of the product's one
mutable `cost`/`price` field.

**Status.** Research + design only. No production code changed. Behavioural claims
about the current code are graded `[sourced]` (verified by reading the listed files
at HEAD `cab0d32`) or `[inferred]` (reasoned from code). Downstream implementation
tasks (the `t_3d95a74c` / sub-tasks) should implement against this document.

**Current latest migrations:** `products.0007`, `inventory.0008`. New migrations for
this work are `products.0008` / `inventory.0009+`.

---

## 1. Current-state field map (catalog vs transaction)

### What is stored on `Product` today — `backend/products/models.py:19-58` `[sourced]`

| `Product` field | Kind today | Notes |
|---|---|---|
| `name` | **Catalog** | retained |
| `category` (FK) | **Catalog** | retained |
| `sku` | **Catalog** | generated, read-only in API `[sourced]` |
| `description` | **Catalog** | retained (not flagged for removal) |
| `price` | **Transaction-ish (mutable current)** | retail price, used as default `SaleLine.unit_price` at add-to-cart `[sourced]` (`sales/services.py:110`). To be *derived*, not form-entered. |
| `cost` | **Transaction-ish (mutable current)** | single mutable unit cost; default `unit_cost` in receive and snapshot source for `SaleLine.unit_cost` `[sourced]`. To be *derived*, not form-entered. |
| `markup_margin` | **Catalog** | per-product gross-margin %; default 10 `[sourced]`. **Retained.** |
| `min_stock` | **Catalog** | retained |
| `non_stock` | **Catalog** | retained |
| `supplier` (FK) | **Transactional artifact** | supplier really belongs to "who supplied this delivery". **Move to Receipt; drop from form.** |
| `active` | **Catalog** | retained |
| `unit_product` / `units_per_pack` | **Catalog** | pack mapping `[sourced]`; retained |
| `quantity` | **Materialized on-hand** | retained (single source of truth, kept in lock-step by `StockMovement.save/delete` `[sourced]`) |

### What the product create/edit form exposes today — `frontend/src/ProductPage.tsx`

- **Basic info:** Name, Category, SKU (edit, read-only), **Supplier** (+ inline create)
  `[sourced]` (`ProductPage.tsx:598-617`).
- **Pricing & stock:** **Cost** (+ required `*`), **Markup margin (%)**, **Retail
  price** with the **Suggested price** helper label beneath it, **Min stock**,
  **Initial stock** (create-only) `[sourced]` (`ProductPage.tsx:623-705`).
- **Pack mapping** (manager/admin only), **Status** (active, non-stock) `[sourced]`.

The form **submits** `price`, `cost`, `supplier`, `markup_margin`, `min_stock`,
`active`, `non_stock`, mapping fields, and on create with `initial_stock > 0` a
`POST /api/products/{id}/receive/` with `unit_cost: payload.cost` `[sourced]`
(`ProductPage.tsx:435-477`).

### The receiving data model already exists — `backend/inventory/models.py`, `backend/products/views.py:211-301`

Every `POST /api/products/{id}/receive/` currently writes, atomically, `[sourced]`:

1. `Receipt(supplier, operator, received_at, reference, note)` — supplier defaults to
   `product.supplier`, overridable by a `supplier` id in the request; rejected 400 if
   unresolvable `[sourced]` (`products/views.py:231-246`).
2. `ReceiptLine(product, quantity, unit_cost)` — `unit_cost` defaults to `product.cost`
   when omitted `[sourced]` (`products/views.py:265-270`).
3. `StockMovement(movement_type='receive', quantity, reference, note, adjusted_by)` —
   applies the `F()` on-hand increment `[sourced]`.
4. `CostLayer(product, quantity, unit_cost, received_at, source_reference)` — a
   "received-batch cost layer" row, ordered by `received_at` `[sourced]`
   (`products/views.py:279-282`, `inventory/models.py:84-106`).
5. Updates `Product.cost = unit_cost` when a unit_cost was supplied `[sourced]`
   (`products/views.py:283-285`).

So the skeleton for concerns (3) and (4) **already exists**: `Receipt`/`ReceiptLine`
are the receiving document and `CostLayer` is a per-batch lot. What is missing for
the requested design:

- `CostLayer` carries **full received** `quantity`; nothing ever decrements it, and no
  sale path consumes it — so there is **no FIFO consumption today** `[sourced]`/
  `[inferred]` (no code references `CostLayer` outside the receive write path and
  admin `[sourced]` via grep).
- `SaleLine.unit_cost` is snapshotted from **`Product.cost`** at line creation
  (`sales/models.py:596-600`), and `complete_sale_stock` writes sale movements with
  **no cost** and no layer linkage `[sourced]` (`sales/services.py:364-369`). COGS in
  `sales/summary.py` reads that per-line snapshot `[sourced]` (`summary.py:286-300`).
- The receive form/UI (`InventoryPage.tsx:58-64,215-242`) only collects
  `quantity`/`unit_cost`/`note`. It does **not** expose `supplier`, a manual
  `received_at`, a `reference`, or a **lot/batch number** `[sourced]`.
- The receive endpoint accepts `source_reference` but the frontend never sends it.
- Repack records cost at the **current** `Product.cost`; refund/void restock records
  `cost=product.cost` `[sourced]` (`inventory/services.py:247-268`,
  `sales/services.py:964-980`).

---

## 2. Field classification — what stays catalog, what moves to receiving

### (1) Catalog fields to RETAIN on `Product` (unchanged semantics)

`name`, `category`, `markup_margin`, `min_stock`, `unit_product`/`units_per_pack`
(pack mapping), `active`, `non_stock`, plus `sku` (generated) and `description`.
No model or API change for these beyond removing the not-relevant form fields below.

### (2) Fields to REMOVE from product creation

| Field | What happens | Where it lives after |
|---|---|---|
| **Supplier** | Removed from the product create/edit form and from `Product`. Supplier selection moves to the **receive** (and, going forward, any inventory-in) flow. | On `Receipt.supplier` (already there). Drop the `Product.supplier` FK (see §5). |
| **Cost** | Removed from the create/edit form. The unit cost of incoming goods is entered at **receive time only**. | On `ReceiptLine.unit_cost` (already there). `Product.cost` becomes a **derived/last-known** value maintained on receive, not user-edited (see §5). |
| **Price (Retail price)** | Removed from the create/edit form. Retail price is **derived** from the receive unit cost and the product's `markup_margin`, using the same gross-margin formula the Suggested-price hint already uses (`price = unit_cost / (1 - markup_margin/100)`) `[sourced]` (`suggestedPrice.ts:68`). | `Product.price` becomes a **materialized derived** value recomputed on receive and on margin change, not user-entered. Sale line defaulting keeps reading it. |
| **Suggested Price helper label** | Removed along with the Cost/Price inputs. | Deleted from `ProductPage.tsx` (the `retail-price-suggested` hint and its `suggestedPrice`/`computeSuggestedPrice` call sites in the form); `suggestedPrice.ts` may be removed or kept only if Settings still uses it (it is form-only — remove). |

Rationale: supplier, unit cost, and sale price are all *transactional* facts that
should arrive when stock (or a sale) is recorded — not be baked into the catalog
record where they can silently drift from what actually happened.

---

## 3. New/changed receiving data model

**Reuse the existing `Receipt` / `ReceiptLine` / `CostLayer`; do not invent a new
"receiving" model.** Extend to capture the lot dimensions cleanly.

### `Receipt` (unchanged) `[sourced]`
`supplier`, `received_at`, `operator`, `reference`, `note`. Keeps its role as the
receiving document header.

### `ReceiptLine` — add `received_at` and lot identity
One row per product line per delivery = one **batch/lot** `[inferred from domain]`.
Add:
- `received_at` (DateTime, `default=timezone.now`) — the line's received date. Today
  only `Receipt.received_at` exists; a line-level date lets a lot carry its own date
  without resplitting receipts. Defaults to the receipt's date.
- `lot_number` (Char, `max_length=64`, `blank=True`) — explicit supplier/manual lot or
  batch identity (optional). When blank, the system derives identity from
  `receipt_id` + line id (stable per-batch key).

### `CostLayer` becomes the live FIFO lot
Extend the existing model (keep `product`, `unit_cost`, `received_at`,
`source_reference`):
- Add `receipt_line` FK → `ReceiptLine` (nullable, `SET_NULL`) so the lot is traced
  back to its receiving document.
- Add `remaining` (IntegerField, default = full `quantity`) — the un-consumed units.
  Rename/repurpose the existing `quantity` as "received quantity" (kept for the
  valuation/audit record). Maintain `CONSTRAINT quantity >= 0 AND remaining >= 0 AND
  remaining <= quantity`.
- Ordering fixed to `['received_at', 'id']` (currently only `['received_at']`
  `[sourced]`) so ties in received date break deterministically by insertion id — the
  FIFO tiebreak (2).
- Optionally (recommended) a `CostConsumption` join model: `sale_line` or
  `stock_movement` FK → `layer`, `quantity`, `unit_cost` — the per-sale-lot lineage
  ledger, so COGS attribution is auditable. See §4.

Alternative considered and rejected: a brand-new `StockLot`/`Batch` model duplicating
`CostLayer`. `CostLayer` already models "a batch received at a unit cost"; carrying it
forward as the lot avoids a redundant table and a duplication of the receive write
path. **Downside:** the name says "cost layer," so the team must treat it as the FIFO
lot henceforth (documented here).

---

## 4. FIFO consumption algorithm

**Trigger:** sale **completion** (`complete_sale_stock`, `sales/services.py:325`),
which today already locks the product row(s), validates on-hand in the same
transaction, and writes the negative `sale` movements `[sourced]`. FIFO runs inside
that same atomic block.

**Ordering:** consume per product the product's `CostLayer` rows ordered by
`(received_at, id)` ascending (oldest received first; tie broken by insertion id) —
this satisfies "FIFO using receiving lots ordered by received date/id" (4).

**Algorithm (pure, unit-testable):**

```
For each sale line (non-stock products skipped):
    need = line.quantity
    allocate = []                      # (layer, qty_consumed)
    for layer in layers(product, order by received_at, id) with remaining > 0:
        if need == 0: break
        take = min(need, layer.remaining)
        allocate.append((layer, take))
        need -= take
    if need > 0:
        # On-hand check already ran, but guard the invariant:
        raise TransactionError('Insufficient stock for FIFO consumption')

    fifo_unit_cost = Σ(take * layer.unit_cost for allocate) / line.quantity
    line.unit_cost = fifo_unit_cost            # keep existing snapshot column
    line.save(update_fields=['unit_cost'])      # first insert already snapshots; overwrite
    movement = StockMovement(sale, -line.quantity, cost=fifo_unit_cost, reference=sale...)
    for layer, take in allocate:
        layer.remaining -= take; layer.save(update_fields=['remaining'])
        CostConsumption.create(line/movement, layer, take, layer.unit_cost)
```

**Lineage & audit:** the `CostConsumption` join rows make "which lot funded which
unit of this sale" reproducible; `SaleLine.unit_cost` keeps the FIFO-weighted snapshot
so `sales/summary.py` COGS keeps working without a rewrite `[sourced]`.

**Edge cases to define explicitly in implementation:**
- **No layers exist** (legacy products, or non-stock): fall back to `Product.cost`
  for `line.unit_cost` and issue no `CostConsumption` rows (documented legacy path).
- **Repack** (`inventory/services.perform_repack`): a `repack_out` should *consume*
  lots FIFO (same algorithm) and the `repack_in` should *create* a new `CostLayer`
  on the target at the consumed weighted cost (`cost` used by the two movements
  today `[sourced]`). Keep the target layer date = repack time.
- **Refund/void restock** (`sales/services.py:_restock`, currently
  `cost=product.cost`): returning goods should *create* a new `CostLayer` on the
  product at the return valuation (the FIFO cost that was booked on the sale line being
  reversed). Date = now. Do not try to "push back" into original lots — that would
  reorder FIFO and is not standard.
- **Damage/adjustment** (`inventory/views.py:_apply_adjustment`): a negative
  adjustment/damage should consume lots FIFO; a positive one should add a layer (at
  `product.cost`) or be a FIFO-neutral correction. Simplest v1 rule: negative
  adjustment/damage consumes FIFO; positive adds a layer at current cost. Document.

**Concurrency:** keep everything inside the existing atomic block with product rows
locked (align with `complete_sale_stock`'s `select_for_update` ordering `[sourced]`).
Layer updates use the same transaction so a race cannot double-consume `remaining`;
the `remaining >= 0` CHECK is the DB-level last resort (SQLite). Mirror the existing
CHECK-guard pattern from `Product.quantity`.

---

## 5. Migration / backfill

**Goal:** do not restate historical closed periods; switch to FIFO cleanly going
forward with reproducible current stock.

1. **`Product.supplier` drop.** `inventory.0003` already made `Receipt.supplier`
   `PROTECT` `[sourced]`; every historical receive already wrote a `Receipt` with a
   supplier (defaulting to the then-`product.supplier`). Drop the `Product.supplier`
   FK in a data migration: first confirm no untracked call site reads
   `product.supplier` (grep `products/views.py`, `admin`, tests), then
   `RemoveField`. Historical `Receipt.supplier` retains the supplier fact.
2. **`Product.cost` / `Product.price` become derived.** Keep the columns (they feed
   `SaleLine` defaulting `[sourced]` and legacy-lot fallback). Add a migration that
   does nothing to existing rows (values are already "last known"); going forward the
   receive path and the FIFO writer maintain them. Document that they are no longer
   API-writable.
3. **`CostLayer.remaining` backfill.** Data migration: set `remaining = quantity` for
   all existing layers (sales so far never deducted from layers, so every layer is
   fully intact). Also backfill `CostLayer.receipt_line` by matching
   `(product, unit_cost, received_at, source_reference)` against `ReceiptLine`
   where unambiguous; leave null where it cannot be matched.
4. **Existing `SaleLine.unit_cost` snapshots** are left as-is (they were captured from
   `Product.cost`, which was the then-current cost). No restatement. Optionally document
   that pre-FIFO COGS uses those snapshots and post-FIFO COGS uses FIFO weights — both
   are defensible, and neither is recalculated again later.
5. **`CostConsumption` (if added)** has no backfill (only new rows from go-forward).

Run migrations as ordinary Django migrations (`inventory.0009+`, `products.0008`)
with a dry-run on a copy of `db.sqlite3`; the repo convention is a local `db.sqlite3`
that is never committed `[sourced]` (`.gitignore`).

---

## 6. API / UI changes and acceptance criteria

### Backend API
- `ProductSerializer` (`products/views.py:25-41`, fields `'__all__'` `[sourced]`):
  make `cost` and `price` **read-only**; drop `supplier` from the serializer (and the
  in-DRF `supplier_name` lookup) once the FK is removed. `markup_margin` stays
  writable (it drives the derived price).
- `ReceiveSerializer` (`products/views.py:107-123`) `[sourced]`: add optional
  `supplier` (PK), `received_at` (ISO datetime, defaults to now), `reference` (alias
  for `source_reference`), `lot_number`. Keep `quantity`/`unit_cost`; **require**
  `unit_cost >= 0` when the product has stock layers (recommended: make it required,
  since FIFO needs a per-batch cost — reject a receive with no unit_cost rather than
  silently defaulting, once a product already has layers).
- `receive` action (`products/views.py:211-301`): write `ReceiptLine.received_at` /
  `lot_number`, extend `CostLayer` (remaining = quantity, `receipt_line`, ordering),
  recompute `Product.cost`/`Product.price` from the receive unit cost + margin.
- Sale completion (see §4) + repack/refund/damage lot wiring.
- Add a read-only lot-view endpoint (e.g. `GET /api/products/{id}/lots/` returning
  `CostLayer` remaining/unit_cost/received_at/lot_number) for inventory reconciliation.

### Frontend UI
- `ProductPage.tsx`: remove the **Supplier**, **Cost**, **Retail price**, and
  **Suggested price** inputs + the supplier inline-create modal and the
  pricing-settings fetch for the form (keep create/edit simple: name, category, margin,
  min-stock, initial-stock, pack mapping, status). The shrinking margin/cost wiring in
  `ProductPage.tsx` and `suggestedPrice.ts` is removed from the form.
- `InventoryPage.tsx` **Receive dialog**: extend from `{quantity, unit_cost, note}`
  `[sourced]` to `{supplier, unit_cost, quantity, received_at?, reference, lot_number,
  note}`. Supplier becomes **required** here (it is required on `Receipt` already).
- Product detail/Stock movements list can show `CostLayer`/lot state if desired via the
  new lots endpoint.
- `docs/pricing-settings.md` and `CHANGELOG.md` updated to say retail price is now
  derived from the receive unit cost + per-product margin, not entered on the form.

### Acceptance criteria
- Creating a product **without** supplier/cost/price succeeds; the form has no supplier,
  cost, retail-price, or suggested-price UI.
- Receiving stock captures `supplier`, `unit_cost`, `quantity`, `received_at`,
  `reference`, `lot_number`; a product with layers cannot receive without a unit_cost.
- After a receive of `N` @ `U`, `Product.price == U / (1 - markup_margin/100)` and
  `Product.cost == U` (derived, both read-only in API).
- Selling `q` consumes oldest-first lots: two receives @ differing unit_cost sell the
  earlier cost first; `SaleLine.unit_cost` equals the FIFO-weighted cost; layer
  `remaining` decrements; `CostConsumption` (if added) rows record the split.
- A sale larger than total layer remaining is rejected (400/409) or falls back per §4 —
  never oversells.
- Repack out consumes FIFO and repack in creates a target lot at the consumed cost;
  refund/void restock adds a new layer valued at the reversed FIFO cost.
- `sales/summary.py` COGS for post-change sales uses `SaleLine.unit_cost`
  (`[sourced]` it already does), so Z-report/dashboard figures remain consistent.
- Full backend `pytest` + frontend `tsc --noEmit` / `vite build` pass; playwright
  `product.spec.ts` updated for the removed fields.

---

## Implementation sequencing (for the decomposer)

1. Backend model + migration: `CostLayer` (remaining, ordering, receipt_line),
   `ReceiptLine` (received_at, lot_number), drop `Product.supplier`, backfill.
2. Backend API: read-only cost/price, extended `ReceiveSerializer`/receive action,
   lots endpoint.
3. Backend FIFO service + wiring at sale completion / repack / refund / damage.
4. Frontend: `ProductPage` field removal, `InventoryPage` receive dialog extension.
5. Tests + docs (`pricing-settings.md`, `CHANGELOG.md`).

Each step is independently shippable; the FIFO service (3) is the load-bearing piece
and should carry its own pure-function unit tests before it touches the sale path.
