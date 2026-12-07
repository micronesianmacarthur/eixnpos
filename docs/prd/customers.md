# Customers — Product Requirements Document

## Status

- **Status:** Draft for review
- **Date:** 2026-12-05
- **Owner:** Product / Engineering
- **Related:** [`../base.md`](../base.md), [`inventory.md`](inventory.md), [`sales.md`](sales.md), [`users.md`](users.md), [`../spec/customers.md`](../spec/customers.md) (implementation spec)
- **Back-office area:** Customers

## Purpose

Define the v1 Customers capability for the POS web app: customer records and purchase history, customer credit profiles, the single owner account, On Account balances, "Pay on account" payments with display-only payment receipts, and the owner contribution settlement UI.

This PRD is the source for planning and implementation of the Customers area. Anything not listed here is out of scope unless added explicitly.

## Problem

The business currently runs on paper. Without a Customers capability, the app cannot:

- keep a reliable record of customers and their purchase history;
- extend credit through the On Account tender without losing track of who owes what;
- maintain the single owner account and its charge balance;
- let staff pay down customer debt when a manager is not present;
- show the owner's contributions and apply them against the owner charge balance;
- resolve a customer correctly in historical sales after the record is archived.

## Goals

- Provide trustworthy customer records with search and purchase history.
- Provide a customer credit profile (limit + running balance) that powers On Account sales.
- Enforce exactly one active owner-marked customer and expose the owner charge balance and history.
- Provide a "Pay on account" action, usable by staff, that records an immutable payment and displays a receipt on screen.
- Provide the owner contribution/settlement UI, backed by the Inventory-owned contribution and settlement records.
- Keep every financial movement auditable and every posted record immutable.

## Non-goals (v1)

- Onboarding/setup wizard (recorded as a v1 non-goal in [`../base.md`](../base.md)).
- Customer hard delete, duplicate merge, bulk CSV import.
- Search by email/phone (name search only in v1).
- Payment reversal/correction, credit cash-out/refund, or store credit for overpayment.
- Multiple owner accounts or multi-owner equity.
- Receipt printing (payment receipts are displayed on screen only, like sale receipts).
- Customer statements, PDF/export, loyalty/favorites, marketing fields.
- Supplier accounts payable (out of scope; supplier master records are [`suppliers.md`](suppliers.md); general customer credit/receivables **are** in scope via credit profiles and On Account).
- Barcode/scanning, receipt printer, cash drawer, or other POS hardware.
- Inline customer creation from the sale screen.

## Users and permissions

| Role | Customer list/detail | Create/edit/archive/restore | Set/clear owner flag | Change credit limit/profile | Pay on account | Apply owner settlement | View audit trail |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Manager/Admin | Yes | Yes | Yes | Yes | Yes | Yes | Yes |
| Cashier | Yes (view-only) | No | No | No | Yes | No (view-only panel) | No |

Notes:

- Cashiers may view the customer list, customer detail, credit balance/available credit, purchase history, account activity, and the owner panel (contributions, settlements, remainders) but cannot modify any of them.
- "Pay on account" is available to both roles so staff can settle customer debt when no manager is present. Cheque as a payment method remains manager/admin-only (see Sales cheque gate).
- Owner contribution settlement is manager/admin-only, matching Inventory PRD §6.4.
- **Cross-PRD amendment:** the Sales PRD permission table now grants Cashier **View receipts = Yes (view-only)**. Cashiers can view receipts but cannot edit, void, or delete them. This PRD relies on that amendment for customer purchase-history drill-through.

## Definitions

