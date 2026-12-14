# Sales — Product Requirements Document

## Status

- **Status:** Draft for review
- **Date:** 2026-12-06
- **Owner:** Product / Engineering
- **Related:** [`../base.md`](../base.md), [`sales-manager.md`](sales-manager.md), [`inventory.md`](inventory.md), [`customers.md`](customers.md), [`users.md`](users.md), [`../glossary.md`](../glossary.md), [`../spec/sales.md`](../spec/sales.md) (implementation spec)
- **ADRs:** [`../adr/0005-trading-session.md`](../adr/0005-trading-session.md), [`../adr/0006-single-sales-table-no-drafts.md`](../adr/0006-single-sales-table-no-drafts.md)
- **Back-office area:** Sale screen (the till)

## Purpose

Define the v1 Sale screen capability for the POS web app: the operator-facing till flow — the trading session it sells into, product search, cart management, pricing, customer attachment, tender (split, on-account, cheque, cash, card stub), completion, receipt display — plus the two reversal flows the till also runs: **void** (a sale still in the open session) and **return** (a sale in a posted session).

Lookup of past sales, the sales list, filters and receipt re-display belong to [`sales-manager.md`](sales-manager.md); they are not on the till and there is no past-sale search here. Anything not listed in either document is out of scope.

## Problem

The business currently rings up sales on paper. Without this capability the app cannot:

- group a day's trading into something that can be counted and closed;
- add products to a cart and calculate totals;
- attach a customer or charge to account;
- take split payments across multiple tender methods;
- record a completed sale atomically, surviving a crash at the counter;
- show a receipt;
- undo a sale that was rung minutes ago, or take goods back after the day has been closed;
- tell, at any moment, which sales are still changeable and which are final.

## Goals

- A keyboard-first, mouse-sufficient sale screen for ringing up items.
- One open trading session per store, shared by every device, that every sale attaches to.
- Completion that writes and deducts immediately, so nothing is lost to a crash and no batch is required to make a sale real.
- Posting a session as the single, deliberate act that makes a day's sales final.
- A void that cleanly reverses a sale still inside the open session.
- A return that reverses part or all of a posted sale, into the current session, without touching history.
- Always-visible subtotal, tax, discount, grand total; split tender with live amount due.
- A receipt that states what it is — `RECEIPT` when paid, `INVOICE` when any part is on account.
- Inline, non-blocking validation; overrides and returns gated and audited.

## Non-goals (v1)

- Receipt printing, cash drawer, barcode scanner, touchscreen hardware (receipts are displayed only).
- Cash-up, counted takings, discrepancy handling and sign-off (Close).
- More than one open trading session per store; multi-till deployment.
- Any automatic session transition — no auto-open, no midnight close, no idle close.
- Draft persistence, hold, recall, or any recovery of an unfinished cart (see [ADR 0006](../adr/0006-single-sales-table-no-drafts.md)).
- Posting part of a session, re-opening a posted session, or editing anything inside one.
- Blind returns with no original sale; voiding a return; refunds that exceed the returned value.
- Cart-level discounts; zero-total sales; tax-exclusive pricing; per-cashier favourites.
- Real card processor integration (the card adapter stays a stub, so a card refund is recorded, not transmitted).

## Users and permissions

| Capability | Cashier | Manager | Admin |
| --- | --- | --- | --- |
| Ring and complete a sale | Yes | Yes | Yes |
| Open a trading session | Yes | Yes | Yes |
| Post a trading session | Yes | Yes | Yes |
| Void a sale in the open session | Yes | Yes | Yes |
| Return against a posted sale | No | Yes | Yes |
| View the completed-sale receipt | Yes | Yes | Yes |

Notes:

- **Posting is available to every role** because the shop often trades without a manager on site and a session must be closable by whoever is there. It is performed only by completing the close register ([`close.md`](close.md)), and it is one-way, so the confirmation there states what is being locked.
- **Returns are manager/admin only**: they pay money back against takings that have already been counted. The approving manager is recorded on the return; a manager performing it themselves needs no second signature.
- Price override, discount and credit override rules are unchanged and owned by [`users.md`](users.md) §4.
- Repack execution (Inventory) is available to all logged-in users; not part of this PRD.

## Definitions

