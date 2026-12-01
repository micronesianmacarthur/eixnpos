# Requirements Summary — Repack: Child Unit Cost & Child Selling Price Auto-Population and Rounding

**Decision (one line).** The repack flow gains two **editable, server-side-validated** per-unit monetary
inputs on the *target* (child) product — **Child Unit Cost** and **Child Selling Price** — that are
**auto-populated** from the consumed parent FIFO lot(s) and the child product's configured margin, with
**explicit rounding** (2-dp half-up for cost; round-*up*-to-the-nickel for the derived price), stored on the
new child `CostLayer` and reflected onto the child `Product.cost` / `Product.price` so subsequent sales of the
repacked units price correctly instead of staying at `0`.

**Task:** t_731b59c5 — Child cost/price auto-population and rounding rules (part of T17 `t_8c6c431f`).
**Status:** requirements only; **no production code was changed** by this task.
**Baseline:** `wt/t_731b59c5` from `integration/pos-v1` (`63748b0`).

**Grades.** `[sourced]` = observed in the repo at the baseline; `[inferred]` = reasoned consequence of the
code; `[assumed]` = a decision this spec makes for implementers. A requirement statement is prescriptive even
when it carries no grade.

## Grounding facts (verified against the baseline)

- **Repack service already computes the child unit cost.** In `perform_repack → _write_rows`
  (`backend/inventory/services.py:253–288`), a repack allocates the source FIFO lots
  (`allocate_fifo(source, source_quantity, fallback_cost=source.cost)`) and derives
  `target_unit_cost = (allocation.total_value / target_quantity).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)`.
  This is stored on the `repack_in` movement's `cost` and passed to `add_lot(...)` for the new target
  `CostLayer`. `[sourced]`
- **But the child Product's `price`/`cost` are NOT touched by a repack.** `docs/inventory-repack.md`
  ("Repack does not change `Product.cost`") and `test_ac27_cost_layers_follow_fifo_cost`
  (`backend/tests/test_inventory_repack_qe.py:556–569`) assert `parent.cost == child.cost == 2.50` unchanged
  after a split, with only the new `CostLayer.unit_cost` at `0.21`. So the child's **selling price stays `0`**
  until a receive or a margin-driven `Product.price` re-derivation happens. `[sourced]`
- **Pricing formula and rounding.** `backend/products/pricing.py::price_from_cost`:
  `price = cost / (1 - margin/100)`, quantized to `0.01` `ROUND_HALF_UP`; margins `< 0` or `>= 100` fall back to
  cost itself. `Product.markup_margin` defaults to `10`; the store default target margin is seeded to `15`.
  `[sourced]`
- **Monetary fields are uniformly `DecimalField(max_digits=12, decimal_places=2)`** — `Product.price`/`cost`,
  `CostLayer.unit_cost`, `ReceiptLine.unit_cost`/`retail_price`, `StockMovement.cost`. `[sourced]`
- **`CostLayer` has no retail-price field today.** It stores `product, quantity, unit_cost, received_at,
  source_reference, receipt_line, remaining, created_at`. The only retail-price-on-a-document precedent is
  `ReceiptLine.retail_price` (migration `inventory.0011`). `[sourced]`
- **Current repack request accepts only 4 fields.** `RepackCreateSerializer` (`backend/inventory/views.py:248–265`)
  takes `source_product, target_product, source_quantity, note`; everything else is server-derived and the
  frontend `RepackDialog.tsx` submits exactly those. `[sourced]`
- **Sale-line default price is `product.price`.** `backend/sales/services.py:111`
  `price = unit_price if unit_price is not None else product.price`. `[sourced]`
- **Currency has a nickel (`0.05`) denomination**, so "round to nearest 5" most naturally maps to the
  minor-unit multiple `0.05` in this system's cash model. `[sourced]` (`backend/sales/cash_count.py:5`)

---

## 1. Child Unit Cost auto-population

**R1.1 — Formula.** On a **split** (pack → unit), the default child (target) unit cost is the parent's
FIFO-weighted unit cost divided by the pack ratio, i.e. the total value of the consumed source lots divided by
the produced target quantity:

```python
allocation = allocate_fifo(parent, source_quantity, fallback_cost=parent.cost)
child_unit_cost_default = (allocation.total_value / target_quantity).quantize(
    Decimal('0.01'), rounding=ROUND_HALF_UP)
```

where `target_quantity = source_quantity × units_per_pack`. Because `allocation.total_value / source_quantity`
is the FIFO-weighted unit cost of the consumed parent stock, this is algebraically
`parent_unit_cost_consumed ÷ units_per_pack` as T17 states. **This equals the existing
`target_unit_cost`** computed in `_write_rows`, so the default requires no new formula. `[sourced]`

