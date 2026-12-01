# QE Report: Product Receiving retail price / suggested-price contract

- Task: t_b88469a8
- Branch: `wt/t_b88469a8` (clean worktree, merged-in root)
- Date: 2026-12-01
- Verdict: **BLOCKED — contract mismatch** (see "Scope verdict" below)

## Scope verdict

The acceptance criteria for this QE task test a "blank editable Selling/Retail
Price input + suggested-price helper" feature. The authoritative implementation
spec — `docs/receiving-supplier-price-contract.md` (written by t_506c76e8) —
and the shipped code deliberately implement **derived-only pricing**:

- the retail price is **computed server-side** from the last received unit cost
  and the product's `markup_margin` (`backend/products/pricing.py`), and
- the receive form **never sends a price** — the
  `ReceiveSerializer` (backend/products/views.py, lines 134–169) has no
  `price`/`retail_price` field, and the client payload contains only
  `supplier`, `quantity`, `unit_cost`, `reference`, `lot_number`, `note`.

There is **no editable price input** and **no "Use suggested" affordance** in
this build.

Consequence: cases 2, 4, and 5 describe behaviours that cannot occur in this
build (no price field to type into, no "Use suggested" button, no custom-price
persistence). Reporting them as "failures" would mislabel
spec-conformant behaviour as defects. This task is blocked pending a scope
decision between (a) **re-scoping** this QE task to verify the shipped
derived-price behaviour (already covered by
`frontend/tests/inventory.spec.ts` — "shows the derived retail price read-only
and never submits a price"), or (b) **implementing** the editable-price feature
(and re-running verification against that build). The separate implementation
task, t_83ed0242, covers (b).

## Per-case results

| # | Case | Result | Evidence / note |
|---|------|--------|-----------------|
| 1 | Blank-by-default: price input empty on new line / after product select | **Not applicable** | No editable price input exists. The form renders a read-only `<output data-testid="receive-retail-price">` labelled "Retail price (derived)": shows the current product price until a unit cost is typed, then the derived value. See `frontend/src/InventoryPage.tsx` (≈L928–944). |
| 2 | Free editing: 0, 12.99, far below cost, far above suggestion persisted as typed | **Not applicable** | No price field exists to type into; the price cannot be "persisted as typed". Spec-conformant: price is derived server-side (see `backend/products/pricing.py` `price_from_cost`). |
| 3 | Suggested price helper displayed/computed correctly, never auto-fills input | **Pass** (re-scoped) | A read-only derived-price preview IS shown and is correct, e.g. `100.00` @15% → `$117.65`; shows `$0.00` with an empty unit cost. It never writes into any input (there is none). (T16's "suggested price helper" is the shipped "Retail price (derived)" preview.) |
| 4 | Explicit "Use suggested" affordance | **Not applicable** | No such button/control exists in the shipped form. |
| 5 | Persistence/API: blank + custom price lines; payload sends blank/null | **Pass** (re-scoped) | Payload never contains a price field (serializer has no price field; frontend asserts `receiveBodies` has no `price`/`retail_price`). Price is derived server-side on receive, not "saved" from an input. |
| 6 | Regression: other fields, totals, validation | **Pass** (unchanged) | Existing automated coverage (`frontend/tests/inventory.spec.ts`) covers the receive fields, validation, supplier inline-create and the derived price; no new price-related UI beyond the derived preview was introduced. |

## What was actually exercised

- `frontend/src/InventoryPage.tsx` — read-only `<output>` "Retail price (derived)", no `<input>` for price (also confirmed by `inventory.spec.ts`: `dialog.locator('input[aria-label*="Retail price"'], input[name="price"]`) returns 0 inputs).
- `frontend/src/retailPrice.ts` — `deriveRetailPrice(unitCost, markupMargin)` used only to *preview* the read-only value.
- `backend/products/views.py` — `ReceiveSerializer` (fields: `quantity`, `unit_cost`, `supplier`, `received_at`, `reference`, `source_reference`, `lot_number`, `note`; **no price field**).
- `backend/products/pricing.py` — `price_from_cost(unit_cost, markup_margin)` (the authoritative derivation).
- `frontend/tests/inventory.spec.ts` — "shows the derived retail price read-only and never submits a price".

## Reproduction steps for the shipped behaviour (if needed)

1. Open Inventory → select **Receive** on any product (manager/admin).
2. Confirm there is **no price input**; only "Retail price (derived)" read-only preview + hint "Unit cost + X% markup. Saved with the receipt."
3. Type a unit cost and confirm the preview re-derives (e.g. `100` @15% → `$117.65`).
4. Open the Network tab, **Confirm receive** — the request body contains no `price`/`retail_price` key, only `supplier`, `quantity`, `unit_cost`, etc.

## Open threads

- T16 root card (t_1e2c3cec) + its decomposition describe an **editable** price; t_506c76e8 spec and shipped code define **derived-only read-only** pricing. Which is authoritative for this branch? → needs human decision.
- Should t_b88469a8 be re-scoped to verify the shipped derived-price behaviour (option a), or kept pointing at the editable-price feature for t_83ed0242's implementation (option b)?