| Term | Meaning |
| --- | --- |
| **Sale** | A completed transaction: header (sale number, trading session, customer, totals, status), sale lines and tender lines. |
| **Sale number** | The sale's single public identifier: a per-store integer assigned at completion, displayed zero-padded (`000123`), immutable, never reused. The pad is presentation; numbering continues past `999999`. |
| **Sale line** | One item on a sale: product, qty, unit price, discount, line total, tax category, captured unit cost. |
| **Tender line** | One payment on a sale: method, amount, timestamp, cashier. |
| **Trading session** | The store's financial batch: exactly one is `OPEN` at a time, shared by every device; all completed sales attach to it; posting locks it. See [`../glossary.md`](../glossary.md) and [ADR 0005](../adr/0005-trading-session.md). |
| **Sale status** | `COMPLETED` or `VOIDED`. There is no draft state. `VOIDED` is reachable only while the sale's session is `OPEN`. |
| **Void** | Reversing a sale whose session is still open: the sale becomes `VOIDED` and the money and stock are reversed by a linked reversal record in the same session. |
| **Return** | Reversing all or part of a posted sale: a `RET-000123` document posted into the current open session, referencing the original sale, which is never modified. |
| **Reversal record** | The one document type behind both void and return: reversed tender lines, restored stock and any credit reversal, linked to the original sale and to the session it was posted in. |
| **Amount due** | Sale total minus tendered amount; the sale completes only at zero. |
| **Tax-inclusive** | Catalog retail prices include tax; the receipt shows tax extracted as an informational line. |

## Functional requirements

### 1. The trading session

#### 1.1 One open session per store

- At most one trading session is `OPEN` at a time, enforced by a uniqueness rule checked inside the opening transaction.
- Every completed sale records the `session_id` that was open at completion, whichever device and whichever operator rang it.
- Sessions carry a per-store sequence shown as `S-000012`, with who opened it and when.

#### 1.2 Opening

- A **session bar** on the sale screen shows the open session (`S-000012 · open 06:12 · A. JAMES · float $200.00`) or that none is open.
- Opening a session declares its **opening float**: the cash already in the drawer, prefilled with the previous close's kept float and editable. The close register reconciles against this figure ([`close.md`](close.md) §2).
- Any signed-in user may open a session; opening is audited.
- Opening while a session is already open is rejected: "Session S-000012 is already open — it must be posted before a new one can start."

#### 1.3 Posting

- Posting is the act that makes a batch final: `OPEN → POSTED`, one-way, never reversible.
- **The only way to post is the close register** — cash count, cash removal, reconcile and close ([`close.md`](close.md), [ADR 0007](../adr/0007-close-is-the-only-posting-path.md)). There is no post action on this screen, and no link to Close from here or from the Sales manager.
- Posting stamps `posted_at` and `posted_by` on the session and is audited; the close record is written in the same transaction.
- A posted session, and every sale and reversal in it, is immutable.

#### 1.4 No automatic transitions

- No timer, schedule or threshold opens or posts a session. A session stays `OPEN` until a person posts it, however long that takes.
- Session age is displayed in the session bar so a forgotten session is visible rather than silent.

#### 1.5 Effect on the till

- With **no open session**, the sale screen shows a blocking state: "No trading session is open. Open one to start selling." No cart can be built, because unfinished carts are not persisted.
- When the register is closed while a cart is open in another tab or on another device, the next action on that cart is rejected with "The session was closed — this cart was not completed" and the cart is lost. The close confirmation warns when a sale is likely in progress.
- Sales of the open session are changeable (voidable); sales of posted sessions are not.

### 2. Sale screen overview

- Desktop-first workstation layout; keyboard/mouse/monitor optimised; responsive behaviour must not break at smaller widths.
- Two-column desktop layout: cart dominates the left column; product search and quick-pick stay permanently open and visible on the right.
- Top drawer search on mobile (collapsible).
- High-contrast light mode default with a dark-mode toggle.
- Large targets; totals and the complete action use the largest typography on screen.
- Sticky cart footer always visible: subtotal, tax, discount, grand total, amount due, primary action.
- The session bar (§1.2) sits above the cart and is never scrolled away.

### 3. Product search and quick-pick

**3.1 Always-focused search**

- Product search input is always focused in normal sale mode (desktop right column; mobile top drawer).
- Search matches product name and SKU with partial matching.
- Empty search shows nothing — no full catalogue dump.
- Results are debounced and inline, not a modal.

**3.2 Quick-pick**