| Term | Meaning |
| --- | --- |
| **Customer** | A person or business record owned by the Customers app. Has a name and optional contact details; may be active or archived. |
| **Customer credit profile** | The `credit_enabled` flag plus `credit_limit` and `credit_balance` on a customer. Used by On Account sales. Any customer may have one. |
| **Credit limit** | Maximum outstanding balance a customer may carry. Money, 2dp, > 0 when the profile is enabled. |
| **Credit balance** | Amount currently owed by the customer. Money, 2dp, always `0 <= balance <= credit_limit`. |
| **Available credit** | `credit_limit - credit_balance`. Never negative. |
| **On Account** | A tender that charges the sale amount to the selected customer's credit balance instead of taking immediate payment. Defined in the Sales PRD. |
| **Owner account** | The single active Customer record flagged as owner. It is a customer with a credit profile like any other; its credit balance is the owner charge balance. |
| **Owner charge balance** | The credit balance of the owner-marked customer: amounts charged to the owner account and not yet settled. |
| **Owner contribution** | A record that the owner personally funded part or all of a receipt cost. Owned by Inventory, created during receiving. |
| **Settlement/Application** | An explicit confirmed action that applies an owner contribution (fully or partially) against the owner charge balance. Owned by Inventory, actioned from the Customers owner panel. |
| **Pay on account** | A back-office payment record that reduces a customer's credit balance. Not a sale; no cart, FIFO, or sale receipt. Produces a display-only payment receipt. |
| **Payment receipt** | Display-only confirmation of a "Pay on account" payment, with its own per-store `PAY-` reference number. |
| **Walk-in / No customer** | The implicit default when no customer is attached to a sale. |
| **Archived customer** | A customer hidden from new-sale selection but still resolvable by historical records. Never hard-deleted. |

## Functional requirements

### 1. Customer records

#### 1.1 Fields

A customer shall have, at minimum:

| Field | Required | Notes |
| --- | --- | --- |
| Name | Yes | Human-readable customer name. Non-empty after trimming. |
| Email | No | Validated as an email address when provided. |
| Phone | No | Free text. |
| Address | No | Single free-text multiline field. |
| Status | System | Active / Archived. Default Active. |
| Owner flag | No | Boolean, default off. At most one active owner-marked customer. |
| Credit enabled | No | Boolean, default off. |
| Credit limit | Conditional | Required (> 0) when credit enabled. Money 2dp. |
| Credit balance | System | Money 2dp, default 0. Always `0 <= balance <= credit_limit`. |
| Created at / Updated at | System | Timestamps. |
| Version | System | Optimistic-locking token for edits. |

Blank optional fields are stored as empty/null, not placeholder text. There is no customer number/code; the internal id is not displayed as a business identifier.

#### 1.2 Create and edit

- The system shall provide a **Customer create/edit screen** in the Customers area.
- Only Manager/Admin may create or edit customers.
- The create/edit form uses three cards: (1) identity and status, (2) credit profile, (3) contact details.
- Editing writes an audit-trail entry for every changed meaningful field (see §9).
- Editing must not alter historical sales, payment records, audit entries, or Inventory-owned contribution/settlement records.
- Create and edit are protected against double-submit with a server-side idempotency key (create) and optimistic locking (edit, §11).

#### 1.3 Duplicate names

- There is **no hard uniqueness constraint on name**; two real customers may share a name.
- On create or edit save, the system checks for an exact normalized name match (trimmed, case-insensitive) among **active** customers.
- If a match exists, show a **non-blocking warning** ("A customer named 'X' already exists") with a link to view it and a "Create anyway"/"Save anyway" confirmation.
- No fuzzy auto-merge or duplicate-merge UI in v1. Phone/email are not unique.

#### 1.4 Archive and restore

- Customers are **archived, never hard-deleted**.
- Archiving is **blocked while the customer's credit balance is non-zero**. Error: "Cannot archive a customer with an outstanding balance (X.XX)."
- Archiving a **credit-enabled** customer with a zero balance is allowed; the archived record retains its historical data.
- The **owner account cannot be archived while it is flagged owner** (see §3.4).
- Archived customers are **read-only**: no field edits, credit-limit changes, owner-flag changes, or payments.
- Allowed actions on an archived customer: **View** and **Restore** (Manager/Admin only, confirmed, audited).
- Archived customers are excluded from sale-screen search and cannot be attached to a new sale. Historical posted sales continue to resolve them.
- Restore sets status back to Active. Because the owner flag is cleared before archiving, restore can never create a second owner.

