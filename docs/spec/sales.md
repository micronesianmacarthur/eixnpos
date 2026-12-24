# Sales — Implementation Spec

- **Implements:** [`../prd/sales.md`](../prd/sales.md) · ADRs [0005](../adr/0005-trading-session.md), [0006](../adr/0006-single-sales-table-no-drafts.md)
- **Conventions:** [`README.md`](README.md) · **Depends on:** `inventory`, `customers`, `users`, `app_settings` · **Used by:** `close`, `dashboard`, `sales-manager`

## 1. Models

| Model | Key columns |
| --- | --- |
| `TradingSession` | `number` (`S-000012`, unique), `state` (`OPEN`/`POSTED`), `opened_by`, `opened_at`, `opening_float` DECIMAL(12,2), `posted_by`, `posted_at` |
| `Sale` | `number` int unique, `session` FK, `customer` FK null, `cashier`, `state` (`COMPLETED`/`VOIDED`), `subtotal`, `discount_total`, `tax_total`, `total`, `completed_at`, `idempotency_key` |
| `SaleLine` | `sale`, `product`, `sku_snapshot`, `name_snapshot`, `qty` DECIMAL(10,3), `unit_price`, `discount_pct`, `discount_amount`, `line_total`, `tax_category_id`, **`tax_rate_applied` DECIMAL(5,2)**, `unit_cost` |
| `TenderLine` | `sale`, `method`, `amount`, `at`, `cashier`, `change_due` (cash only) |
| `Reversal` | `kind` (`VOID`/`RETURN`), `number` (`RET-` for returns, null for voids), `original_sale`, `session`, `reason`, `actor`, `approver` (the acting manager on a return), `refund_total`, `at` |
| `ReversalLine` | `reversal`, `sale_line`, `qty`, `unit_cost`, `restock` bool |
| `RefundLine` | `reversal`, `method`, `amount`, `note` (the explanation a forced-cash refund carries) |
| `Approval` | `sale`, `action`, `actor`, `approver`, `reason`, `old_value`, `new_value`, `at` |
| `SaleAuditEntry` | extends `AuditBase` |
| `TradingSessionAuditEntry` | extends `AuditBase` — opening (§1.2 of the PRD) and posting (§1.3) are audited |

`NumberSequence` is **not** a sales model: the counter lives in `core` (§2), so `customers` allocates a `PAY-` number without importing this app. The sales models are the eight transactional tables above plus the two audit trails.

`Sale.state` has no `DRAFT`: a row exists only after completion (ADR 0006). Immutability is enforced in `Sale.save()`/`delete()` overrides that raise when `session.state == POSTED`, plus a DB trigger-free guard in services; admin registration is read-only. A session's `open_guard` is `IF(state = 'OPEN', 1, NULL)` under a unique index (MySQL has no partial index), so at most one session is `OPEN` at the database.

The close register's state operations are owner functions here too (README §2.1):
`sales.services.lock_session_for_post(session)` takes the `SELECT … FOR UPDATE` and refuses a
session that is not `OPEN` with `409 session_posted`; `sales.services.mark_session_posted(session,
actor, at)` performs `OPEN → POSTED`, stamps `posted_by`/`posted_at` and writes the
`TradingSessionAuditEntry`. Neither emits `core.events.session_posted`: the register emits it after
its close record is written, still inside the same transaction (close spec §4 step 7).

`sales.services.reporting` owns the aggregate reads other apps call — `session_totals(session)`,
`cash_flow_in_session(session)` (close spec §2, dashboard §2), `session_cogs(session)` and
`session_breakdown(session)` (close spec §4 step 5, ADR 0037) — so no caller joins this app's
tables or reimplements what a sale, a void or a return is worth.

`session_breakdown(session)` answers one `SessionBreakdown` DTO per session: `sales_count`,
`void_count`, `return_count`, `tax_included`, `discount_total` and the sorted
`CategoryTotal(name, units, net_sales, cogs)` rows. Its rules:

- `tax_included` = Σ `Sale.tax_total` over the session's sales − Σ tax on each reversal line's
  returned value, where tax is `round_half_up(amount × rate / (100 + rate))` at the sale line's
  stored `tax_rate_applied`; a void nets to zero (its sale's tax and its reversal's tax cancel).