- Recents: the last N selected products (default 20). Tap to add; the qty prompt is available for variable-weight and token products.
- Category browse: collapsible tree; opening a category lists its products, paginated.
- No favourites in v1.
- Adding from quick-pick adds at qty 1, catalog retail price.

### 4. Cart and sale lines

**4.1 Line fields**

Each line captures product, SKU, name, qty (3dp), unit price (2dp), line total (2dp), line-level discount (percentage or fixed), tax category (inherited), the **tax rate applied** at the moment of the sale, and the captured unit cost used for FIFO. The rate snapshot is what lets a later rate change leave posted sales untouched ([`app-settings.md`](app-settings.md) §3).

**4.2 Line operations**

- Add: search/click a product → qty 1.
- Edit qty: inline, or a prompt for variable-weight and token products.
- Remove: with confirmation.
- Discount: one per line, percentage or fixed.
- Price override: replaces unit price; requires the permission or supervisor approval.

**4.3 Precision**

- Quantity 3dp; money 2dp (`Decimal`, half-up at money boundaries).
- Tax-inclusive retail prices; tax extracted from net line totals and shown as an informational line.

### 5. Customer attachment

- Optional for cash/card/cheque sales; "Walk-in" is the implicit default.
- Selection uses a search modal, not a dropdown, to keep the cart compact.
- On Account tender requires a customer with a credit profile and available credit.
- Attaching or changing a customer is allowed at any point before completion.
- Credit balance and available credit are shown inline when a customer is selected.

### 6. Tender and payment

**6.1 Methods**

- **Cash** — may over-tender; change due is calculated live.
- **Card** — pluggable adapter, stub in v1: records the amount only. Contract: `authorize()`, `capture()`, `refund()`, `void()`.
- **On Account** — charges the customer's credit balance; requires a credit profile with available credit. A cashier tenders it without supervisor approval: the available credit is the ceiling and an amount above it is refused ([`users.md`](users.md) §4.1, [`customers.md`](customers.md) §2.4).
- **Cheque** — manager/admin only.

**6.2 Split payment**

- A sale may carry multiple tender lines: method, amount, timestamp, cashier.
- Amount due updates after every line.
- The sale completes only when the amount due reaches zero; over-tender on cash produces change due, recorded on the receipt.

**6.3 Adapters**

- v1 ships `CashAdapter`, `OnAccountAdapter`, `ChequeAdapter`, `CardAdapter` (stub). Activating a real processor is a registry wiring change, not a rewrite.

### 7. Completion

- **Requires an open session**; completion is rejected without one.
- **Atomic and immediate**: sale header, sale lines, tender lines, the FIFO consumption and the stock movements commit in one transaction, with the sale number assigned inside it.
- Status becomes `COMPLETED`. There is no partial, pending or unposted sale state.
- FIFO layers are consumed **at completion** (Inventory dependency), not at posting.
- Negative stock is rejected before commit with the product named.
- Zero-total sales are blocked.
- Double-submit is protected by a server-side idempotency key; a retry returns the same sale rather than creating a second.
- If the session is posted between opening the tender panel and completing, the completion fails with "The session was just posted — this sale was not completed."
- **Change due is acknowledged, not just printed.** Every completed sale that took cash — cash only, or a split with a cash part — opens a **Change Due** dialog before the receipt, including when the change is `0.00`, because "hand back nothing" is still the moment the drawer is checked. The figure is the sale's own change from the server, never recomputed in the browser, and it is the largest thing on the screen.
- **The trigger is money in the drawer: a cash tender whose amount is above zero.** A `0.00` cash line is not a cash sale and opens nothing; a sale paid entirely by card, cheque or on account goes straight to its receipt.
- A labelled **Done** button closes the dialog; `Enter` does the same, because the button takes focus the moment the dialog opens; `Esc` also closes it, and a click on the backdrop does not. Closing moves on to the receipt (§8), which is where the sale was headed anyway.
- A sale with no cash tender — card, cheque or on-account only — goes straight to its receipt with no dialog.

### 8. Receipt

**8.1 Completed-sale screen**

- Shows the receipt in the app's own theme, matching the sale screen.
- Contents: sale number, date/time, session reference (`S-000012`), cashier, customer or "Walk-in", itemised lines (name, qty, unit price, line total), subtotal, tax included, discounts, grand total, tender lines (method + amount), change due.
- **Title is `RECEIPT` when the sale was fully paid** and **`INVOICE` when any part was tendered on account**. A sale that is part cash and part on-account can render both: the receipt for the money taken, the invoice for the amount charged to the account, under the same sale number.
- The sale number is read-only and assigned at completion.

