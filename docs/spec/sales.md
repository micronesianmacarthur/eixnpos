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
| `Reversal` | `kind` (`VOID`/`RETURN`), `number` (`RET-` for returns, null for voids), `original_sale`, `session`, `reason`, `actor`, `approver` null, `refund_total`, `at` |
| `ReversalLine` | `reversal`, `sale_line`, `qty`, `unit_cost`, `restock` bool |
| `RefundLine` | `reversal`, `method`, `amount` |
| `Approval` | `sale`, `action`, `actor`, `approver`, `reason`, `old_value`, `new_value`, `at` |
| `SaleAuditEntry` | extends `AuditBase` |
| `TradingSessionAuditEntry` | extends `AuditBase` — opening (§1.2 of the PRD) and posting (§1.3) are audited |

`NumberSequence` is **not** a sales model: the counter lives in `core` (§2), so `customers` allocates a `PAY-` number without importing this app. The sales models are the eight transactional tables above plus the two audit trails.

`Sale.state` has no `DRAFT`: a row exists only after completion (ADR 0006). Immutability is enforced in `Sale.save()`/`delete()` overrides that raise when `session.state == POSTED`, plus a DB trigger-free guard in services; admin registration is read-only. A session's `open_guard` is `IF(state = 'OPEN', 1, NULL)` under a unique index (MySQL has no partial index), so at most one session is `OPEN` at the database.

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
4. Evaluate overrides: price override, line discount and credit override each need either role
   permission or a recorded `Approval` (approver ≠ actor, verified through
   `users.services.verify_approver`, which refuses a sale with nothing written when the PIN fails).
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

`void_sale(actor, sale, reason)` — sale's session must be `OPEN` (else `409 use_return`), actor may be any role:

1. lock the sale and its session;
2. `Reversal(kind=VOID, original_sale=sale, session=sale.session, reason, actor)`;
3. per line `inventory.services.restore_stock(product, qty, unit_cost=line.unit_cost, source=('VOID', reversal.id))`;
4. reverse tenders: cash/card/cheque recorded as `RefundLine`; on-account → `customers.services.release_credit()`;
5. `sale.state = VOIDED`; audit.

Void is final: a second call returns `409 already_voided`.

## 5. Return

`return_sale(actor, sale, lines, refunds, reason)` — manager/admin, sale's session must be `POSTED`, the current session must be `OPEN`:

1. lock the sale, the current session, and the sale's existing `ReversalLine`s;
2. per line: `0 ≤ qty ≤ sold_qty − already_returned_qty` (`409 over_return` otherwise);
3. restock lines → `restore_stock(..., unit_cost=line.unit_cost)`; unticked → no movement;
4. build the **suggested** refund split pro-rata over the original tenders, then apply the caller's overrides;
5. on-account refunds call `customers.services.release_credit()`; the returned remainder becomes a cash `RefundLine` with note `no outstanding balance`;
6. total refund must equal the returned value (`422 refund_mismatch`);
7. insert `Reversal(kind=RETURN)`, `ReversalLine`s, `RefundLine`s, `RET-` number, audit.

The original sale is never written to; "returned" state is computed (`sales.services.return_state(sale)`).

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

## 9. Decisions where the PRD is silent

| # | Decision | Why |
| --- | --- | --- |
| S1 | Sequences in one `NumberSequence` table, locked per allocation | gapless-ish, one mechanism for sale/return/payment/session |
| S2 | `Approval` rows reference the sale, not a line | the modal authorises an action on the sale; per-line detail lives in the audit values |
| S3 | Return refunds default to pro-rata, overrides explicit | mirrors the PRD's default without hiding the operator's change |
| S4 | `409` for state conflicts, `422` for business rules | a retry with the same body can succeed for neither, but the UI differs |
| S5 | `SaleLine.unit_cost` is the **weighted average of the layers consumed**, half-up 2dp | the column holds one cost per line and a void or return restores at it; recording a single layer's cost would restore the wrong money on a line that took two, and the layers it took may be consumed downstream before the reversal lands |
| S6 | A cashier's On Account tender **is** the "credit override" of users PRD §4.1 | extending credit is a manager capability (glossary "Manager") and the modal is not used where the role already permits the action — and the customer's limit stays the hard ceiling (customers PRD §2.4), so the approval authorises taking credit, never raising it |
| S7 | A store with recorded sessions and none `OPEN` answers `session_posted`, not `no_open_session` | the batch was closed under the cart; a store that never opened a session has nothing to sell into (PRD §1.5, §7) |