**R1.2 — Applies to the target of either direction.** The inputs describe the **target** product of the
repack (the product whose `CostLayer` is created): on a split that target is the child (unit); on a merge the
target is the pack being rebuilt. The default formula above holds for both — it is the consumed-value-per-created-unit.
`[assumed]`

**R1.3 — Rounding for cost.** Unit cost is quantized to **2 decimal places (the currency minor unit) with
`ROUND_HALF_UP`**, applied **once at computation time** (when the default is derived or when an operator-supplied
value is normalized for storage). This matches every existing monetary write in the system. `[sourced]`

## 2. Default Child Selling Price rule

**R2.1 — Formula.** The default child selling price is derived **in the target product's own configured margin**
(`target.markup_margin`) from the **effective** (auto or operator-supplied) child unit cost:

```text
raw_price   = child_unit_cost_effective / (1 - markup_margin / 100)
child_price = round_up_to_nickel(raw_price)                     # R2.2
```

using the same zero/negative-margin fallback as `price_from_cost` (margin `< 0` or `>= 100` → price = cost
before nickel rounding). The margin used is the **child product's own `markup_margin`**, never the parent's.
`[sourced]` (formula) `[assumed]` (margin source, per T17).

**R2.2 — Rounding for price.** The derived price is rounded **up (ceiling) to the nearest nickel** — the next
multiple of `0.05` (`0.05` being a real cash denomination in this system), i.e. `ceil(raw/0.05) × 0.05`:

```text
child_price = (Decimal.ceil(raw_price × 20) / 20)               # == ceil(raw_price / 0.05) × 0.05
```

> **Rounding-step ambiguity (needs owner confirmation).** T17's example `ceil(raw_price / 5) * 5` is quoted
> verbatim in the parent card. Taken literally on a dollar-denominated price it yields multiples of **$5.00**,
> which is implausible for single-unit repack pricing (e.g. a `$0.25` unit would round to `$5.00`). **This
> spec assumes "nearest 5" = 5 minor currency units = `$0.05` (the nickel)**. If the owner intended the literal
> `$5.00` step, only R2.2's granularity changes (step becomes `5.00`); every other rule is unchanged. Flagged
> in §8.

**R2.3 — Rounding applied once, at auto-population.** Nickel rounding is applied only when the server derives
the default price. When an operator supplies a child selling price explicitly, that value is **stored verbatim**
(§4) and is **not** nickel-rounded — mirroring how a typed `ReceiptLine.retail_price` is persisted verbatim.
`[assumed]`

**R2.4 — Dynamic recalc on cost edit.** When the operator edits **Child Unit Cost**, the auto-populated price is
**recomputed immediately from the new cost** (R2.1 + R2.2) unless the operator has also supplied an explicit
selling price (explicit price wins). Recalc happens client-side for preview and is re-derived server-side on the
effective values. `[assumed]`

## 3. Rounding rules summary

| Quantity | Precision | Mode | When applied |
|---|---|---|---|
| Child Unit Cost (auto) | 2 dp (`0.01`) | `ROUND_HALF_UP` | at computation |
| Child Unit Cost (operator-supplied) | 2 dp (`0.01`) | `ROUND_HALF_UP` (normalize only) | at persistence |
| Child Selling Price (auto) | 2 dp (`0.01`) | ceiling to next `0.05` multiple | at computation (once) |
| Child Selling Price (operator-supplied) | 2 dp (`0.01`) | none — verbatim | at persistence |
| Any dynamic cost→price recalc | 2 dp (`0.01`) | re-apply R2.1→R2.2 | per cost edit |

All fields remain `DecimalField(max_digits=12, decimal_places=2)`. No quantity rounding ever changes — quantities
stay whole integers (§ R1.5 of the repack spec).

## 4. Editability / override behavior

**R4.1 — Both fields are editable** in the repack dialog. `Child Unit Cost` and `Child Selling Price` are optional
inputs; when left blank the defaults above are used, when filled they override.
`[sourced]` (frontend edit intent) `[assumed]` (exact UI).

**R4.2 — Explicit values win.** A supplied child unit cost replaces the auto cost; a supplied child selling price
replaces the auto price. Supplying a price without a cost is allowed (cost stays computed; price verbatim).
Supplying a cost without a price is allowed (price is re-derived from the supplied cost per R2.1–R2.2).

**R4.3 — Reset affordance.** The dialog SHOULD offer a "restore suggested" action that re-enters the current
defaults. (Non-binding; recommendation.) `[assumed]`

**R4.4 — The child Product's derived price/cost follow the effective values** (see §5) so sale defaulting
(`product.price`) prices repacked units correctly — directly fixing the T17 rationale that "repacking leaves the
child product's selling price at 0". This **supersedes** the old `docs/inventory-repack.md` line "Repack does
not change `Product.cost`" and invalidates the `test_ac27` assertion that `child.cost` stays `2.50`
(`backend/tests/test_inventory_repack_qe.py:564–565`) — the QE task (`t_ce2e7757`) must update it.