#### 1.5 No customer number

- v1 does not generate a human-facing customer code. Receipts and history reference the customer by name.

### 2. Credit profile

#### 2.1 The flag

- `credit_enabled` is a boolean, default **off**.
- When off: credit limit and balance are not used; On Account is unavailable; the credit fields are hidden/disabled in the form. Stored limit is 0 and balance is 0.
- When on: credit limit and balance are tracked and shown.

#### 2.2 Default credit limit

- **App Settings** holds a **global default credit limit** (Money 2dp, must be > 0), set by Manager/Admin during onboarding and editable later.
- New customers with the credit profile enabled inherit this value as their credit limit; Manager/Admin may override it before save.
- Re-enabling a previously disabled profile prefills the limit from the current global default.
- Changing the global default **never retroactively changes existing customers**.

#### 2.3 Initial balance

- An **initial credit balance** may be entered **at customer creation only**.
- Validation: `0 <= initial_balance <= credit_limit`; default 0. Negative values are rejected.
- When the profile is enabled after creation, the balance is 0; no initial-balance entry is offered.

#### 2.4 Invariants

- `credit_balance` must never exceed `credit_limit`, and must never be negative.
- Available credit is computed as `credit_limit - credit_balance` and is never displayed as negative.
- An On Account sale that would push the balance above the limit is rejected (Sales dependency).
- The system must not permit a credit limit below the current balance.

#### 2.5 Enable, disable, and limit changes

- **Enabling** the profile requires a limit > 0 (prefilled from the global default).
- **Disabling** the profile is allowed **only when the balance is 0**. Error: "Cannot disable credit profile while the balance is outstanding."
- On disable, the stored limit is **cleared to 0** and the balance is 0.
- **Lowering the limit** is blocked if the new limit is below the current balance. Error: "Credit limit cannot be lower than the current balance (X.XX)." The limit must also remain > 0 while enabled.
- **Raising the limit** is always allowed.
- Enabling/disabling the profile and changing the limit are Manager/Admin only, confirmed, and audited.

### 3. Owner account

#### 3.1 Single active owner

- V1 supports **exactly one owner account**, enforced as **at most one active owner-marked customer**.
- Enforcement is applied at the service layer inside a transaction and, where the database allows, by a uniqueness constraint. Concurrent attempts cannot create a second owner.
- The system allows **zero or one** active owner; it does not auto-create one.

#### 3.2 Setting the owner flag

- Setting the owner flag on customer B while customer A is already the active owner is **blocked**. Error names the current owner: "A is already the owner account; clear that flag first." No auto-reassignment.
- Setting the owner flag **atomically enables the credit profile** in the same transaction:
  - If the profile was off, enable it, prefill the limit from the global default, and set the balance to 0.
  - If the profile was already on, keep its existing limit and balance.
- Manager/Admin only, with explicit confirmation and an audit entry.

#### 3.3 Clearing the owner flag

- Clearing the owner flag is **blocked while the owner charge balance is non-zero or any owner contribution has an unapplied remainder**.
- Contributions/settlements are tied to the single owner account, so the owner must be fully settled before the flag can move.
- Manager/Admin only, with explicit confirmation and an audit entry.

#### 3.4 Archiving the owner

- The owner account **cannot be archived while flagged owner**.
- Sequence: settle balance and contributions → clear owner flag → archive (if desired).
- Since archiving also requires a zero balance (§1.4), an archived customer never carries debt.

#### 3.5 Owner panel

- The owner's customer detail page includes an **Owner account panel**:
  - owner charge balance (the credit balance);
  - total unapplied contribution remainder;
  - contribution list: amount, receipt link, date, operator, remaining unapplied;
  - settlement/application history: amount, contribution reference, date, operator;
  - **Apply settlement** action.
