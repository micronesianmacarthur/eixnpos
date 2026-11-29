# Test Report: Product Lookup height constraint & compact sales layout

- Task: t_6bb53806 (verification of t_a3bd0d07 @ 78a5c85)
- Environment: branch wt/t_6bb53806 (fast-forward merge of wt/t_a3bd0d07 into base a8c7127), Chromium (Playwright), preview server @ 127.0.0.1:4173
- Date: 2026-11-30
- Verdict: **PASS** — ship. All 37 automated checks green; no product defects found.

## 1. Parent's own specs (regression gate)

| Spec | Result |
|---|---|
| `tests/sales-layout.spec.ts` | 3/3 pass |
| `tests/sales.spec.ts` | 7/7 pass (incl. cash tender, receipt, snapshots) |

## 2. Scenario matrix (`tests/qe-sales-layout-matrix.spec.ts`) — 27/27 pass

Viewports × cart volume (0/3/20) × product-lookup volume (5/40) = 24 matrix scenarios, each asserting:

- Product Lookup panel height ≤ Cart panel height (+0.5px tolerance)
- No vertical document overflow at widths ≥1024px (1920×1080, 1366×768, 1024×768)
- Complete sale visible in two-column mode (>900px)
- With 40 products the product grid owns its overflow internally; with 20 cart lines the cart list does

| Viewport | Scenarios | Result |
|---|---|---|
| desktop 1920×1080 | cart 0/3/20 × products 5/40 | 6/6 pass |
| desktop 1366×768 | cart 0/3/20 × products 5/40 | 6/6 pass |
| small laptop 1024×768 | cart 0/3/20 × products 5/40 | 6/6 pass |
| tablet 820×1180 (stacked ≤900px mode) | cart 0/3/20 × products 5/40 | 6/6 pass |

Measured heights (evidence script): lookup == cart exactly at 1920×1080 (898.0px) and 1366×768 / 1024×768 (572.2px), docOverflow 0 at all three. Tablet stacked mode: lookup 502.0 ≤ cart 737.9 (document scrolls 272px — the stacked flow is documented as intentionally unchanged by the parent; not a regression).

### Regression checks (in the same spec)
- Search filters (1 result for "Product 07"), clear restores 40, no-match shows "No products found." — pass
- Add 2 lines then remove 1 → cart updates correctly — pass
- Tablet stacked layout keeps lookup ≤ cart with 5 lines — pass

## 3. Evidence

- `report/evidence-desktop-1920x1080.png` (5 products, empty cart)
- `report/evidence-desktop-1366x768.png` (40 products, 20 cart lines)
- `report/evidence-small-laptop-1024x768.png` (40 products, 3 lines)
- `report/evidence-tablet-820x1180.png` (40 products, 5 lines)
- Visual review of 1366×768: two-column, equal panel heights, product list scrolls internally, Complete sale visible, no layout defects.

## 4. Reproduction

```
cd frontend
npm ci
npx playwright install chromium
./node_modules/.bin/playwright test tests/sales-layout.spec.ts tests/sales.spec.ts tests/qe-sales-layout-matrix.spec.ts
# evidence screenshots: node scripts-qe-evidence.cjs (needs preview server on :4173)
```

## 5. Notes / limitations

- One earlier run showed 4 failures in the matrix spec — those were a bug in my test (cart=20 requested with only 5 products in the mock), fixed by clamping; not an app defect.
- Parent's caveats confirmed unchanged: stacked ≤900px layout still scrolls the document by design; cart-list internal scrollbar unstyled; pre-existing failures elsewhere in the full suite are out of scope here (parent verified they reproduce on base).
