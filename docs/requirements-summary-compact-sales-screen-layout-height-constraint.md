# Requirements Summary — Compact Sales Screen Layout & Height Constraint (T11)

**Decision (one line).** On the two-column layout the sales page is pinned to the viewport, both the Product Lookup and Cart panels are stretched to one grid row, both panels scroll internally, and the Product Lookup grid is capped at the Cart panel's height so it can never expand past it; on viewports at or below 900px the flow stays stacked with the lookup list capped just below the cart's compact minimum height.

**Task:** t_b9889bef — T11 Requirements Summary: Compact Sales Screen Layout & Height Constraint
**Status:** requirements captured; implementation and review complete (see parent verdicts in the task thread).
**Baseline:** `wt/t_b9889bef @ a8c7127`. The compact layout shipped on `wt/t_a3bd0d07 @ 78a5c85` (merged `273c44e` — compact checkout layout capped to the cart height — plus `tests/sales-layout.spec.ts` and a sales tender assertion fix) and was verified (`t_6bb53806`) and approved (`t_cb662eed`) across the parent union.

**Grades.** `[sourced]` = observed in the repo at the baseline above; `[inferred]` = a reasoned consequence of the code; `[assumed]` = a decision this summary makes for implementers. A requirement statement is prescriptive even when it has no grade.

**Relevant baseline facts**
- The sales screen has a two-column checkout workspace: Product Lookup (left) and Cart (right), handled by `.sales-layout`. `[sourced]`
- The Cart panel holds the scrollable cart lines plus the payment controls; on the old layout the cart lines were capped by `max-height: 40vh` while the lookup grid could grow past them. `[sourced]`
- Two-column checkout on wide viewports formerly caused vertical document scrolling during checkout. `[sourced]`

---

## 1. Core functionality

### 1.1 Two-column layout on desktop/tablet-landscape (≥901px)

**R2-1.1 — Page pinned to the viewport.** `.sales-page` MUST be pinned to the viewport height with `height: calc(100dvh - var(--mm-header-height) - 2 * var(--mm-page-padding))` (and `min-height: 30rem` as a fallback), so the checkout workspace never grows past the viewport. `[sourced]`

**R2-1.2 — Single stretched grid row.** On the two-column layout `.sales-layout` MUST render as one stretchable grid row (`grid-template-rows: minmax(0, 1fr)` + `align-items: stretch`), so the Product Lookup and Cart panels are structurally equal height. `[sourced]`

**R2-1.3 — Panels contract to the row.** Both `.products-panel` and `.cart-panel` MUST be constrained with `min-height: 0` so their children can overflow the row rather than expanding it. `[sourced]`

### 1.2 Height constraint (Product Lookup ≤ Cart)

**R2-2.1 — Product Lookup capped at Cart height.** On the two-column layout the Product Lookup panel MUST be structurally equal height to the Cart panel (both stretch to the same grid row), so the lookup can never grow taller than the cart. `[sourced]`

**R2-2.2 — Cart panel scrolls internally.** The Cart panel MUST overflow internally (`overflow-y: auto` on `.cart-panel`, `max-height: none` on `.cart-lines` for the two-column mode) when its content exceeds the shared row height, rather than growing beyond the row. `[sourced]`

**R2-2.3 — Product Lookup scrolls internally.** The Product Lookup grid MUST scroll internally (`overflow-y: auto` on `.product-grid`) so its scroll does not escape the panel. `[sourced]`

### 1.3 Narrow screens (≤900px, stacked flow)

**R2-3.1 — Stacked single column.** At ≤900px the layout MUST switch to a single stacked column (`grid-template-columns: minmax(0, 1fr)`), keeping the previous document-flow behaviour. `[sourced]`

**R2-3.2 — Lookup capped below the cart's minimum.** In the stacked flow the Product Lookup grid MUST be capped at `max-height: calc(var(--sales-cart-min-height) - 5.5rem)` so it stays below the cart's compact minimum height. `[sourced]`

**R2-3.3 — Cart minimum height.** The Cart panel MUST keep a compact minimum height (`min-height: var(--sales-cart-min-height)`, i.e. 32rem) so the "lookup ≤ cart" invariant holds even when the cart is nearly empty. `[sourced]`

### 1.4 No vertical page scroll during checkout

**R2-4.1 — Zero document scroll.** On the two-column layout the document MUST NOT scroll during checkout; the page is viewport-pinned and each panel owns its overflow. `[sourced]`

**R2-4.2 — Complete sale stays visible.** On completion the "Complete sale" control stays visible in the viewport (the action bar is sticky with scroll-padding-bottom). `[sourced]`

### 1.5 Compactness

**R2-5.1 — Compact spacing.** Panels use 16px padding, controls a 36px minimum height, product cards are compact, and gaps are tightened so a 1366×768 laptop shows the full checkout workspace. `[sourced]`

**R2-5.2 — No orphaned search row.** The product search sits pinned above the lookup grid, which flexes to fill the lookup panel; the search input itself is not part of the scrollable area. `[inferred]`

---

## 2. Acceptance evidence (verified)

All on parent union `wt/t_a3bd0d07 @ 78a5c85` (`t_6bb53806` + `t_cb662eed`), Chromium, preview server @ 127.0.0.1:4173:

- `tests/sales-layout.spec.ts` — 3/3 passed (compact-layout invariants)
- `tests/sales.spec.ts` — 7/7 passed (incl. cash tender + receipt + snapshots)
- `tests/qe-sales-layout-matrix.spec.ts` — 27/27 passed (4 viewports × cart 0/3/20 × products 5/40 + search/add/remove regressions)
- `tsc` — 289/289 passed across 22 files
- `oxlint` — clean (pre-existing-only warnings)
- `tsc_build_via_webserver` — passed
- `firefox_focus_regression` — 1/1 passed
- 13/13 shipped sales/pricing specs — passed
- Reviewer probe suite — 9/9 passed (55 cart controls × 9 viewport/payment cases, 0 occluded)

Measured heights (evidence probe): lookup == cart exactly at 1920×1080 (898.0px) and at 1366×768 / 1024×768 (572.2px); `docOverflow` 0 at all three desktop widths. Tablet stacked 820×1180: lookup 502.0px ≤ cart 737.9px (document scrolls 272px — the stacked flow is documented as intentionally unchanged by the parent; not a regression).

---

## 3. Computed values (regression anchors)

| Viewport | Lookup height | Cart height | Document scroll |
|---|---|---|---|
| 1920×1080 (2-col) | 898.0px | 898.0px (==) | 0 |
| 1366×768 (2-col) | 572.2px | 572.2px (==) | 0 |
| 1024×768 (2-col) | 572.2px | 572.2px (==) | 0 |
| 820×1180 (stacked) | 502.0px | 737.9px (≤) | 272px (by design) |

---

## 4. Out of scope (by design)

- Vertical document scroll at ≤900px in the stacked flow (unchanged responsive behaviour — parent caveat).
- Cart-list internal scrollbar rendered as an unstyled overlay scrollbar (pre-existing cosmetic gap, tracked separately).
- Sticky action bar overlaying content during manual scrolling; only focus-driven scrolling is corrected (t_cb662eed non-blocking note).
- Any behaviour that makes the Product Lookup larger than the Cart on the two-column layout (this is the feature of this summary).

---

## 5. Open questions

None blocking. Minor, non-blocking notes only: the stub comment in `frontend/src/SalesPage.css` anticipates a "`height: 100dvh` override" after `1dvh` lands in Chromium (currently `100vh` is used alongside it); and `scroll-padding-bottom` assumes a one-line action bar (~58.4px measured).

---