- The panel is **view-only for Cashier**; only Manager/Admin may apply a settlement.
- The owner is otherwise treated as a normal On Account customer and may also use "Pay on account" (§4).
- No dedicated top-level Owner Account screen; access via the owner customer's detail plus the customer list "Owner only" filter and owner badge.

#### 3.6 Applying a settlement

- Manager/Admin only, explicit confirmation.
- The operator **selects a specific contribution** from the owner panel (default: oldest contribution with remaining > 0).
- Amount: Money 2dp, `> 0`, `<= min(contribution remaining unapplied, owner charge balance)`.
- Partial applications are allowed; each creates an **immutable** application record linked to the contribution.
- Applying reduces the owner charge balance and the contribution's remaining unapplied amount by the same amount.
- No cross-contribution auto-allocation in v1.
- If a contribution exceeds the current owner balance, or the balance is zero, the remainder stays unapplied and may only be applied to future owner charge-balance debits. No cash-out/refund.
- Transactional, row-locked, and idempotent (double-submit protected).
- Contribution creation stays in Inventory during receiving (§6.3); Inventory owns contribution and settlement records. The Customers owner panel calls the Inventory service for reads and for applying settlements; it does not write Inventory data directly.

### 4. Pay on account

#### 4.1 Availability

- Available to **Manager/Admin and Cashier** on active customers with `credit_enabled = true` and `credit_balance > 0`.
- Disabled/hidden when the balance is 0 or the profile is off.
- Not available on archived customers.
- Not available from the sale screen in v1; it is a back-office action on the customer detail page.

#### 4.2 Fields and validation

| Field | Required | Notes |
| --- | --- | --- |
| Amount | Yes | Money 2dp, `> 0` and `<= current credit_balance`. No overpayment. |
| Method | Yes | Cash / Card / Cheque. Cheque is Manager/Admin only. |
| Note | No | Free text. |
| Operator | System | Current logged-in user. |
| Timestamp | System | System time. |
| Payment receipt number | System | Per-store `PAY-` sequence, generated read-only. |
| Balance after | System | 2dp snapshot of the balance after the payment. |

- Validation is server-side; client-side validation is additive.
- Failed submission preserves entered values and shows inline errors.

#### 4.3 Effect

- Reduces `credit_balance` by the payment amount inside a database transaction with row locks.
- Writes an immutable payment record (customer, amount, method, note, operator, timestamp, payment receipt number, balance after, idempotency key).
- Does **not** create a sale, cart, FIFO movement, or sales receipt.
- Protected against double-submit/idempotent replay.
- Payments are immutable: no reversal/correction in v1 (deferred).

#### 4.4 Payment receipt (display-only)

- A successful payment shows an **on-screen payment receipt** (no printing in v1).
- Receipt shows: payment receipt number (`PAY-NNNNNN`), date/time, customer name, amount, method, operator, optional note, and remaining balance after payment.
- The payment receipt is retrievable later from the account activity row (view-only).
- Payment receipts are not sale receipts and do not affect sale numbering.

#### 4.5 Reporting for Close

- Payments received are reported to Close by method as **payments received**, separate from sales takings; cash payments increase the drawer's expected cash ([`close.md`](close.md) §4.1).
- They appear in the customer's account activity and in the owner panel where applicable.

### 5. Customer list

- Search by **name** (partial, case-insensitive, debounced).
- Filters: status (Active / Archived / All), owner only, has credit profile.
- Sort: Name A–Z (default), Last updated, Balance.
- Primary action: **New customer** (Manager/Admin only).
- Pagination: 25 rows per page.
- Default view: Active customers only.

| Column | Notes |
| --- | --- |
| Name | Owner badge shown when flagged. |
| Email / phone | Secondary contact. |
| Credit limit | 2dp; "—" when credit is disabled. |
| Balance | 2dp; "—" when credit is disabled. |
| Available credit | 2dp; never negative; "—" when credit is disabled. |
| Status | Active / Archived. |
| Actions | View · Edit · Archive / Restore (role-gated). |

