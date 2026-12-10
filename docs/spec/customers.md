# Customers — Implementation Spec

- **Implements:** [`../prd/customers.md`](../prd/customers.md)
- **Conventions:** [`README.md`](README.md) · **Depends on:** `app_settings` · **Used by:** `sales`, `inventory` (owner settlement), `close`

## 1. Models

**`Customer`**

| Column | Type | Notes |
| --- | --- | --- |
| `name` | varchar(150), not null | uppercased |
| `email`, `phone` | varchar, null | |
| `address` | varchar(500), null | |
| `credit_enabled` | bool | default off |
| `credit_limit` | DECIMAL(12,2) | 0 when disabled; `> 0` when enabled |
| `credit_balance` | DECIMAL(12,2) | `0 <= balance <= limit`, enforced by `CHECK` |
| `initial_balance_set_at` | datetime, null | initial balance only at creation |
| `is_owner` | bool | at most one active owner |
| `is_active`, `version` | | archive flag + optimistic locking |

Constraints: `CHECK (credit_balance >= 0 AND credit_balance <= credit_limit)`, `CHECK (NOT credit_enabled OR credit_limit > 0)`, and a unique index over a generated column `owner_marker = IF(is_owner = 1 AND is_active = 1, 1, NULL)` — MySQL has no partial index.

**`CustomerPayment`**: `number` (per-store `PAY-` sequence from `core.sequences`, integer, rendered by the reader), `customer` (FK, `PROTECT`), `amount`, `method` (`CASH`/`CARD`/`CHEQUE`), `note`, `operator` (FK, `PROTECT`), `at`, `balance_after`. Immutable.

**`CustomerAccountActivity`** (mechanism row added with §1: `charge_account` writes it, `/activity` reads it): `customer` (FK, `PROTECT`), `at`, `kind` (`CHARGE`/`PAYMENT`/`SETTLEMENT`/`REVERSAL`), `amount` (positive, `CHECK`), `direction` (`DEBIT`/`CREDIT`), `balance_after`, `reference` (varchar(64): sale number, `PAY-` number or contribution reference), `payment` (FK, null), `sale_id` (integer, null — a data reference to `sales`). Immutable, indexed `(customer, at)`.

**`CustomerAuditEntry`** extends `AuditBase`.

## 2. Services

| Function | Invariants |
| --- | --- |
| `create(actor, data)` | credit enabled ⇒ limit > 0; initial balance ≤ limit, only at creation; audit |
| `update(actor, customer, data, reason)` | limit changes require a reason; limit ≥ current balance; optimistic lock |
| `archive(actor, id, reason)` | **refused while `credit_balance != 0`** with the PRD's message; the owner cannot be archived while flagged |
| `set_owner(actor, id)` | **refused when another active owner exists**, naming it (PRD §3.2); otherwise enables the credit profile (prefill from the default when off) and audits, in the same transaction |
| `clear_owner(actor, id)` | refused while the owner charge balance or any contribution's unapplied remainder is non-zero (PRD §3.3); locks the customer row first, then reads inventory's remainder |
| `charge_account(customer_id, amount, sale)` | `select_for_update`; rejects when `available < amount`; increments balance; writes an account-activity row referencing the sale |
| `release_credit(customer_id, amount, reversal)` | reverses **up to the outstanding balance**; returns `(credited, remainder_to_cash)`; never drives the balance negative |
| `record_payment(actor, customer_id, amount, method, note)` | `0 < amount <= balance`; decrements; allocates the next `PAY-` number inside the transaction; `Idempotency-Key` `customers.payment` |
| `owner_panel(id)` · `owner_balance()` | the owner panel's read: the charge balance, plus inventory's contribution rows, settlement history and unapplied total as DTOs — this app never joins inventory's tables (README §2.1 rule 2) |
| `apply_settlement_credit(amount, reference, operator)` | called by `inventory.services.settle_contribution` **after it locks the contribution row**; locks the owner row, refuses `amount > credit_balance`, decrements, bumps `version` and writes one `SETTLEMENT` activity row; manager/admin only, no cash-out |
| `cash_payments_in_session(start, end)` | the `close → customers` read: `CASH` payments in the half-open window, as `{count, total}` (PRD §4.5) |

`release_credit` is the only function Sales calls during a void or return; it returns both numbers so the caller can allocate the remainder to cash (PRD §9.4/§10.4).

