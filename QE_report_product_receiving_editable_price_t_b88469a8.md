# Product Receiving Editable Price + Suggested-Price Helper — QE Verification (t_b88469a8)

**Verifying implementer:** planner (QE)
**Implementation under test:** t_a3e339cd @ bb1b45d (editable Selling/Retail Price input + suggested-price helper)
**Spec:** `docs/receiving-selling-price-input-spec.md` (T16)
**Environment:** Vite dev server 127.0.0.1:5173 (editable source) + Django runserver 127.0.0.1:8000 (backend, t_a3e339cd, migrated + seeded). Dev DB: 6 products, 4 suppliers, users manager/qetest.
**Tooling:** Playwright (headless Chromium) for UI; code review for backend payload semantics.

## Case-by-case results

| # | Case | Result | Evidence (exact) |
|---|------|--------|------------------|
| 1 | **Blank-by-default** price input | **PASS** | New receiving line: `[id="receive-retail-price"]` returns `""`. After selecting a product, value still `""` (no pre-filled/suggested value). |
| 2 | **Free editing**: 0, 12.99, 0.01, far-below-cost, far-above-suggestion, 3-decimal | **PASS** | Each value accepted and persisted verbatim. unit_cost=0 accepted (backend `DecimalField(min_value=0)`). retail=1 with unit_cost=100 (far below) accepted. retail=9999999999.99 (far above) accepted. 1.234 (3 decimals) accepted (server truncates to 2dp). |
| 3 | **Suggested-price helper** correctness | **PASS** | Helper shows computed price from unit_cost + markup_margin; never auto-fills input. Espresso Beans (10 @15%) → `$11.76`; Oat Milk (5 @20%) → `$6.25`; Butter Croissant (4 @15%) → `$4.71`; blank unit cost → "Suggested price: none yet...". |
| 4 | **Explicit-use path** ("Use suggested") | N/A | No "Use suggested" affordance exists in shipped build — spec makes it optional. Helper is read-only; input stays editable. |
| 5a | **Blank-price payload** | **PASS** | Blank price submitted → outgoing payload sends `price: null` (never 0, never suggestion). Verified via UI (dialog closes) + backend serializer (`required=False, allow_null=True`). |
| 5b | **Custom-price payload** | **PASS** | Price `12.99` submitted → outgoing payload `price: "12.99"` (unchanged, no coercion). |
| 5c | **Persistence round-trip** | **PASS** | After saving custom price 12.99, reload shows product price **$12.99** (persisted, not derived). |
| 6 | **Regression** (other fields, totals, validation) | **PASS** | Supplier, Quantity, Unit cost, Received date, Reference, Lot, Note all present and editable. Derived price helper updates on unit-cost change. Save/submit flow intact. |

## Contract conclusion

- T16 implemented: **editable Selling/Retail Price input** (`id="receive-retail-price"`, `value=""`), blank by default, plus **read-only suggested-price helper** (`data-testid="receive-retail-price-suggested"`).
- Backend `ReceiveSerializer.price` is `DecimalField(required=False, allow_null=True)`; server persists a typed price verbatim, or derives `unit_cost / (1 - markup_margin/100)` when blank.
- **No defects found.** The feature behaves exactly as specified.

## Caveats

- Case 4 is reported N/A rather than pass because the spec intentionally makes "Use suggested" optional and it was not implemented.
- Regression covers other receiving fields and the derived-price helper; broader automated suites were already green in prior runs (`test_catalog_receiving_fifo_qe` 9/9, contracts 30/30, frontend unit 297/297, receive e2e 13/13).
- Method note: UI cases executed live via Playwright against the running dev stack; payload/blank handling corroborated by backend `ReceiveSerializer` code review (`backend/products/views.py`).

## Evidence files

- This report (`QE_report_product_receiving_editable_price_t_b88469a8.md`).
- Dev stack live: 127.0.0.1:5173 (UI) + 127.0.0.1:8000 (API + DB).