- Archived customers appear only under the Archived/All filter.
- Archive requires confirmation and is blocked by §1.4.
- Empty state: "No customers yet — create your first customer."
- Zero search results: "No customers match your search."

### 6. Customer detail

Cards, top to bottom:

1. **Header** — name, owner badge, active/archived status, contact details, created/updated timestamps. Actions: Edit, Archive/Restore, Set/Clear owner flag (role-gated).
2. **Credit profile** — enabled state, credit limit, current balance, available credit, On Account eligibility (`enabled && available > 0`). "—" when disabled.
3. **Owner account panel** — only when the owner flag is set; contents and permissions per §3.5.
4. **Account activity** — only when credit is enabled; chronological ledger:
   - On Account charges from completed sales (date, sale number, +amount);
   - payments from "Pay on account" (date, method, −amount, payment receipt link);
   - owner contribution settlements (owner only; date, contribution ref, −amount);
   - running balance after each entry.
   Newest first, paginated, date-filterable. Cashiers see this view-only.
5. **Purchase history** — all completed sales with this customer attached: date/time, sale number, operator, line count, grand total, tender methods, status (including voided and returned). Paginated (25/page), date-filterable. A row opens the receipt view (cashiers may view it view-only per the cross-PRD amendment). Walk-in sales never appear.
6. **Audit trail** — Manager/Admin only; entries per §9.

- Summary line where useful: purchase count and lifetime total.
- Customer credit balance and available credit are shown inline, matching the Sales sale-screen display.

### 7. Customer search (sale integration)

- F2 on the sale screen opens the **customer search modal** (Sales owns the sale-screen shell; Customers owns the data/contract).
- Search matches **name only** (partial, case-insensitive, debounced); blank shows nothing.
- Results cap at ~20 and show: name, contact hint, credit eligibility, available credit.
- Selecting a customer closes the modal and attaches the customer to the sale. "Walk-in / No customer" is the implicit default.
- Customer attachment is optional for cash/card/cheque sales; **On Account requires** a credit-enabled customer with available credit > 0.
- Attaching/changing a customer is allowed at any point before completion.
- Archived customers are excluded from search and are not selectable for a new sale.
- When an On Account sale completes, Sales increases the customer's credit balance transactionally, capped by available credit; the owner flag means that balance is the owner charge balance.

### 8. Sale attachment rules

- Carts are not persisted, so there is no draft state to attach a customer to (ADR 0006); a customer is attached to the sale in progress and recorded at completion.
- On **completion attempt** with an archived customer attached, block with: "Customer is archived — select an active customer or use Walk-in."
- On Account tender is unavailable for an archived customer.
- Completed sales keep the archived customer link and still render in history and on the receipt.

### 9. Audit trail

- Customer master changes write an immutable audit entry: customer, actor, timestamp, action (create/edit/archive/restore/owner-flag/credit-change), field, old value, new value, reason.
- One entry per changed field.
- Reason is **required** for owner-flag changes and credit-profile/limit changes; optional for name/contact edits.
- Payment and settlement records are themselves immutable and separately auditable; they do not require customer-audit entries for balance effects.
- Audit trail is viewable by Manager/Admin only; never editable.

### 10. Validation and errors

- All required fields validated server-side; client-side validation is additive.
- Inline errors near the offending field; entered form state is preserved on failure.
- Example validations:
  - Name required;
  - Email format when provided;
  - Credit limit > 0 when enabled;
  - `0 <= initial balance <= credit limit` (creation only);
  - Limit cannot be lowered below balance;
  - Credit cannot be disabled while balance ≠ 0;
  - Only one active owner; clearing owner blocked while balance/unapplied contributions exist;
  - Archive blocked while balance ≠ 0 or while owner flag is set;
  - Payment amount `> 0` and `<= balance`;
  - Settlement amount `> 0` and `<= min(contribution remaining, owner balance)`;
  - Cheque method manager/admin only.