**8.2 Display only**

- No print action and no printer integration in v1; the receipt is displayed. Re-display of a past receipt belongs to [`sales-manager.md`](sales-manager.md).

**8.3 Leaving the receipt**

- The receipt screen carries a **Close** action, visible without scrolling, labelled in words and reachable by keyboard. It is the only action on the screen.
- Closing returns the operator to the screen they were on when they opened the receipt — the till after completing a sale, the void or return flow, a customer's purchase history, or the sales manager. One step back, so their place is not lost.
- When the receipt is the first page of the session — a refresh, a bookmark, a link pasted from another machine — there is nothing to go back to, and Close goes to the Dashboard instead.
- The receipt is read-only: Close posts nothing, changes no document and prints nothing (§8.2).

### 9. Void

#### 9.1 Entry

- Reached from [`sales-manager.md`](sales-manager.md): the operator selects a sale whose session is `OPEN` and chooses **Void**; the sale loads into the sale screen in **void mode**.

#### 9.2 Rules

- Only a sale whose session is `OPEN` may be voided. A posted sale has no Void action — it offers **Return** instead.
- Any signed-in user may void. A **reason is required**.
- Voiding is **final**: there is no un-void. A voided sale that should not have been voided is corrected by ringing a new sale.
- The whole sale is voided; partial void does not exist (that is a return, and returns require a posted sale).

#### 9.3 What the flow shows

- The sale's header and lines, read-only, with the reversal preview: tender lines to be reversed, stock to be returned to the shelves, and any credit to be released.

#### 9.4 Effect

- In one transaction, inside the sale's own session: the sale's status becomes `VOIDED`, a reversal record is written and linked, stock is restored, tenders are reversed and on-account credit is released.
- Restored stock creates FIFO layers at the **unit cost captured on the original sale line**, not at current cost.
- Cash and card reversals are recorded as money leaving the till; the card reversal is recorded only (stub).
- The reversal is audited with actor, reason, amounts and the affected stock.
- The sale keeps its number and its tender lines; the reversal is a separate document, so a re-display shows what was taken and what was given back.

### 10. Return

#### 10.1 Entry

- Reached from [`sales-manager.md`](sales-manager.md): the operator selects a sale whose session is `POSTED` and chooses **Return**; the sale loads into the sale screen in **return mode**.

#### 10.2 Rules

- Only a **posted** sale may be returned; a sale in the open session is voided instead.
- Manager or admin only; the acting user is recorded as the approver.
- A **reason is required**.
- A return posts into the **currently open session** — which must therefore exist; with no open session the action is unavailable with "Open a trading session to record a return."
- Any line, any quantity up to what is still unreturned, cumulative across earlier returns of the same sale. A line with nothing left to return is not selectable.
- No blind returns: a return always references a posted sale.
- Returns are final once posted; voiding a return is deferred, so a mis-keyed return is corrected by a compensating sale.

#### 10.3 What the flow shows

- The original sale's header, read-only: sale number, date, operator, customer, session.
- One row per sale line: product, qty sold, qty already returned, qty remaining, a return-qty input (0 by default), and a **Return to stock** toggle (default on).
- A refund panel (§10.4) and the running refund total.

#### 10.4 Refund allocation

- Refund lines **mirror the original tender lines pro-rata** to the returned value, and the operator may re-allocate any refund line before posting.
- **On account** portions reverse as credit only up to the customer's outstanding balance. Any excess is forced to cash, shown with the explanation: "Customer has no outstanding balance — this portion is refunded in cash."
- The refund total must equal the returned lines' value including tax; there is no change due and no over-refund.
- The payment method used for each refund line is recorded.

#### 10.5 Effect

- A `RET-000123` document is posted with: the original sale reference, the current session, the return lines (product, qty, unit cost, restock flag), the refund lines, the reason, the operator and the approver.
- Restocked lines create FIFO layers at the unit cost captured on the original sale line; unticked lines create no movement and leave the quantity deducted.
- Non-stock lines reverse money only.
- Cumulative returned quantities are enforced server-side under a lock, so two operators cannot return the same unit twice.
- The original sale is not modified; its "returned" state is derived from the reversal records.

### 11. Keyboard-first flow

