# ADR 0037 — The close report is one combined document with tax, drawer outcome and a category summary; the accountant's file goes to version 3

- **Status:** Accepted
- **Date:** 2026-12-25
- **Deciders:** Product owner, Engineering
- **Related:** [`0008-close-report-pdf.md`](0008-close-report-pdf.md), [`0035-close-report-written-as-json-for-the-accountant.md`](0035-close-report-written-as-json-for-the-accountant.md), [`0036-close-report-carries-no-denomination-sheet.md`](0036-close-report-carries-no-denomination-sheet.md), [`../prd/close.md`](../prd/close.md) §5–§6, [`../spec/close.md`](../spec/close.md) §1, §4–§5, [`../spec/sales.md`](../spec/sales.md) §1, design mockups `../design/close_report.pdf`, `../design/cash_drawer.pdf`, `../design/close_report_refined.pdf`

## Context

Two RetailEdge template documents were added under `docs/design/`: a two-page **closing report**
(sales summary, payment-method drawer summary with counts and averages, department summary) and a
one-page **cash drawer calculator** (a count grid, a removal grid, four drawer totals and a clerk
signature block). Both were compared with our close report — one A4 page rendered from
`CloseRecord`, plus the accountant's JSON v2 (ADR 0035, ADR 0036).

RetailEdge's closing report is a takings summary: it never compares the drawer with an expected
figure. Our report's reconciliation (blind count, expected cash, over/short with a reason) is the
part theirs lacks and stays. What theirs has that ours does not, and that the owner wants:

- the drawer outcome as four figures — start cash (our opening float), counted total, **cash
  removed** and **kept float** — two of which (removed, kept) our report never printed though the
  record already holds them;
- the session's activity counts (sales, voided sales, returns) and average sale;
- the tax and discount figures an accountant posts from: **sales tax included** in our
  tax-inclusive prices and **discounts extended**, with revenue split into gross takings and
  **net revenue**, so gross profit is measured on revenue that excludes tax;
- **category totals** (their "department summary"): units, net sales, cost of goods sold, gross
  profit and margin per product category.

The owner settled the shape in conversation, against a dummy-data mockup
(`docs/design/close_report_refined.pdf`):

- **one file**: the combined report stays a single PDF, up to three pages;
- **trimmed to the accountant's use**: nothing the accountant's agent will not read goes into the
  JSON; the paper may carry a little more for the owner;
- **no count/removal grid**: the accountant needs the monetary totals and the reconciliation, not
  per-denomination quantities; the grid stays on the close screen (ADR 0036 stands);
- **no sign-off block**: deferred to a future version if the need arises;
- **category summary in**;
- **no human accountant** for the foreseeable future: the PDF is the owner's copy, the JSON the
  machine's, and the reconciliation stays ours.

## Decision

1. **The close report is one combined PDF, at most three pages.** Page 1 is the management page:
   masthead and meta rows; the activity strip (sales, voided sales, returns, average sale); takings
   by method with a count column; the costs section (revenue — takings, tax inclusive — less sales
   tax included, net revenue, discounts extended, cost of goods sold, gross profit, gross margin);
   the cash walk with its difference box and reason; and the drawer outcome boxes (cash removed and
   kept float). Page 2 is the **category summary**: category, units, net sales, % of sales, cost of
   goods sold, gross profit, margin, with a total row. The category table may continue onto page 3
   and a long reason may run over; nothing else moves a section. **No denomination grid** (ADR 0036
   stands) and **no sign-off lines**; there is no separate cash count worksheet.
2. **The new figures are frozen into the close record at commit** (close spec §1, §4 step 5), because
   the report renders from the record alone (decision K3): `sales_count`, `void_count`,
   `return_count`, `tax_included`, `discount_total` and `categories` (an ordered JSON list of
   `{name, units, net_sales, cogs, gross_profit}`). All are `NULL` on a record written before this
   decision, exactly as `cogs` is (ADR 0035): the report omits the rows and the page it cannot draw,
   and the record still regenerates what it printed.
