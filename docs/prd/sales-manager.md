# Sales Manager — Product Requirements Document

## Status

- **Status:** Draft for review
- **Date:** 2026-12-06
- **Owner:** Product / Engineering
- **Related:** [`../base.md`](../base.md), [`sales.md`](sales.md), [`customers.md`](customers.md), [`users.md`](users.md), [`../glossary.md`](../glossary.md), [`../spec/sales-manager.md`](../spec/sales-manager.md) (implementation spec)
- **ADRs:** [`../adr/0005-trading-session.md`](../adr/0005-trading-session.md), [`../adr/0006-single-sales-table-no-drafts.md`](../adr/0006-single-sales-table-no-drafts.md)
- **Back-office area:** Sales manager

## Purpose

Define the v1 Sales manager capability: the list of completed sales and returns, sale-number search, the filters, the sale detail view, receipt re-display, and the two entry points that hand a sale to the till — **Void** for a sale in the open session, **Return** for a sale in a posted session.

This document owns lookup, browsing, display and initiation. The rules of void and return, and the flows themselves, are owned by [`sales.md`](sales.md) §9 and §10; this PRD references them rather than restating them, and there is no past-sale search on the till.

## Problem

Without a sales manager the shop cannot:

- find a sale the customer is holding a receipt for;
- see what was sold last Tuesday, or by whom;
- tell a voided sale from a completed one, or a returned sale from one that came back only partly;
- re-display a receipt without re-ringing anything;
- start a void or a return, because the till has no way to reach a past sale.

## Goals

- One chronological list of sales and returns, newest first, usable on first opening.
- Sale-number lookup that works from a receipt in a customer's hand.
- Filters that answer the shop's real questions: what happened in a session, on a date, by cashier, by payment method, for a customer, with which status.
- A detail view that shows what was sold, what was paid, what came back, and who did it.
- Receipt re-display identical to what the customer saw.
- Void and Return as explicit actions on a selected sale, available exactly when the lifecycle allows them.

## Non-goals (v1)

- Printing, exporting (CSV/PDF), emailing or messaging a receipt.
- Editing a sale, a line, a tender or a reversal from this screen — it is read-only plus the two hand-offs.
- Analytics: trends, margins, best-sellers, per-product revenue reports.
- Bulk actions (multi-select void, mass export).
- Saved filter sets, column chooser, or custom date presets beyond the built-in ones.
- Voiding or correcting a return (deferred in [`sales.md`](sales.md)).
- Blind returns or sales that are not in the system.
- Multi-store selection; the app is single-shop.
- Cash-up and reconciliation screens (Close).

## Users and permissions

| Capability | Cashier | Manager | Admin |
| --- | --- | --- | --- |
| Open Sales manager and browse the list | Yes | Yes | Yes |
| Search by sale number, apply filters | Yes | Yes | Yes |
| Open a sale or return detail | Yes | Yes | Yes |
| Re-display a receipt | Yes | Yes | Yes |
| Initiate a Void (sale in the open session) | Yes | Yes | Yes |
| Initiate a Return (sale in a posted session) | No | Yes | Yes |

Notes:

- Cashier access is read-only plus Void: it is the same operator who may mis-ring at the counter and must be able to fix it without a manager.
- Return initiation is manager/admin only, matching the return rules in [`sales.md`](sales.md) §10; the acting manager is recorded as the approver.
- Nothing on this screen edits data. Every write happens in the sale screen, under its own confirmation and audit.

## Definitions

| Term | Meaning |
| --- | --- |
| **Row** | One line in the list: either a sale or a return document. |
| **Sale row** | A completed sale, badged `VOIDED` when voided and `RETURNED` / `PARTIALLY RETURNED` when reversal records exist. |
| **Return row** | A `RET-000123` reversal document, badged `RETURN`, linking to the sale it reverses. |
| **Returned badge** | Derived state computed from reversal records — never a stored field on the sale (see [`sales.md`](sales.md) §10.5). |
| **Footer totals** | Count, gross, return count and return total over the **whole filtered result set**, not the visible page. |
| **Session filter** | A filter on the trading session a sale belongs to, or the session a return was posted into. |

Terms already defined elsewhere are linked, not restated: **sale number**, **trading session**, **void**, **return**, **reversal record** — see [`../glossary.md`](../glossary.md) and [`sales.md`](sales.md) §Definitions.

## Functional requirements

### 1. The list

- Opening the screen lists **all sales and returns, newest first by sale number** (returns ordered by their own number within their session).
- No default filter is applied; filters narrow the set (they are not required to see anything).
- Columns:

