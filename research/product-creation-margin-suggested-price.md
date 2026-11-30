# Product Creation form, Settings margin, and suggested-price logic — data map

**Decision this research serves.** Where the suggested-price hint on the New/Edit
Product form gets its margin, and how a change to that wiring would slot in
without breaking the current behavior.

**Scope.** No production changes. Observations are `[sourced]` (readline) or
`[inferred]` (reasoned from code). The suggested-price feature is **already fully
implemented and documented** (`docs/pricing-settings.md`,
`docs/requirements-summary-suggested-price-ui-display.md`, `CHANGELOG.md`);
this note maps the exact integration points for anyone extending it.

---

## One-sentence summary

The product form derives an advisory "Suggested price" hint at render time from
`form.cost` and the **store-wide** target margin (Settings → Pricing, default
**15%), fetched async via `GET /api/settings/pricing/`**, using the gross-margin
formula `cost / (1 - margin/100)` rounded to 2 dp; the per-product
`markup_margin` field (default 10%) on the Product record is **not** involved in
the suggestion.

## Files

| Concern | File |
|---|---|
| Product create/edit page (UI orchestration, form state, settings fetch) | `frontend/src/ProductPage.tsx` |
| Suggested-price calculation (pure helpers) | `frontend/src/suggestedPrice.ts` |
| Pricing-settings parsing/formatting (shared with Settings tab) | `frontend/src/pricingSettings.ts` |
| Settings → Pricing tab UI | `frontend/src/SettingsPage.tsx` |
| Routes (`inventory/new`, `inventory/product/:id`) | `frontend/src/AppRouter.tsx` |
| Settings API view (`GET/PATCH/PUT /api/settings/pricing/`) | `backend/business/views.py` (`pricing_settings_view`) |
| Margin service (validation + `AppSetting` access) | `backend/business/services.py` |
| `AppSetting` model (key/value store) | `backend/business/models.py` |
| Margin key seed (fresh-install `15`) | `backend/business/migrations/0004_appsetting.py` |
| Settings routing | `backend/business/settings_urls.py`, `backend/config/urls.py` |
| Product model + serializer (stores `markup_margin`) | `backend/products/models.py`, `backend/products/views.py` (`ProductSerializer`) |

Tests: `frontend/tests/product.spec.ts` (playwright, suggested-price cases),
`frontend/tests/unit/suggestedPrice.test.ts`, `productSuggestedPrice.test.tsx`,
`productSuggestedPriceHelper.test.tsx`, `pricingSettings.test.ts`,
`pricingQe.test.ts`; backend `backend/business/test_pricing_settings.py`,
`backend/business/test_pricing_settings_qe.py`.

---

## Data flow

### 1. Settings persistence (backend) `[sourced]`

- `AppSetting` is a flat key/value table (`key` unique, `value` TextField).
- The margin lives under key `default_target_margin_percent`
  (`backend/business/services.py:13`). Migration `0004_appsetting.py` seeds it to
  `'15'` on fresh installs.
- `get_default_target_margin_percent()` (`services.py:70`) reads the row, runs it
  through `normalize_target_margin_percent()`, and **falls back to `Decimal('15')`
  on a missing or corrupt row**. Bounds validated: `0 <= x <= 100`, at most 2
  fraction digits; NaN/Inf/week text rejected as unusable.
- `pricing_settings_view` (`business/views.py:44`) exposes `GET/PATCH/PUT
  /api/settings/pricing/`. GET returns `{"default_target_margin_percent": <number>}`
  (rendered as int when whole, e.g. `15`, not `"15.00"`). GET is open to any
  authenticated user (cashiers need the margin); writing is manager/admin-only.

### 2. Settings → form, async load (frontend) `[sourced]`

- `ProductPage` holds `targetMarginPercent` state seeded to
  `DEFAULT_TARGET_MARGIN_PERCENT = 15` (`ProductPage.tsx:163-165`).
- `loadPricingSettings()` (`ProductPage.tsx:167-181`) calls
  `apiFetch('/api/settings/pricing/')`, runs the response through
  `resolveTargetMarginPercent()` (`suggestedPrice.ts:34`), and sets state. On
  fetch error (endpoint predates backend, network, auth) it **keeps 15** and does
  not block the form — the setting is advisory.
- Loaded in the mount `useEffect` via `Promise.all` alongside suppliers,
  categories, and (edit mode) the product itself (`ProductPage.tsx:256-263`).
  Load is **non-blocking**: the form renders immediately; the suggestion uses 15%
  until the fetch resolves, then re-derives on the margin change. There is no
  loading gate specific to margin.

### 3. Suggested-price derivation `[sourced]`

- `const suggestedPrice = computeSuggestedPrice(form.cost, targetMarginPercent)`
  is computed **on every render** (`ProductPage.tsx:495`), so typing cost, or a
  margin arriving from the settings fetch, updates the hint in place.
- `computeSuggestedPrice(unitCost, marginPercent)` (`suggestedPrice.ts:68`):
  empty/non-numeric/negative cost → `''` (nothing to show); otherwise
  `cost / (1 - margin/100)`, rounded half-away-from-zero to 2 dp, returned as a
  fixed 2-dec static string (e.g. `"117.65"`).