## 3. Numbering

Format: `PAY-` + 6-digit zero-padded integer, allocated by `core.sequences.next_number('payment')` inside the payment transaction. Customers does **not** import `sales` for a number any more — the counter lives in the shared kernel, which is what breaks the old sales ↔ customers cycle.

## 4. API

| Method | Path | Notes |
| --- | --- | --- |
| `GET/POST` | `/api/customers` | 25/page; search name; filters status/owner/credit |
| `GET/PATCH` | `/api/customers/{id}` | detail; optimistic locking |
| `POST` | `/api/customers/{id}/archive` · `/restore` · `/owner` | reason where the PRD requires; the owner action takes `{"owner": true\|false}` and sets or clears the flag |
| `GET/POST` | `/api/customers/{id}/payments` | list + record a payment |
| `GET` | `/api/customers/{id}/activity` | time-ordered ledger with running balance; newest first by default, `?order=asc` for reconciliation |
| `GET` | `/api/customers/{id}/audit` | append-only customer master history, one row per changed field; manager/admin only (PRD §6.6, §9) — row added with §4 |
| `GET` | `/api/customers/{id}/owner` | owner panel: charge balance, unapplied contribution remainder, contributions and settlement history (PRD §3.5) — row added with §4; the flag action is `POST` on the same path |
| `GET` | `/api/sales-manager/customers/{id}/purchases` | completed sales, paginated — served by the `sales` app's read-only surface (`sales.services.purchases_for_customer`); the path moved off `/api/customers` so no customers → sales edge is added beside the declared sales → customers one (§4 note below, spec/README §2.1 rule 6) |
| `GET` | `/api/customers/search?q=` | the till's F2 modal: name only, ~20 results, credit hint |

**Why the purchases row moved.** The history is a read of `sales`' tables, and `customers` already
receives a declared edge from `sales` (`charge_account`, `release_credit`, `get`). Serving the same
read from `customers` would make the pair two-way, which spec/README §2.1 rule 6 allows only where
it is named — the owner contribution edge is the sole exception. So the route lives on the
sales manager's surface and `customers.services` stays a callee, never a caller, of `sales`.

`POST /api/contributions/{id}/settle` lives in inventory (inventory.md §7): it locks the
contribution row, calls `apply_settlement_credit`, and is manager/admin only with
`Idempotency-Key` scope `inventory.settlement`.

## 5. Frontend

Customer list/detail (header, credit profile, activity, purchase history, owner panel), the search modal used by the till, and the pay-on-account form with its `PAY-` receipt view.

## 6. Tests

| Invariant | Test |
| --- | --- |
| Balance floor/ceiling | charge over available credit → 422; check constraint blocks a direct negative write |
| Archive with balance | blocked with the exact message; allowed at zero |
| Single owner | setting a second owner is refused, naming the current owner; setting the flag enables the credit profile in one transaction |
| Payment | `PAY-000001`; amount > balance and ≤ 0 rejected; balance after is exact |
| Credit release | balance 30, reversal 50 → credited 30, remainder 20 to cash |
| Initial balance | accepted only at creation; a later PATCH cannot set it |
| Concurrency | two payments on one customer serialise; two charges cannot both pass the limit |
| Authority | cashier can record a payment and read everything, cannot edit/archive/set owner |
| Owner panel | contributions and settlements render; settlement is manager/admin only |
| Settlement | a partial application reduces both the owner balance and the contribution remainder; an over-balance amount is refused with neither side moved; a replayed key answers the first application |
| Cash payments for close | `cash_payments_in_session` counts `CASH` only, inside a half-open window (PRD §4.5) |
| Coupling | `import customers.services` imports no other app's models; cross-app reads go through the caller's named service functions only |

## 7. Decisions where the PRD is silent

| # | Decision | Why |
| --- | --- | --- |
| C1 | A generated-column unique index for the owner flag | MySQL has no partial index; "at most one active owner" is enforced by the database, not a service comment |
| C2 | `PAY-` uses `core.sequences`, not the sales app | the counter is infrastructure; sharing it through a kernel removes a service cycle |
| C3 | `release_credit` returns `(credited, remainder)` | the cash-vs-credit split is a sales decision; customers supplies the number |
| C4 | Customer deletion is impossible | archiving is the only exit, and the balance rule makes it honest |