- Dangerous/irreversible actions (archive, restore, owner-flag set/clear, credit-profile/limit change, payment, settlement) require explicit confirmation.

### 11. Concurrency and idempotency

- Customer edits use **optimistic locking** via a version/`updated_at` token. If the record changed after the form loaded, reject with "This customer was updated by someone else — reload and retry" and do not overwrite.
- Balance-changing operations (On Account charge, "Pay on account", settlement application) run in a database transaction with row locks and cannot lose updates.
- Create, payment, and settlement submissions use server-side idempotency keys to block duplicate submissions.
- Payments and settlements are append-only/immutable.

## UI/UX requirements

- Desktop-first workstation layout (keyboard/mouse/monitor); responsive behavior must not break at smaller widths.
- High-contrast light mode default with dark-mode toggle; same UI tokens as the rest of the app.
- Card-based layout consistent with the Inventory receive screen pattern.
- Customer search is a modal opened by F2 from the sale screen; never a dropdown.
- Visible focus indicator on all interactive elements; mouse fully sufficient for every action.
- Labels/ids on all form fields; focus management and dialog semantics for modals; keyboard-operable controls.
- Clear owner badge and distinct owner panel; immutable posted records are visibly labelled.
- Inline errors near fields; preserve form state on validation failure.
- Loading, empty, and error states for list/detail/panels.
- Payment receipt matches the app UI theme and is clearly marked as a payment receipt (not a sale receipt).

## Data and audit requirements