## 5. Validation

**R5.1 — `child_unit_cost` (optional).** When present: a plain decimal, `0 ≤ value ≤ 9_999_999_999.99`, at most
2 fraction digits; booleans/strings/negatives/infinity rejected with a field-level 400 (same policy as
`ReceiveSerializer.unit_cost`). Blank or absent → default.

**R5.2 — `child_selling_price` (optional).** When present: a plain decimal, `0 ≤ value ≤ 9_999_999_999.99`, at
most 2 fraction digits; negatives rejected (mirrors `ReceiveSerializer.price`). Blank/absent → default.
**A supplied price is NOT required to be a nickel multiple** — manual prices are free (R2.3). `[assumed]`

**R5.3 — Both stay nullable on the request**, serialized alongside the existing four fields; unknown/derived
audit fields (direction, ratio, location, operator, SKUs, quantities) remain server-stamped and client-supplied
values ignored, per the existing repack contract.

**R5.4 — Atomicity preserved.** Validation and persistence happen inside the same single transaction as the
`Repack` + two movements + `CostLayer`; any validation failure writes nothing.

## 6. Edge cases

| Case | Behavior |
|---|---|
| **Zero parent cost** (parent received at `0.00` or never received, `Product.cost == 0`) | `allocation.total_value == 0` → child cost `0.00`; derived price `round_up_to_nickel(0) == 0.00`. Allowed, mirroring receiving `0.00` costs. `< 0` never occurs (cost inputs are `>= 0`; `Product.cost` is derived non-negative). |
| **Missing parent cost / no lots** (legacy stock) | `allocate_fifo` falls back to `source.cost` (existing behavior). If that is also `0` → `0.00` cost, `0.00` price. Repack still values output rather than failing. |
| **Negative values** | Structurally unreachable from derived costs; any explicit negative *input* is rejected (R5.1/R5.2). |
| **Multi-child splits** (same child produced from several pack parents / different ratios) | Each repack computes independently from **its own** source allocation and target quantity; no cross-repack averaging. Each repack creates its own child `CostLayer` with that repack's cost/price. FIFO keeps lot-level historical costs. The child `Product.cost`/`price` reflect whichever repack last produced it (consistent with "last known" semantics); per-lot cost integrity is unaffected. |
| **Merge direction** | Target is the rebuilt pack; cost default = consumed child value ÷ produced pack quantity (existing formula). Price derived from the pack's own margin. No special casing beyond R1.2. |
| **Margin 100 / negative** | Price falls back to cost before nickel rounding (`price_from_cost` path). |
| **Fractional / huge cost** | Rejected by R5.1/R5.2 bounds before any write. |

## 7. Exact fields to persist on the child stock layer (`CostLayer`) and Product

On each repack, the created target `CostLayer` MUST persist:

| Field | Value |
|---|---|
| `product` | the target Product (existing FK) |
| `quantity` | `target_quantity` (existing, whole units) |
| `remaining` | `target_quantity` (new lot, un-consumed) |
| `unit_cost` | the **effective** child unit cost (auto default **or** operator override), quantized 2-dp half-up |
| `retail_price` | **NEW** nullable `DecimalField(max_digits=12, decimal_places=2)` — the **effective** child selling price (auto default **or** operator override, verbatim if supplied); null only when the caller explicitly sends blank for a merge target with no price — for a split it is always derived, hence non-null |
| `received_at` | `timezone.now()` (existing) |
| `source_reference` | the repack `RP-…` reference (existing) |
| `receipt_line` | null (repack lots are not receiving documents; existing behavior) |

The `repack_in` movement's `cost` already equals the effective child unit cost (`sourced`); it MUST keep doing so.

The child **Product** columns MUST be updated to the effective values at repack time (superseding the old
"repack leaves Product.cost untouched" behavior — see R4.4) so that sale-line defaulting prices the units:

| Field | Value |
|---|---|
| `Product.cost` | effective child unit cost (2-dp half-up) |
| `Product.price` | effective child selling price (2-dp; nickel-rounded only when auto-derived) |

This mirrors how a receive updates `Product.cost`/`Product.price` from an effective `unit_cost`/`retail_price`.
Changing the child's `markup_margin` later re-derives `Product.price` as today via the `update` hook.

### Backend/API contract (for `t_f3898687`)

- `RepackCreateSerializer` gains optional `child_unit_cost` and `child_selling_price` (nullable, R5.1/R5.2).
- `perform_repack` (or `_write_rows`) accepts the effective cost/price, computes defaults when absent, validates,
  persists the `CostLayer` (+ new `retail_price`), the `repack_in` movement cost, and the child `Product.cost`/`price`.