| Column | Notes |
| --- | --- |
| Number | Sale number (`000123`) or return number (`RET-000045`), monospace. |
| Type | `SALE` / `RETURN` badge; a voided sale also carries `VOIDED`. |
| Date / time | Completion time for a sale; posting time for a return. |
| Session | `S-000012`, with an `OPEN` badge while that session is unposted. |
| Customer | Name, or "Walk-in". |
| Cashier | Operator who rang the sale, or who posted the return. |
| Payment | Methods used, as chips (`CASH`, `CARD`, `ON ACCOUNT`, `CHEQUE`); multi-method sales show each. |
| Total | Sale total, or the return's refunded amount as a negative. |
| State | `COMPLETED`, `VOIDED`, `PARTIALLY RETURNED`, `RETURNED`. |

- A row opens its detail (§2). A return row also links directly to its original sale.
- Default sort is newest first; sorting by date, total or customer is available by clicking the column header.
- Footer: `142 sales · $4,310.25 · 6 returns · −$210.00`, computed over the filtered set (§4).
- Empty state: "No sales yet in this session." when the filter is a session with none; "No sales match these filters." when filters exclude everything.

### 2. Detail

- **Sale detail** shows:
  - header: sale number, status and returned badge, completion time, session, cashier, customer;
  - lines: product, qty, unit price, line discount, line total, and **qty already returned** where any;
  - tender lines: method, amount, timestamp, cashier, change due;
  - reversals: every return against this sale (`RET-` number, date, amount, actor) and, when voided, the void record with its reason;
  - receipt re-display (§3);
  - action bar: **Void** when the sale's session is open, **Return** when it is posted, each disabled with its reason when unavailable.
- **Return detail** shows: return number, posting time and session, the original sale link, return lines with restock flags, refund lines with methods, reason, operator and approver.
- Both are read-only; there is no inline edit anywhere.

### 3. Receipt re-display

- Renders the receipt exactly as it was at completion: sale number, date/time, session reference, cashier, customer, itemised lines, subtotal, tax included, discounts, grand total, tender lines, change due.
- Title follows the original tendering: `RECEIPT` when fully paid, `INVOICE` when any part was on account, both available for a mixed sale under the same sale number.
- A voided sale's re-display includes a `VOIDED` marker and the void reason and time.
- **Display only** — no print action, no download, no email in v1.

### 4. Pagination and footer totals

- 25 rows per page, paginated; the current page and total page count are visible.
- The footer totals are computed over the whole filtered set on the server, never over the visible page.
- Changing a filter resets to page 1 and re-computes the footer.

### 5. Search

- A single search box matches the **sale number or return number**, partial and digits-only: `123` finds `000123`; `RET-45` and `45` both find `RET-000045`.
- Search ignores leading zeros and any `RET-` prefix when matching.
- Search combines with filters (it narrows, it does not replace them).
- Clearing the box returns to the unfiltered list.

### 6. Filters

| Filter | Behaviour |
| --- | --- |
| Session | Open session first, then posted sessions newest first, labelled `S-000012 · 06:12–22:40 · POSTED`. A return matches on the session it was posted into. |
| Date | Single day, on completion time for sales and posting time for returns, in the shop's timezone. |
| Date range | Inclusive start and end; mutually exclusive with the single-date filter (setting one clears the other). |
| Payment type | Matches if **any** tender line on the sale used that method; for a return, if any refund line did. Multi-method sales appear under each of their methods. |
| State | `All` (default), `Completed`, `Voided`, `Partially returned`, `Returned`. |
| Customer | Customer search (name, partial), or "Walk-in" to find sales with no customer. |
| Cashier | The operator on the sale, or the poster of the return. |

- Active filters render as removable chips above the list, with a **Clear all** action.
- Filter state is preserved in the URL so a view can be bookmarked and shared.
- **Two tiers.** The card shows the filters reached for daily — search, the single date, payment type, state and type — and keeps **session, the date range, customer name and cashier** behind an **Advanced** control that expands the same card. Expanding is presentation only: collapsing hides those inputs and never clears a filter, an active advanced filter still renders as a chip, and **Clear all** still reaches it. A view whose URL carries an advanced filter opens with the section expanded, so a bookmarked session or date range is never hidden from whoever follows the link.

### 7. Hand-off to the till

- **Void** appears on a sale whose session is `OPEN`, for every role. Choosing it navigates to the sale screen in void mode with that sale loaded ([`sales.md`](sales.md) §9).
- **Return** appears on a sale whose session is `POSTED`, for manager/admin only. Choosing it navigates to the sale screen in return mode ([`sales.md`](sales.md) §10). With no open session, the action is disabled: "Open a trading session to record a return."
- If the session is posted between the list loading and the click, the hand-off is rejected server-side with "This sale's session was posted — use Return instead", and the row re-renders with the Return action.
- Abandoning the till's void or return mode returns to the sale's detail with nothing changed.

## UI/UX requirements

- Desktop-first table layout, card-based detail consistent with Inventory and Customers.
- Dense but readable rows; the number, type, total and state are visible without horizontal scrolling at 1280 px.
- Keyboard: `/` focuses search, arrow keys move between rows, `Enter` opens detail, `Esc` closes detail.
- Colour is never the only signal: state badges carry text.
- Loading, empty, error and "no results for this filter" states for list and detail.
- Long lists stay responsive: server-side filtering, sorting and pagination.
- Negative amounts (returns) are rendered with a minus and the app's negative-money style.
- Every disabled action states why in a tooltip and in the action bar.