- Customers-owned models: `Customer` (§1.1), `CustomerPayment` (§4.2), `CustomerAuditEntry` (§9).
- Inventory-owned models referenced via service only: `OwnerContribution`, `SettlementApplication`.
- Sales-owned records referenced via service only: completed sales, On Account tender lines, sale numbers.
- Money is stored as `DECIMAL(12,2)` and rendered as a 2dp string at the API boundary, handled as a 2dp `Decimal` in code, rounding half-up at money boundaries ([ADR 0013](../adr/0013-money-storage.md)). No quantity fields apply to customers.
- Customer master data is editable with an audit trail; edits never rewrite historical records.
- Payments, audit entries, contributions, and settlements are immutable in v1.
- Archived customers remain resolvable by historical sales and payment records.
- Exactly one active owner-marked customer is enforced transactionally.
- Cross-app access goes through public service layers (no importing another app's models internally).

## Dependencies

| Dependency | Why |
| --- | --- |
| Sales | On Account tender and credit check; receipt re-display for purchase-history drill-through; On Account balance updates at completion; **credit reversal on void/return, capped at the outstanding balance, with any excess paid in cash** ([`sales.md`](sales.md) §9.4, §10.4). |
| Inventory | Owner contribution records and settlement/application service; owner account model; single-owner enforcement alignment. |
| App Settings | Global default credit limit; theme tokens. (Role capabilities are fixed in code — see [`../adr/0002-fixed-role-capabilities.md`](../adr/0002-fixed-role-capabilities.md); App Settings does not configure permissions.) See [`app-settings.md`](app-settings.md). |
| Users / RBAC | Manager/Admin vs Cashier permissions; operator identity for audit; cheque gate. See [`users.md`](users.md). |
| Close/Reconciliation | Payments received by method for daily takings. |

## Reporting requirements (v1 minimum)

- **Customer list**: search/filter (name, status, owner, credit profile) with limit/balance/available credit.
- **Purchase history** per customer: posted sales with receipt drill-through.
- **Account activity** per credit-enabled customer: charges, payments, owner settlements, running balance.
- **Owner account**: charge balance, unapplied contribution remainder, contribution and settlement history.
- **Payments received**: by method, for Close/reconciliation, separate from sales.

## Deferred / Future

| Item | Why deferred | Follow-up |
| --- | --- | --- |
| Onboarding/setup wizard | Not a v1 feature; recorded in `base.md` | Onboarding spec |
| Customer merge/dedupe | Not needed for v1 volume | Data hygiene spec |
| Bulk CSV import | Not required for v1 | Migration tooling |
| Email/phone/address search | Name search sufficient for v1 | Search v2 |
| Payment reversal/correction | Append-only posture in v1 | Payments correction spec |
| Credit cash-out/refund, store credit | Not needed for described workflow | Customer credit v2 |
| Multiple owners / equity | Single owner in v1 | Owner capital spec |
| Customer statements / PDF / export | Not required for v1 | Reporting v2 |
| Receipt printing | Hardware out of scope for v1 | Hardware integration spec |
| Inline customer creation at sale | Manager-only creation in v1 | Sale UX v2 |

## Acceptance criteria

1. **Create**: A manager can create a customer with name and optional contact details; blank optionals persist as empty; no customer code is generated.
2. **Duplicate warning**: Creating/saving an active customer with an existing normalized name shows a non-blocking warning and allows "Create anyway".
3. **Credit profile**: A manager can enable a credit profile with a limit prefilled from the App Settings global default; enabling requires limit > 0; initial balance is accepted only at creation and must satisfy `0 <= balance <= limit`.
4. **Invariant**: Balance never exceeds limit or goes negative; available credit never displays negative; lowering the limit below the balance is rejected.
5. **Disable**: Credit cannot be disabled while the balance is non-zero; disabling with balance 0 clears the stored limit; re-enabling prefills from the current global default.
6. **Owner single**: Setting a second active owner is blocked; setting the owner flag atomically enables the credit profile; clearing the owner flag is blocked while the owner balance or any unapplied contribution remainder is non-zero.
7. **Owner archive**: The owner account cannot be archived while flagged owner; archiving any customer with a balance ≠ 0 is blocked.
8. **Archive/restore**: Archived customers are read-only, excluded from sale search, still resolve in historical sales, and can be restored by a manager.
9. **List**: The customer list supports name search, status/owner/credit filters, sorting, and 25-row pagination; owner badge and credit columns render correctly.
10. **Detail**: The detail page shows header, credit profile, owner panel (owner only), account activity (credit enabled), purchase history, and audit trail (manager only), with the correct role gating.
11. **Purchase history**: Only completed sales appear; rows drill through to the sale receipt; cashiers can view receipts view-only.
12. **Account activity**: On Account charges, pay-on-account payments, and owner settlements appear chronologically with a correct running balance.
13. **Pay on account**: Both roles can record a payment > 0 and ≤ balance; the balance is reduced transactionally; an immutable payment record is created; a display-only `PAY-` receipt shows the payment and remaining balance.
14. **Payment immutability**: No payment reversal/correction or overpayment is possible in v1.
15. **Settlement**: A manager can select a contribution and apply a partial/full amount ≤ min(remaining, owner balance); the owner balance and contribution remainder both decrease; no cash-out; the action is transactional and idempotent.
16. **Search integration**: F2 opens name search; archived customers are absent; On Account requires credit enabled with available credit; Walk-in is the default.
17. **Archived customer at completion**: completion with an archived customer attached is blocked with the stated message, On Account is unavailable for them, and completed sales keep the archived link.
18. **Audit**: Manager/Admin can view an immutable audit trail for customer master changes; credit/owner changes require a reason; cashiers cannot view it.
19. **Concurrency**: Concurrent customer edits are rejected with a reload message rather than overwriting; balance operations and payment/settlement submits are idempotent and row-locked.
20. **Permissions**: Manager/Admin can create/edit/archive/set owner/change credit; Cashier are view-only except "Pay on account"; settlement is manager-only; cheque payments are manager-only.
21. **Dependencies**: App Settings exposes a global default credit limit (> 0); Sales increases balances on On Account completion; Inventory supplies contributions/settlements; Close receives payments by method.

## Open questions

None. All previously identified questions are resolved. Any implementation-detail ambiguity should be captured in a follow-up implementation/spec document, not as a PRD open question.