- `discount_total` = Σ `Sale.discount_total` over the session's non-voided sales.
- A category is the product category of the line's product at read time, through
  `inventory.services.category_names(product_ids)` (a plain read, declared in README §2.1); a
  product with no category is `Uncategorised`.
- A reversal line's returned value is the difference of the sale line's pro-rata values at the
  cumulative quantity before and after it (decision S9), computed from the immutable rows ordered
  by reversal id per sale line — the reversal carries no money column (decision S13).
- Per category: `units` = Σ sale-line qty − Σ reversal-line qty; `net_sales` = Σ(line_total −
  tax(line_total)) − Σ(value − tax(value)); `cogs` = the exact Σ(qty × unit_cost) sale −
  reversal, quantized half-up **once per category** to 2dp; gross profit is `net_sales − cogs`.
  Rows sort by `net_sales` descending, then name.

`session_cogs(session)` is the sum of those rounded category `cogs` figures, so the close record's
total equals the sum of its category rows (close spec §8 K13).

## 2. Numbering

`core.sequences.next_number(name)` runs `SELECT … FOR UPDATE` on the `NumberSequence` row inside the caller's transaction — sale numbers are gapless per store *except* for rolled-back transactions, which is acceptable (PRD: gaps allowed, never reused). The counter table lives in `core`, not here, so `customers` can allocate a `PAY-` number without importing `sales`.

## 3. Completion

`complete_sale(actor, cart, tenders, approvals=None, idempotency_key=None)` — one transaction, in
this order:

1. `SELECT … FOR UPDATE` the `OPEN` session; none open → `409 no_open_session`; just posted → `409
   session_posted`. A store with recorded sessions and none open answers `session_posted` (the
   batch was closed under the cart); a store that never opened one answers `no_open_session`.
2. Validate the cart: non-empty, qty > 0, zero-total blocked, one tender per method with
   `sum(amount) − change_due = total`, change on cash only, `CHEQUE` manager/admin only,
   on-account requires a credit-enabled customer. The customer's ceiling is `charge_account`'s,
   checked under its row lock in step 6.
3. `inventory.services.assert_stockable` for every stocked line — the batch is aggregated per
   product, so two lines of one product are one claim — so an oversell anywhere refuses before a
   row is written. `consume_fifo` re-locks the product and its layers and stays the arbiter.
4. Evaluate overrides: price override and line discount each need either role permission or a
   recorded `Approval` (approver ≠ actor, verified through `users.services.verify_approver`, which
   refuses a sale with nothing written when the PIN fails). An On Account tender is **not** an
   override and needs no approval (decision S6).
5. Insert `Sale` with `next_number('sale')`, consume each stocked line with
   `consume_fifo(product, qty, source=('SALE', sale))` — the header's id is what the ledger names,
   which is why it exists first — then write the `SaleLine`s, `TenderLine`s and `Approval`s. A
   refusal in any of it takes the header and the number with it: one transaction.
6. Charge credit: `customers.services.charge_account()` per on-account tender.
7. Write audit (`completed`, one `override` per approval), return the sale DTO.

**Tax on a tax-inclusive price.** The catalogue price includes tax, so the money is settled first
and the tax is extracted from the result — per line, half-up, at the 2dp boundary:

```
line_total = round_half_up(qty × unit_price) − discount
tax        = round_half_up(line_total × rate / (100 + rate))
```

`tax_total` is the sum of the per-line figures and `subtotal = total − tax_total`: the net is
derived once from the gross and is never recomputed from anything else, because two roundings of
one figure can disagree by a cent. `tax_rate_applied` snapshots the rate that produced it, at
`app_settings.services.tax_rate_for(category, shop-local today)`.

**Cost captured on a line spanning several FIFO layers.** The quantity is taken oldest-first, and
the line's `unit_cost` is the weighted average of the layers actually consumed —
`round_half_up(Σ(qty_taken × layer_cost) / Σ(qty_taken))`, 2dp half-up. A void or return restores
stock at exactly that figure (PRD §9.4), so a line cannot remember a layer it may no longer be able
to point at. A non-stock line moves money only and captures its catalogue cost, or zero.

Idempotency: `sales.complete` scope; a replay returns the same sale, a different body returns `409`.

## 4. Void