- `resolveTargetMarginPercent(raw)` accepts number or numeric-string; any
  missing/blank/non-numeric/NaN/negative/**>=100** → falls back to 15. A 100%
  margin is rejected because it means division by zero, though the settings API
  *accepts* storing 100.
- The hint is rendered under the Retail price input, `aria-describedby`
  `retail-price-suggested` (`ProductPage.tsx:622-626`): either
  `Suggested price: <n> (<margin>% gross margin)` or the
  "none yet — enter a cost…" message. It is **read-only helper text**, not an
  input, and is never written back into `form.price`.

### 4. Form init / submit `[sourced]`

- Create mode: `EMPTY_FORM` (`ProductPage.tsx:83-98`) with `price: '0.00'`,
  `cost: '0.00'`, `markup_margin: '10'`. Edit mode: `loadProduct()`
  (`:213-238`) fills from the GET payload, `markup_margin: product.markup_margin
  || '10'`.
- Submit builds the payload and sends `price`, `cost`, `markup_margin` to
  `POST/PATCH /api/products/`/`/api/products/{id}/` (`ProductPage.tsx:407-424`).
  The **suggested price is never submitted** — the user's typed Retail price is
  authoritative. On create with `initial_stock > 0`, a `POST receive/` with
  `unit_cost: payload.cost` records the opening stock
  (`ProductPage.tsx:438-448`).

---

## Edge cases (analyzed against current code)

| Case | Current behavior |
|---|---|
| Margin row missing / corrupt / unparseable (hand-edited DB) | Backend falls back to 15 (`services.py:78-85`); frontend resolver also falls back to 15. `[sourced]` |
| Backend endpoint unavailable / fetch fails | Frontend keeps 15, form still works (`ProductPage.tsx:175-180`). `[sourced]` |
| Margin = 0 | Division by `1` → suggested = cost. Valid, shown as `0% gross margin`. `[sourced]` |
| Margin = 100 | Storable in Settings, but **rejected by `resolveTargetMarginPercent` → falls back to 15** to avoid div-by-zero (`suggestedPrice.ts:44-46`). `[sourced]` |
| Negative / >100 / NaN / Inf margin | Falls back to 15. `[sourced]` |
| Empty string cost (`''`, blank) | `computeSuggestedPrice` returns `''` → "none yet" hint, not `0.00`. `[sourced]` |
| Zero cost `'0'` | `price = 0 / (1-m)` → `"0.00"` shown. `[sourced]` |
| Cost typed and then edited | Re-derived each render (`suggestedPrice.ts:495`). `[sourced]` |
| Currency rounding | Hardcoded 2 dp; `ROUNDING_EPSILON = 1e-9` guards `1.265*100===126.499…` half-down (`suggestedPrice.ts:22,54-58`). No currency config — minor unit assumed 2 dp. `[sourced]` |
| Margin arrives between typing and fetch resolves | Suggestion jumps from 15%-based to configured-margin-based once state updates; form field value untouched. `[sourced]` |
| User override | Retail price is an independent input; the hint is advisory and never overwrites it. No "apply suggested" affordance exists. `[sourced]` |
| Per-product `markup_margin` | Stored/sent but **not used** in the suggestion. It's a separate DecimalField (`models.py:26`, default 10). Potential confusion/duplication — see below. `[sourced]` |
| Margin > 2 fraction digits / out of range in Settings UI | Blocked client-side by `parseTargetMarginPercent` (`pricingSettings.ts:42`) and server-side by `normalize_target_margin_percent`. `[sourced]` |

---

## Integration points

- **To change the default margin's source** (e.g. per-category or per-product
  margin for the hint): the only coupling is `targetMarginPercent` state fed by
  `loadPricingSettings` (`ProductPage.tsx:163-181`) into
  `computeSuggestedPrice(form.cost, targetMarginPercent)`. Swapping the margin
  input means changing that one state source; the formula and hint rendering stay.
- **To make multi-currency / configurable rounding**: `roundToCents` and the
  `toFixed(2)` in `suggestedPrice.ts` hardcode 2 dp. Currency/rounding config does
  not exist in this codebase.
- **Observable distinction**: Settings margin (15%, gross margin, store-wide)
  vs `Product.markup_margin` (10%, per-product). Both are `%` fields but mean
  different things and the Product is what ships on create. A future feature that
  computes actual margin from `price`/`cost` would use `markup_margin`, while the
  hint uses the global target — worth naming explicitly so they aren't confused.
- **Routing:** create/edit share `ProductPage`; only create shows `initial_stock`.
  Auth gate: the Product page renders for all roles; Settings write is
  manager/admin-only but the margin read is open so cashiers get the hint.

---

## Recommended implementation approach (if extending)

1. **Keep the adapter pattern already in place.** Leave `computeSuggestedPrice` /
   `resolveTargetMarginPercent` pure and fully unit-tested; any new margin source
   should be resolved to a single number before calling them, rather than adding
   branching inside the helper.
2. **If per-product margin should drive the hint**: thread `form.markup_margin`
   into `computeSuggestedPrice(form.cost, markupMargin)` and load it from the
   product in edit mode instead of the global default — but note this changes
   existing behavior/tests (`product.spec.ts:606-655` expect the **global**
   margin and the fallback-to-15 cases).
3. **If a user should "apply" the suggestion**: add an explicit action that sets
   `form.price` from `suggestedPrice`; keep the passive hint as-is so typing
   stays authoritative. Currently no such affordance exists.
4. **For rounding/currency**: parameterize the minor-unit places instead of the
   hardcoded `2`, or route through a currency config — none exists today.
5. **Validate the invariant before shipping any change** that makes 100% or 0%
   margins reach the hint with a nonzero cost: the 100 → div-by-zero guard in
   `resolveTargetMarginPercent` is the only thing standing between a pathological
   margin and an `Infinity` render; preserve it.

## Open questions
- Should the hint ever surface the per-product `markup_margin` (a second source
  of truth) instead of the store-wide target? Product owners to confirm intent.
- Is the hardcoded 2-dp minor unit ever going to be configurable? If yes, this is
  the one place that needs currency awareness.