- The repack response (`RepackSerializer`) SHOULD echo the effective `child_unit_cost` / `child_selling_price`
  for the create + history views. `[assumed]`
- New additive migration for `inventory.CostLayer.retail_price` (nullable, `max_digits=12, decimal_places=2`);
  existing rows stay null-safe.

### Frontend/API contract (for `t_226a7502`)

- `RepackDialog` adds the two optional inputs, prefills them with the defaults computed from the loaded
  parent/child cost + margin data (R1/R2), recomputes price on cost edit (R2.4), validates per R5, and submits
  them in the repack POST only when non-blank. Reuses/clients-side-mirrors the existing `deriveRetailPrice`
  rounding helper (`frontend/src/retailPrice.ts`) extended with the nickel-ceiling step.

## 8. Outstanding decision for the owner

1. **"Nearest 5" granularity** — assumed `$0.05` (nickel) vs literal `$5.00`. **Recommendation: `$0.05`.**
   A 5-cent step matches the cash model, keeps single-unit prices sane, and is the standard retail reading of
   "round up to the nearest 5 [cents]". `$5.00` would price most repacked single units absurdly high.

## 9. Acceptance criteria

- **AC-1 (default cost).** A split of `q` packs at ratio `r` from parent lots whose consumed value is `V`
  creates a child `CostLayer.unit_cost == (V/(q·r)).quantize(0.01, ROUND_HALF_UP)`; the value of all produced
  child lots equals the consumed parent value (value-neutral conversion).
- **AC-2 (default price).** With no operator-supplied price, `Product.price` of the child equals
  `round_up_to_nickel(child_unit_cost_effective / (1 - margin/100))` and equals the child `CostLayer.retail_price`.
- **AC-3 (rounding).** A cost of `0.21` at 15% margin yields raw `0.247…` → nickel-ceiling `0.25`; a cost of
  `3.08` at 10% yields raw `3.422…` → `3.45`. Costs in `0.005`-boundary cases round half-up (`x.005` → `x.01`).
- **AC-4 (override).** An operator-supplied `child_unit_cost`/`child_selling_price` is persisted verbatim (price
  not nickel-rounded), overrides the default, and the child `Product.cost`/`price` and `CostLayer` fields reflect it.
- **AC-5 (dynamic recalc).** Editing `child_unit_cost` re-derives the auto price; supplying an explicit price
  stops the recalc and the explicit price wins.
- **AC-6 (validation).** Negative, non-numeric, > 2-dp, and overflow values for either input return a field-level
  400 and write nothing; blank inputs fall back to defaults.
- **AC-7 (edge cases).** Zero/missing parent cost yields `0.00` cost and a `0.00` price without error; a shared
  child repacked from two different pack parents keeps separate lot costs and each repack's own price.
- **AC-8 (merge).** A merge persists the rebuilt pack's `CostLayer.unit_cost = value_consumed ÷ target_quantity`
  with `retail_price` derived from the pack's own margin (or blank-null when omitted).
- **AC-9 (regression).** Splitting/merging, FIFO consumption rows, concurrency (400/409), and the value-conservation
  invariant (R3.6 of the repack spec) still hold; the `test_ac27` cost assertion is updated per R4.4 and existing
  repack QE/unit/UI tests pass after the change.
- **AC-10 (API/UI).** The repack create response and history expose effective `child_unit_cost` /
  `child_selling_price`; the dialog renders, prefills, validates, and submits the two fields.

## Files referenced

- `backend/inventory/services.py` (`_write_rows`, `perform_repack`) — existing child-cost computation and persistence.
- `backend/inventory/models.py` (`CostLayer`, `Repack`, `StockMovement`) — fields to extend.
- `backend/inventory/views.py` (`RepackCreateSerializer`, `RepackSerializer`, `RepackCreateView`).
- `backend/products/models.py` (`Product.price/cost/markup_margin`) and `backend/products/pricing.py` (`price_from_cost`).
- `backend/products/views.py` (`ReceiveSerializer` validation precedent; `ProductSerializer.update` margin hook).
- `backend/inventory/migrations/0011_receiptline_retail_price.py` — prior art for an optional retail-price column.
- `backend/sales/cash_count.py` — nickel (`0.05`) denomination (rounding-step rationale).
- `backend/sales/services.py` — sale-line default price reads `product.price`.
- `frontend/src/RepackDialog.tsx`, `repackMath.ts`, `retailPrice.ts` — UI insertion points and rounding helper.
- `backend/tests/test_inventory_repack_qe.py` (`test_ac27`) — assertion superseded by R4.4.
- Parent: T17 (`t_8c6c431f`); downstream: `t_f3898687` (backend), `t_226a7502` (UI), `t_ce2e7757` (QE),
  `t_a1057615` (review).