`void_sale(actor, sale, reason, idempotency_key=None)` — sale's session must be `OPEN` (else `409 use_return`), actor may be any role:

1. lock the sale and its session; an already `VOIDED` sale is `409 already_voided` — checked first,
   because void is final and a sale voided and then posted still answers *that*, not *use Return*;
2. `Reversal(kind=VOID, original_sale=sale, session=sale.session, reason, actor, number=None)`;
3. per line `inventory.services.restore_stock(product, qty, unit_cost=line.unit_cost, source=('SALE_VOID', reversal.id), actor)` — only for a **stocked** line: a non-stock line has no layer and is written to the reversal without moving stock;
4. reverse tenders: cash/card/cheque recorded as `RefundLine`; on-account → `customers.services.release_credit()`;
5. `sale.state = VOIDED`; audit (`state: COMPLETED → VOIDED`, reason).

Void is final: a second call returns `409 already_voided`.

**The money a tender reverses.** A refund line carries `amount − change_due`, not the amount tendered: the change was handed back at the counter, so only what stayed in the till can be given back, and `refund_total` is that sum — the sale's `total`, since completion makes the tenders settle it exactly.

**Inventory's own source names.** The restore's source is `Source.SALE_VOID` and a return's is `Source.RETURN`, not a sales-local `VOID` string: `stock_movement.source_type` is `inventory.models.Source`'s vocabulary and a third spelling in that column would make the ledger unqueryable by the app that owns it.

**An on-account portion the balance cannot absorb.** `release_credit()` credits up to what the customer owes and returns `(credited, remainder)`. The credited part is an `ON_ACCOUNT` refund line and the remainder a `CASH` one whose `note` is PRD §10.4's own explanation, *"Customer has no outstanding balance — this portion is refunded in cash."* — the PRD requires that sentence where the operator and the receipt can read it, and the refund line is the only row that is about that money. The balance never goes negative (customers PRD §2.4) and the document still totals the full reversed value, so a mixed credit-and-cash refund adds up.

## 5. Return

`return_sale(actor, sale, lines, refunds, reason, idempotency_key=None)` — manager/admin, sale's session must be `POSTED`, the current session must be `OPEN`:

1. lock the sale, the current session, and the sale's existing `ReversalLine`s;
2. per line: `0 ≤ qty ≤ sold_qty − already_returned_qty` (`409 over_return` otherwise);
3. restock lines → `restore_stock(..., unit_cost=line.unit_cost, source=('RETURN', reversal.id))`; unticked → no movement (but still refunded);
4. build the **suggested** refund split pro-rata over the original tenders, then apply the caller's overrides (an omitted `refunds` means "the suggested split"; an **empty list** means no refund at all and is a mismatch unless the returned value is zero);
5. on-account refunds call `customers.services.release_credit()`; the returned remainder becomes a cash `RefundLine` with the PRD §10.4 note;
6. total refund must equal the returned value (`422 refund_mismatch`);
7. insert `Reversal(kind=RETURN)` with `next_number('return')`, `ReversalLine`s, `RefundLine`s, `approver = actor` (PRD §10.2: the acting manager is the approver), audit;
8. the original sale is never written to.

