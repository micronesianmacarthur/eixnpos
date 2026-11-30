# Requirements Summary — Suggested Price UI Display (T10)

> **Superseded by T15.** The Suggested price helper and the Retail price, Cost
> and Supplier inputs were removed from the product form. Retail price is now
> derived at receive time from the received unit cost and the product's margin.
> The requirements below are kept as the historical record for T10; see
> [Requirements Summary — Catalog/Receiving/FIFO](requirements-summary-catalog-receiving-fifo.md)
> and [Pricing settings and derived retail price](pricing-settings.md) for the
> current behavior.

**Decision (one line).** The calculated `suggested_price` is rendered as **read-only helper text directly beneath the Retail price input**, linked to it with `aria-describedby`, so it is visible during data entry, is excluded from the keyboard focus order, and never becomes a separately tabbed form field.

**Task:** t_b2865ba1 — T10 Requirements Summary: Suggested Price UI Display
**Status:** requirements captured; implementation and review complete (see parent verdicts in the task thread).
**Baseline:** integration/pos-v1 @ 8a9b914. The helper-text UI shipped on `wt/t_1b7faa05 @ 039ba9d` (merged T7 implementation + test fix; round-1 artifact review approved).

**Grades.** `[sourced]` = observed in the repo at the baseline; `[inferred]` = a reasoned consequence of the code; `[assumed]` = a decision this summary makes for implementers. A requirement statement is prescriptive even when it has no grade.

**Relevant baseline facts**

- The product form has **no live margin control**; the margin is configured once in Settings (Pricing tab) and read on form load. `[sourced]` (`frontend/src/ProductPage.tsx` + docs/pricing-settings.md)
- The configured default target margin defaults to **15**; a fresh store seeds it via migration. `[sourced]`
- Gross margin is computed on the **selling price**, not as markup on cost: a 15% gross margin on a 100.00 cost yields 117.65. `[sourced]`
- The product form previously rendered a read-only `Suggested price` input beside Cost; that field is **removed** by this requirement. `[sourced]` before change; `[inferred]` after

---

## 1. Core functionality

### 1.1 UI contract

**R-T10.1 — Placement.** The suggested price MUST be rendered as helper text immediately beneath the **Retail price** input, inside the same `<label>` block (`.mm-field`, column flex, gap 6px). It MUST NOT be a separate field or be placed beside Cost. `[sourced]` (DOM inspected; desktop + mobile snapshots visually checked, no overlap)

**R-T10.2 — Read-only helper text.** The suggested price MUST be displayed as text, never as an `<input>`, `<textarea>`, or any editable control. It MUST NOT receive keyboard focus and MUST NOT be part of the form's tab order. `[sourced]`

**R-T10.3 — No separate input.** Any prior read-only `Suggested price` input (id `suggested-price-hint` and its label) MUST be removed. A repo-wide grep for that id MUST find only negative test assertions. `[verified]`

**R-T10.4 — Derivation.** The helper text MUST be derived during render from `form.cost` and the configured `targetMarginPercent`, so it follows cost typing exactly (editing cost updates it in place). `[sourced]`

**R-T10.5 — Calculation.** The suggested price MUST use gross-margin pricing: `suggested_price = unit_cost / (1 - margin_percent / 100)`, rounded to cents. `[sourced]`

**R-T10.6 — aria-describedby.** The Retail price input MUST carry `aria-describedby="retail-price-suggested"`, and the helper text MUST carry `id="retail-price-suggested"`. `[sourced]`

**R-T10.7 — Empty state.** Until a cost is entered, the helper text MUST read `"Suggested price: none yet — enter a cost to see the 15% gross-margin price"`. `[sourced]`

**R-T10.8 — Initial 0.00 (documented, not a defect).** With an initial cost of `0.00`, the text MUST read `"Suggested price: 0.00 (15% gross margin)"` until the cost is cleared. This matches documented behavior. `[sourced]`

**R-T10.9 — Not saved.** The suggested price MUST NOT be part of form state, and MUST NOT appear in the saved product payload (no `suggested_price` field is written). `[sourced]`

**R-T10.10 — Margin source.** The margin comes from Settings (`default_target_margin_percent`); edits to it are manager/admin-only. Cashiers see the helper text but do not open Settings. `[sourced]`

---

## 2. Acceptance evidence (verified)

- **vitest:** 276/276 passed across 20 files (focused unit tests: 13/13 in the two suggested-price files).
- **Playwright:** 13/13 passed (`product.spec.ts` + `pricing-flow-qe.spec.ts`), isolated spec copies against an own build.
- **Lint:** oxlint 0 errors; only pre-existing warnings.
- **Build:** `tsc -b` and `vite build` succeeded.
- **Review:** round-1 artifact-lens review APPROVED at `wt/t_1b7faa05 @ 039ba9d` (cold read + independent re-execution; implementation files untouched, tree clean).
- **DOM contract (cold read + grep at 039ba9d):** `aria-describedby="retail-price-suggested"` on the Retail price input; `<span id="retail-price-suggested" class="mm-hint">` immediately after it; old `suggested-price-hint` input removed (repo-wide grep finds only negative test assertions).

## 3. Computed values (regression anchors)

| unit_cost | margin | calculation | suggested_price |
|---|---|---|---|
| 100.00 | 15% | 100 / 0.85 | 117.65 |
| 200.00 | 15% | 200 / 0.85 | 235.29 |
| 100.00 | 20% | 100 / 0.80 | 125.00 |
| 9.25 | 20% | 9.25 / 0.80 | 11.56 |

## 4. Out of scope (by design)

- Live margin editing on the product form (margin updates only on form load).
- Persisting or exposing `suggested_price` anywhere (settings, API payload, or future product fields).
- A markup-based (rather than gross-margin) formula.
- Feature flags, tiers, or gated rollout for this feature.