| Shortcut | Action |
| --- | --- |
| F1 | Focus product search |
| F2 | Focus customer search (modal) |
| F3 | Focus cart (first line), selecting its quantity so typing replaces it |
| F4 | Open tender panel |
| F5 | Focus the till's **Cash received** field; a dialog that is open keeps the focus it has (a modal owns it) |
| Enter | Confirm / add focused result / confirm qty edit |
| Esc | Cancel current edit, close modal, or leave void/return mode (with confirm) |
| Alt+N | Add line |
| Alt+↑/↓ | Move between cart lines |
| Delete | Remove focused line (with confirm) |
| Ctrl+Enter | Complete sale (or post the reversal, in void/return mode) |
| ? | Shortcut help overlay |

- Shortcut map is configurable in App Settings.
- Void and return modes reuse the map: `Ctrl+Enter` posts the reversal, `Esc` abandons it.
- Draft shortcuts no longer exist (ADR 0006).
- Visible focus indicator everywhere; mouse fully sufficient for every action.

### 12. Validation

- Inline, non-blocking; errors appear near the offending field and entered state is preserved.
- Cases: product not found, empty cart, bad qty, over/under tender, credit limit exceeded, negative stock at completion, no open session, sale not in the open session (void), sale not posted (return), no remaining quantity to return, refund total mismatch, missing reason.
- Every irreversible action in the till (void, return) confirms before it posts.

## Data and audit requirements

- Owned models: `TradingSession`, `Sale`, `SaleLine`, `TenderLine`, `Reversal` (with `ReversalLine` and `RefundLine`), `SaleAuditEntry`. There is **no** draft model.
- `Sale.session_id` is non-null; `Sale.status` is `COMPLETED` or `VOIDED`; `Sale.sale_number` is unique per store and assigned inside the completion transaction.
- `TradingSession` carries `status`, `opened_by`/`opened_at`, `opening_float` (2dp, set at open and defaulted from the previous close), and `posted_by`/`posted_at`.
- **Immutability begins at session post**: once its session is `POSTED`, a sale, its lines, its tenders and any reversal in that session cannot be edited, voided or deleted. Sales in an `OPEN` session are mutable only through void.
- The posted sale is never modified by a return; the return is a separate document in the current session.
- Quantity 3dp; money is `DECIMAL(12,2)` in the database and a 2dp string at the API boundary, half-up at money boundaries ([ADR 0013](../adr/0013-money-storage.md)).
- FIFO consumption and restore go through the Inventory service layer inside the calling transaction, with row locks.
- Idempotency keys protect completion, void and return submissions.
- Audit entries: session opened, session posted, sale completed, sale voided, return posted, override applied — each with actor, timestamp, reason where required, and the amounts involved.

## Dependencies

| Dependency | Why |
| --- | --- |
| Inventory | FIFO consumption at completion; layer restore at the original line cost on void and return; stock movement ledger; product catalog. |
| Customers | Credit profile, limit and balance; On Account tender; credit reversal on void/return capped at the outstanding balance. |
| Users / RBAC | Roles, supervisor approval eligibility and PIN re-authentication, operator attribution on sales, tenders, voids and returns. |
| Sales Manager | The list, search, filters, detail and receipt re-display that lead into void and return. See [`sales-manager.md`](sales-manager.md). |
| Close | The only path that posts a session: cash count, removal, reconciliation, close, and the close record. See [`close.md`](close.md). |
| App Settings | Tax categories and rates, the shop-wide keyboard shortcut map, the theme default and the sign-in idle timeout. See [`app-settings.md`](app-settings.md). |

## Reporting requirements (v1 minimum)

- **Session summary**: sales count, gross, tender totals by method, void total, return total — the numbers the posting confirmation states and Close will reconcile.
- **Sale detail**: receipt view with lines, tenders and linked reversals (rendered by [`sales-manager.md`](sales-manager.md)).
- **Void and return register**: every reversal with actor, reason, amount, original sale and session.
- **Session takings (open session only)**: tenders by method, net of voids and returns, for the session still open. Once a session is posted, its takings are read from the close record ([`close.md`](close.md)), not recomputed from sales.

## Deferred / Future