`return_preview(actor, sale)` — manager/admin, read-only, no locks: the same eligibility (`409 use_void` when the sale is still in the open session, `409 no_open_session` in the PRD's return wording), one row per sale line with `qty_sold` / `qty_returned` / `qty_remaining` / `remaining_value`, and the **suggested** split for the whole remaining value.

`return_state(sale)` — `VOIDED` overrides, else `RETURNED` when no line has quantity left, `PARTIALLY RETURNED` when some has come back, `COMPLETED` when none has (`sales-manager` D3). Computed from the reversal documents; the sale row is untouched.

**What a returned quantity is worth.** A line is returned in pieces, so the money must telescope::

```
value(q)        = round_half_up(line_total x q / sold)
document value  = value(already + qty) - value(already)
```

Both roundings are half-up at 2dp. A 10.00 line sold as three pieces therefore refunds 3.33, 3.34 and 3.33 — the line totals exactly 10.00 across its documents, where pro-rating each instalment from zero would lose a cent each time and leave a fully returned sale a few cents short of its own total. A line returned once is simply its pro-rata share.

**The split's rounding.** `share_i = round_half_up(value × tender_i / tenders)` per tender, half-up to the cent, and the residual — `value − Σ share_i`, which can be a cent or two with several tenders — is added to the **largest** share (the first tender wins a tie). The split therefore always sums to the figure it splits, which is what makes `refund_total` equal the returned value to the cent instead of depending on how the shares happened to round. Only tenders that took money share in it: a tender net of its change can be zero, and a zero share writes no refund line.

## 6. API

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/session/current` | open session + age + float |
| `POST` | `/api/session` | open `{opening_float}`; `409 already_open` |
| `GET` | `/api/sales/search?q=` | product search for the till (delegates to inventory) |
| `POST` | `/api/sales/complete` | cart + tenders; `Idempotency-Key` |
| `GET` | `/api/sales/{number}/receipt` | receipt payload (title by tender mix) |
| `POST` | `/api/sales/{number}/void` | `{reason}` |
| `POST` | `/api/sales/{number}/return/preview` | eligibility, remaining qty, suggested split |
| `POST` | `/api/sales/{number}/return` | lines + refunds + reason; manager/admin |
| `GET` | `/api/sales/{number}/handoff` | used by Sales Manager |

Posting a session is **not** here: `POST /api/close/{session}/commit` (close spec).

## 7. Frontend

`/sale` (three-zone layout: session bar, cart, search/tender), `/sale?mode=void|return&sale=…` for the two reversal modes, `/receipt/:number`. No route persistence: a refresh loses the cart and says so.

`/receipt/:number` renders the shared `ReceiptDocument` plus one **Close** action above it, aligned right (PRD §8.3). Close is a labelled `Button`, the screen's only action, and it goes back one history entry (`navigate(-1)`); when the receipt is the session's first entry — `location.key === "default"`, which is what a refresh, a bookmark or a pasted URL produces — it navigates to `/dashboard` with `replace` instead, because there is nothing to go back to. The document stays read-only and the Sales manager's drawer keeps rendering `ReceiptDocument` without the action.

**Change due** is a dialog on the till, not on the receipt (PRD §7). `ChangeDueDialog` (`web/src/sale/ChangeDueDialog.tsx`) is an MUI `Dialog` holding the sale's `change_due` in a `Money` at display size (a `data-testid="change-due-amount"`), a labelled **Done** button that is `autoFocus`ed so `Enter` dismisses it natively, `Escape` through `onClose`, and `backdropClick` ignored. `SaleScreen`'s completion `onSuccess` decides: if the completed sale's tenders include a `CASH` line **with an amount above zero**, open the dialog and navigate to `/receipt/{number}` only when it closes; otherwise — no cash line, a `0.00` cash line, or any other tender mix — navigate immediately as it does today. The figure comes from `result.receipt.change_due`, never from the client's live settlement, so it is the amount the server recorded.

**Shortcuts** are PRD §11's table, bound once in `SaleScreen` by a window listener that ignores keys pressed inside a text field (a `Delete` in a quantity deletes a character, not a line). `F3` focuses the first line's quantity input and **selects its text** (`focus()` then `select()`), so typing replaces the number instead of appending to it; the help dialog's line for `F3` states the same behaviour. `F5` focuses the till's inline **Cash received** field (`id="cash-received"` in `CartPanel`) — the field takes the amount without opening the tender panel — and is ignored while a dialog is open, because a modal owns the focus.

## 8. Tests

| Invariant | Test |
| --- | --- |
| Open session | completion without one is 409; two opens race and only one wins |
| Immediate persistence | sale, lines, tenders, movements all exist after commit; a simulated crash after commit loses nothing |
| Atomicity | an oversell on line 3 rolls back lines 1–2, the number and the tenders |
| Numbering | concurrent completions get distinct numbers; gaps never reuse |
| Tax snapshot | a rate change after the sale leaves `tax_rate_applied` and the receipt unchanged |
| Void | restores at captured cost, reverses tenders, releases credit, sets `VOIDED` |
| Void scope | void on a posted session → 409 naming Return |
| Return | partial quantities cumulative; over-return rejected; refund split pro-rata; credit capped |
| Return cost | restocked line creates a layer at the original cost; unticked creates no movement |
| Immutability | any write to a sale in a `POSTED` session raises |
| Idempotency | replay of complete/void/return returns the first result |
| Coupling | `import sales.services` imports no other app's models; cross-app reads go through the caller's named service functions only |
| On account | a cashier completes an on-account sale inside the customer's available credit with no approval and no `Approval` row; an amount above it is refused for every role (decision S6) |
| Receipt close | Close returns one entry back — to the till, the reversal flow or the sales manager — and a receipt that is the session's first entry goes to the dashboard; nothing is posted and no document changes |
| Change due | a cash sale opens the dialog with the server's `change_due` and `Enter` closes it into the receipt; a `0.00`-change cash sale opens it too; a `0.00` cash tender line and a card-only sale do not; the amount is never recomputed in the client |
| Shortcuts | `F3` focuses and selects the first line's quantity; `F5` focuses **Cash received** with no panel opened; both are ignored while a dialog owns the focus; the help dialog lists every binding in PRD §11's order |
| Break down | `session_breakdown` answers the counts, `tax_included` netting a void to zero and reducing by the tax on a return's returned value, `discount_total` on non-voided sales, and category rows whose `net_sales` sum to net revenue and whose `cogs` sum to `session_cogs`; a product with no category lands in `Uncategorised`; rows sort by `net_sales` descending then name; a category renamed later changes the read, not a frozen record |

## 9. Decisions where the PRD is silent

| # | Decision | Why |
| --- | --- | --- |
| S1 | Sequences in one `NumberSequence` table, locked per allocation | gapless-ish, one mechanism for sale/return/payment/session |
| S2 | `Approval` rows reference the sale, not a line | the modal authorises an action on the sale; per-line detail lives in the audit values |
| S3 | Return refunds default to pro-rata, overrides explicit | mirrors the PRD's default without hiding the operator's change |
| S4 | `409` for state conflicts, `422` for business rules | a retry with the same body can succeed for neither, but the UI differs |
| S5 | `SaleLine.unit_cost` is the **weighted average of the layers consumed**, half-up 2dp | the column holds one cost per line and a void or return restores at it; recording a single layer's cost would restore the wrong money on a line that took two, and the layers it took may be consumed downstream before the reversal lands |
| S6 | An On Account tender is **not** an approval action | the till sells to the customer's available credit and `charge_account` holds the ceiling (customers PRD §2.4), so there is nothing to authorise — a cashier charges the account and the limit refuses the rest. The earlier reading, that every cashier on-account tender was users §4.1's "credit override", contradicted the users capability matrix ("Pay on account: Yes" for a cashier) and put a manager's PIN in front of every credit sale |
| S7 | A store with recorded sessions and none `OPEN` answers `session_posted`, not `no_open_session` | the batch was closed under the cart; a store that never opened a session has nothing to sell into (PRD §1.5, §7) |
| S8 | A reversal restores stock under `Source.SALE_VOID` / `Source.RETURN`, and `RefundLine.note` carries the forced-cash explanation | the movement column is inventory's vocabulary — a sales-local `VOID` string would sit in the ledger as a fourth spelling nothing filters; and the explanation PRD §10.4 requires belongs on the one row that is about that money, not folded into the operator's reason |
| S9 | A returned quantity is worth the **difference** of the line's pro-rata values before and after it, half-up 2dp | instalments then telescope to the line's `line_total`; pro-rating each document from zero loses up to a cent per instalment, and a fully returned sale must refund exactly what it took |
| S10 | The pro-rata split rounds each share half-up and gives the residual to the largest share | `refund_total` must equal the returned value to the cent, and a split that rounds per line does not sum to what it splits; the largest share is where a cent is least visible and the rule is deterministic (first tender wins a tie) |
| S11 | A refund line carries the tender net of its `change_due` | the change was handed back at the counter; refunding the tended amount would pay the customer twice, and `refund_total` is then the sale's `total` by construction |
| S12 | `already_voided` is checked before `use_return`, and a return refuses a `VOIDED` sale with the same code | void is final (PRD §9.2) and the money is already back; "use Return instead" would offer an action that cannot pay out (§10.2) |
| S13 | A reversal line carries no money column; `session_breakdown` recomputes the returned value with the S9 telescoping rule from the immutable sale and reversal lines ordered by reversal id | exact and deterministic without a migration or a backfill on every historical reversal; snapshotting the value on `ReversalLine` would buy nothing arithmetically and would need a second backfill pass |