## Data and audit requirements

- **No new models**: this feature reads `Sale`, `SaleLine`, `TenderLine`, `Reversal`, `RefundLine` and `TradingSession` through the Sales service layer, and never writes to them.
- All list queries are read-only projections; totals are aggregated server-side in SQL, not summed in the browser.
- Returned state is computed from reversal records on read, never stored on the sale.
- Access is logged at the same level as other back-office reads; void and return writes are audited by [`sales.md`](sales.md).
- No credential or customer-sensitive field beyond name is shown in the list.

## Dependencies

| Dependency | Why |
| --- | --- |
| Sales | The sale lifecycle, statuses, void and return rules, reversal records, numbering, and the sale-screen modes this feature hands off to. |
| Customers | Customer name lookup and the walk-in default. |
| Users / RBAC | Read access for all roles; Return restricted to manager/admin; operator attribution displayed. |
| Inventory | Nothing at runtime; product names and SKUs shown on detail come from the sale-line snapshots. |
| Close | Session labels and the `OPEN`/`POSTED` badge; cash-up lives there. |

## Reporting requirements (v1 minimum)

- The list with its footer totals is the v1 **browse** report: count, gross, returns and net for any filter combination, including a session and a date range.
- A session-scoped view (`S-000012`) is the view a manager opens when reconciling, and must agree with the session summary stated at posting. For a **posted** session the authoritative takings are the close record ([`close.md`](close.md)); this list is a view of the same sales, not a second source of truth.
- No charts, exports or scheduled reports in v1.

## Deferred / Future

| Item | Why deferred | Follow-up |
| --- | --- | --- |
| CSV/PDF export, printing | Not needed for a single shop's day-to-day | Reporting spec |
| Analytics: margins, best-sellers, trends | Needs a reporting model and settled cost reporting | Analytics spec |
| Bulk actions (multi-select void) | Dangerous at a till; per-sale confirmation is deliberate | Reversals v2 |
| Void a return / correct a return | Same reversal-of-reversal design as `sales.md` | Reversals v2 |
| Saved filters, column chooser | Filter chips in the URL cover v1 | Reporting v2 |
| Email or SMS receipt | No messaging infrastructure | Notifications spec |
| Multi-store selector | Single-shop deployment | Multi-store spec |

## Cross-PRD notes

- [`sales.md`](sales.md) retains the void and return **rules** and the sale-screen **flows**; this PRD owns lookup and initiation only. Where the two overlap in wording, `sales.md` wins.
- [`base.md`](../base.md)'s "Sales manager" bullet now names both documents: browse/search here, reversals in `sales.md`.
- The earlier plan for a single "Sales Management" PRD containing the table, filters, detail, reprint and refund is superseded by this split.

## Acceptance criteria

1. **Opens populated**: the list shows all sales and returns, newest first, with no filter required.
2. **Numbers**: each row shows the sale number or `RET-` number; both are matchable by partial, digits-only search.
3. **Returns in the list**: returns appear as rows with a `RETURN` badge and link to their original sale; sales show a derived returned badge.
4. **Filters**: session, date, date range, payment type, state, customer and cashier all narrow the list; payment type matches any tender or refund line; date range and single date are mutually exclusive.
5. **Footer totals**: count, gross, return count and return total are computed over the whole filtered set and change when filters change.
6. **Pagination**: 25 rows per page with visible page position; changing filters returns to page 1.
7. **Detail — sale**: header, lines with returned quantities, tender lines, linked reversals, and receipt re-display are shown; nothing is editable.
8. **Detail — return**: return number, session, original sale link, lines with restock flags, refund lines, reason, operator and approver are shown.
9. **Receipt**: re-display matches the completion receipt, with the correct `RECEIPT`/`INVOICE` title and a `VOIDED` marker where applicable; there is no print action.
10. **Void hand-off**: a sale in the open session shows Void, for every role, and lands in the till's void mode with that sale loaded.
11. **Return hand-off**: a posted sale shows Return to manager/admin only, disabled with the reason when no session is open, and lands in the till's return mode.
12. **Race**: if the session posts between load and click, the void is rejected with a message naming Return, and the row re-renders accordingly.
13. **Read-only**: no action on this screen modifies a sale, a line, a tender or a reversal.
14. **State badges**: colour is never the only signal; every badge carries text.
15. **Filter tiers**: session, the date range, customer and cashier sit behind an **Advanced** control that expands the filter card; collapsing hides the inputs without clearing them, an active advanced filter still shows as a chip, and a view whose URL carries one opens expanded.

## Open questions

None. Any implementation-detail ambiguity should be captured in a follow-up implementation/spec document, not as a PRD open question.