| Item | Why deferred | Follow-up |
| --- | --- | --- |
| Receipt printing / thermal output | v1 hardware scope excludes printers | Printing spec |
| Voiding a return, correcting a return | Needs a reversal-of-reversal design and an audit story | Reversals v2 |
| Blind returns without the original sale | No reversal-of-reversal design; the goods are absorbed by a **stock adjustment** instead | [`inventory-adjustments.md`](inventory-adjustments.md) |
| Partial-session posting, re-opening a posted session | Posting is the immutability boundary by design | Not planned |
| Draft persistence / hold / recall | Removed: completion is immediate and durable (ADR 0006) | Not planned |
| Multiple open sessions, multi-till | One batch per store keeps "the day" unambiguous | Multi-till spec |
| Cash-up, counts, discrepancy sign-off | Owned by Close | [`close.md`](close.md) |
| Card processor integration | Adapter is a stub | Card integration spec |
| Email or SMS receipt delivery | No messaging infrastructure | Notifications spec |

## Cross-PRD notes

- [`inventory.md`](inventory.md) §3.2 is corrected: stock is consumed at **completion**, and a void restores it **while the sale's session is open** — there is no ring-time consumption and no session-post delay.
- [`inventory.md`](inventory.md) §3.4 gains return-restore movement alongside void-restore.
- [`users.md`](users.md) §3.4 loses its claim that a signed-out cart survives as a draft; a session timeout now costs the cart.
- [`customers.md`](customers.md) gains the credit-reversal rule: a refund releases credit only up to the outstanding balance, and the excess is paid in cash.
- [`base.md`](../base.md)'s Sales manager bullet now links to [`sales-manager.md`](sales-manager.md), and the Sale screen bullet to this document.
- [`close.md`](close.md) is the only path that posts a session; §1.3 no longer contains a post action, and the opening float added to §1.2 is what the close reconciles against.

## Acceptance criteria

1. **Session required**: with no open session the sale screen refuses to start a cart and says why; opening a session is available to every role and audited.
2. **One session**: a second open session cannot be created; the error names the open session.
3. **Immediate persistence**: completing a sale writes the header, lines, tenders, FIFO consumption and stock movements in one transaction, and a crash immediately afterwards loses nothing.
4. **Session attachment**: every completed sale carries the `session_id` open at completion, whatever device rang it.
5. **Posting**: a session becomes `POSTED` only by completing the close register, which stamps actor and time, writes the close record and is audited; no screen here offers a post action or a link to Close.
6. **No automatic transitions**: no timer, schedule or threshold ever opens or posts a session; an old open session is visibly aged.
7. **Immutability**: no sale, line, tender or reversal in a `POSTED` session can be edited, voided or deleted; the attempt is rejected server-side.
8. **Completion**: assign a sale number inside the transaction; reject negative stock and zero totals; a duplicate submit returns the same sale.
9. **Receipt title**: a fully paid sale renders `RECEIPT`; a sale with any on-account tender renders `INVOICE`; a mixed sale can render both under one sale number.
10. **Void availability**: a sale in the open session offers Void and never Return; a posted sale offers Return and never Void.
11. **Void effect**: the sale becomes `VOIDED` in one transaction with the money and stock reversed, the original tender lines preserved, the reason recorded and the reversal audited.
12. **Void finality**: an un-void does not exist; voiding an already-voided sale is rejected.
13. **Return scope**: manager/admin only, reason required, posts into the current open session, references a posted sale, and is unavailable when no session is open.
14. **Return quantities**: any line and any quantity up to the cumulative unreturned remainder; a fully returned line cannot be selected; two concurrent returns cannot exceed the sold quantity.
15. **Return cost**: restocked lines create FIFO layers at the original sale line's unit cost; unticked lines create no movement and leave the quantity deducted; non-stock lines move no stock.
16. **Refund allocation**: refunds mirror the original tenders pro-rata, re-allocation is allowed, total equals the returned value, on-account reversal never takes the balance below zero and the excess is paid in cash with the reason shown.
17. **Derived return state**: the posted sale is unchanged; "returned / partially returned" is computed from reversal records and shown wherever the sale is displayed.
18. **Numbering**: sale numbers are unique per store, zero-padded for display, never reused, and continue past `999999`; returns carry their own `RET-` sequence.
19. **Mode isolation**: void and return run inside the sale screen, with no past-sale search on the till; abandoning either mode changes nothing.
20. **Overrides unchanged**: price override, discount, credit override and the cheque gate behave as before, with supervisor approval recorded per [`users.md`](users.md) §4.

## Open questions

None. Any implementation-detail ambiguity should be captured in a follow-up implementation/spec document, not as a PRD open question.