3. **The accounting definitions.**
   - **Revenue** is unchanged: the takings rows' net — tax-inclusive, because retail prices include
     tax.
   - **Sales tax included** is the tax extracted from the session's net takings: the tax on the
     session's sale lines less the tax on its reversal lines, each at the line's stored
     `tax_rate_applied` and the sale's own per-line extraction rule
     (`round_half_up(amount × rate / (100 + rate))`, half-up to 2dp). A void nets to zero — its
     sale's tax and its reversal's tax cancel.
   - **Net revenue** is `revenue − sales tax included`.
   - **Discounts extended** is the sum of `Sale.discount_total` over the session's non-voided sales.
     It is informational: a return is refunded at the discounted price, so a discount is not added
     back.
   - **Gross profit** is `net revenue − cost of goods sold`; ADR 0035 clause 1's
     `revenue − cogs` is amended accordingly.
   - **Gross margin** is `gross profit / net revenue` as a percentage rounded half-up to 1dp, and
     `0.0%` when net revenue is zero. **Average sale** is `revenue / sales_count`, half-up to 2dp,
     and `$0.00` when the session sold nothing.
4. **The category summary.** A sale line's category is the category of the product it sold, read at
   close and frozen by name on the record; a product with no category is filed under
   **`Uncategorised`**. Per category: units (3dp, trailing zeros trimmed on paper), net sales
   (tax-exclusive, after discount), cost of goods sold and gross profit, all **net of voids and
   returns** — the sums over the session's sale lines less the sums over its reversal lines, so a
   voided sale nets to zero in its own category. Rows sort by net sales descending, then name.
   Net sales is exact at 2dp; **COGS is the one figure that rounds, and the category is its
   rounding boundary**: each category's exact `qty × unit_cost` sum is quantized once half-up to
   2dp, and the record's `cogs` is the sum of those rounded category figures, so page 2's rows add
   up to page 1's total to the cent (this supersedes the whole-session rounding boundary of
   close spec §8 K7). A return line's money is the telescoping pro-rata difference the sales spec
   already defines (decision S9); it is recomputed from the immutable sale and reversal lines, so
   **no sales table gains a column**.
5. **Two owner functions serve the commit.** `sales.services.reporting.session_breakdown(session)`
   answers one DTO per session — counts, `tax_included`, `discount_total`, and the sorted
   `CategoryTotal` rows — and `session_cogs(session)` is redefined as the sum of its rounded
   category COGS. The category labels come from a new `inventory.services.category_names(product_ids)`
   read. Both edges are added to the coupling table (README §2.1).
6. **The accountant's file becomes version 3 and is trimmed to what the accountant's agent uses.**
   It adds `sales_tax_included`, `net_revenue`, `discounts_extended`, `gross_margin_percent`,
   `kept_float`, `cash_removed` and `categories` (`name`, `net_sales`, `cogs`, `gross_profit` — no
   units); `gross_profit` changes meaning to `net revenue − cogs`, which is what bumps the contract
   from 2 to 3. It does **not** carry the activity counts, the average sale, the per-method tender
   count or category units — the owner's "trim to what the accountant will use". Nothing version 2
   carried is dropped. A record written before the new columns keep the version-2 document; a record
   with `cogs` `NULL` still writes no file and records `FAILED` (ADR 0035 clause 6).
7. **Old records stay readable.** A record from before this decision prints page 1 as it was
   written — revenue, cost of goods sold and gross profit without sales tax, net revenue,
   discounts or margin, no activity strip, no category page; the drawer outcome boxes print on old
   records too, because `counted_total` and `kept_float` were always on the record — and still
   writes its version-2 JSON when retried. No historical record is rewritten.

## Consequences

- One additive migration on `CloseRecord` (five scalar nullable columns plus a nullable JSON
  column); none on `sales` or `inventory` — the reversal value is a read, not a stored fact.
- The close transaction makes one more `sales.services.reporting` call and one `inventory`
  category-name read through declared edges; the coupling table gains `session_breakdown` and
  `category_names`.
- The PDF template gains two conditional blocks (activity strip, category page) and one reworked
  costs section; the screen summary is unchanged — the sheet stays where the count was made.
- The accountant's contract is `version: 3`; files already written under version 1 or 2 keep their
  shape and are never rewritten. A record from the version-2 era produced by a retry is still
  version 2, so the agent reads `version` to know which keys exist.
- The printed page count stays within the three-page ceiling the owner set; a normal session is two
  pages.
- Shapes not taken: a **separate signed cash count worksheet** (the RetailEdge cash_drawer.pdf
  shape) — deferred until a need arises, with the grid and signature block in it; putting the
  **denomination grid** on the report or in the JSON (the accountant reads totals); a **separate
  category report** (the owner asked for one file); keeping **tax-inclusive gross profit** (the
  accountant needs tax split out); **activity counts, average sale, per-method tender counts and
  category units in the JSON** (trimmed to the agent's use); a **sales schema change** to carry the
  returned value per reversal line (recomputing the S9 telescoping rule from immutable rows is
  exact and needs no migration).
