# New Customer on-account controls — implementation notes

**Decision this supports:** rework the New Customer form and the customer credit
model so that credit is granted explicitly and per-customer:

1. **Remove the Balance Owed input** from the New Customer form (closes the
   "create a customer already in debt and go around the on-account limit"
   loophole). The computed, ledger-derived `balance` readout stays everywhere
   it is today, and stays non-writable.
2. **Rename reject terminology** `Credit Limit` → **On Account Limit**.
3. **Add an `Allow On Account Charge` toggle + `On Account Limit` field**: the
   On Account Limit input is disabled by default, enabled only when the toggle
   is on, prefilled from a new global default setting, and becomes required +
   must be non-negative when the toggle is on.

**Status:** research → contract for `coder` backend (t_19738add) and `coder`
UI (t_5181248b) tasks, then `qe` tests (t_cfdd7d83) and `reviewer`
(t_89cf3127). No production code written.

**Grounding:** every claim below is `[sourced]` to the repo at
`integration/pos-v1` (HEAD `63748b0`); `[inferred]` is used for the parts the
owner decision requires me to design rather than observe.

---

## Contents

- [1. Current state (every place Balance Owed &amp; Credit Limit are used)](#1-current-state-every-place-balance-owed--credit-limit-are-used)
- [2. Gaps and the new semantics required](#2-gaps-and-the-new-semantics-required)
- [3. Data model contract](#3-data-model-contract)
- [4. API contract](#4-api-contract)
- [5. Backend rules (validation, services, policies, ledger)](#5-backend-rules-validation-services-policies-ledger)
- [6. Frontend contract](#6-frontend-contract)
- [7. Global default On Account Limit setting](#7-global-default-on-account-limit-setting)
- [8. Migration &amp; backward compatibility](#8-migration--backward-compatibility)
- [9. Edge cases](#9-edge-cases)
- [10. Impacted file paths (complete list)](#10-impacted-file-paths-complete-list)
- [11. Recommended test cases](#11-recommended-test-cases)
- [12. Out of scope / notes for reviewer](#12-out-of-scope--notes-for-reviewer)

---

## 1. Current state (every place Balance Owed &amp; Credit Limit are used)

### 1.1 Backend model — `backend/customers/models.py`

`sourced`:

- `Customer.credit_limit = DecimalField(max_digits=12, decimal_places=2, default=0)`
  (line 12). This is the single stored credit-control value today.
- `Customer.balance = DecimalField(max_digits=12, decimal_places=2, default=0)`
  (line 11). It is **derived**, never written by callers: documented in
  `LedgerService` (`backend/customers/services.py:1-8`) and enforced with
  `read_only` in the serializer; the only sanctioned writes go through
  `LedgerService.append` (`services.py:235-298`). The `customer_balance_floor`
  check constraint (models.py:23-25) allows a negative balance only
  (over-payment) and is a backstop, not the primary guard.
- **Terminology already present:** `LedgerEntry` help-text and the
  `customers.can_override_credit` permission label (models.py:112) use the word
  "credit" / "credit limit". These are audit/permission strings; whether to
  reword them is a terminology decision (see §10).

### 1.2 Backend service — `backend/customers/services.py`

`sourced`: the credit **ceiling** lives in `LedgerService._assert_guards`
(lines 201-213): a `direction='credit'` whose projected `new_balance` would
exceed `customer.credit_limit` raises `OverLimitError` unless `approved`
(account exception). It is enforced both in `preflight` (209) and in the
atomic `append` (209) — the API calls `preflight` first and `record_invoice_payment`
re-checks under the row lock, so the ceiling is race-safe.

Also relevant (do NOT block on these — they are fine):

- `can_override_credit(user)` (lines 37-55) — fails closed, grants only to
  superuser / admin role / explicit `customers.can_override_credit` perm.
  Used to compute `account_exception` and the auto-`approved` pay-down.
- `record_invoice_payment` (250-288) — writes the ledger credit, `method='invoice'`,
  `reference=sale.number`.
- `record_pay_down_account` (291-315) — customer settles debt (debit), honours
  a `method`, rejects unapproved negative balance.

### 1.3 Backend API — `backend/customers/views.py` and `urls.py`

`sourced`:

- `CustomerSerializer` (views.py:46-58): `fields = [id, name, phone, balance,
  credit_limit, notes, created_at, updated_at]`; `read_only_fields = ['balance']`.
  **`credit_limit` is writable by any admin; `balance` is always read-only.**
- `CustomerViewSet` (61-113): `perform_create` / `perform_update` / `destroy`
  all require `has_admin_role` (`_assert_admin`, 39-50) → **New Customer is an
  admin-only surface**. `credit_limit` is treated as a privileged policy field
  (docstring 43-44).
- `transactions` action (127-142) returns `sales` + `pay_on_account` + `ledger`
  (reads `balance`/ledger, not `credit_limit`).
- `pay_on_account` action (144-209) records a pay-down.
- Url: `DefaultRouter` registers `''` (urls.py) → `/api/customers/`.

### 1.4 Backend admin — `backend/customers/admin.py`

`sourced`: `CustomerAdmin.list_display = ['name', 'phone', 'balance',
'credit_limit', 'created_at', 'updated_at']`; `readonly_fields = ['balance']`.

### 1.5 Invoicing / credit ceiling consumers (sales)

`sourced`:

- `backend/sales/policies.py:21-35` — `can_invoice_on_account(user, customer)`
  is the single authorization predicate for invoicing a registered customer.
  Today it checks only role (`cashier|manager|admin`) + registered customer;
  **it does NOT consult `credit_limit`** (that ceiling is enforced later in the
  ledger). Docstring line 31 explicitly: "the ceiling stays the only credit
  control."
- `backend/sales/services.py:640-668` (the `complete_sale`/payment path) and
  `backend/sales/views.py:484-490` (the `set_payment` path) both call
  `can_invoice_on_account`, compute `account_exception = can_override_credit(...)`,
  run `LedgerService.preflight(...)` (`services.py:655-663`,
  views.py:514...), and on success record the ledger credit via
  `record_invoice_payment` (`services.py:774`, views.py:587).
- `backend/sales/payments.py:418-455` — `InvoiceProcessor.process_payment`;
  its "credit limit" comment at 438-447 is a **stub** for a real gateway
  decline-code and is not the enforced control. Not a real consumer; leave as-is
  (or reword comment — non-gating).
- Frontend sales screen selector (`frontend/src/SalesPage.tsx:810-815`):
  options render `{c.name} (owes {balance}, limit {credit_limit})`, and
  `availableCredit = credit_limit - balance` (493-494). These are **label and
  calculation** consumers that will need updating for the rename (§6.4).

### 1.6 Reporting

`sourced`:

- `backend/dashboard/services.py` — no `credit_limit` / customer `balance`
  aggregation reported (grep confirms). The only on-account reference is the
  comment at line 43 about "money on account" (invoice tender counts a refunded
  sale) — **this is about recorded invoice payments, not the Customer fields**;
  nothing to change.
- `backend/sales/` Z-report / shift — aggregates payments, not customer
  `balance`/`credit_limit`.
- **Conclusion:** the customer fields `balance` and `credit_limit` are **not**
  part of any reporting aggregate. The rename and the new toggle therefore have
  **zero reporting impact**. `[sourced]` via repo grep.

### 1.7 Frontend New Customer form — `frontend/src/CustomersPage.tsx`

`sourced` (all line refs to this file):

- `Customer` interface (13-22): `balance: string; credit_limit: string;`.
- `CustomerForm` interface (45-51) and `EMPTY_FORM` (62-68): `balance: '0'`,
  `credit_limit: '0'`.
- The create/edit modal form (681-822) renders two inputs side by side
  (750-781): **"Balance owed"** (753-764, a `number` input editable in the
  form) and **"Credit limit"** (767-779, `number, min=0, step=0.01`).
- `handleFormSubmit` (291-346): validates `creditLimitValue < 0` (300-304),
  sends `payload = { name, phone, balance, credit_limit, notes }` (309-315)
  on POST `/api/customers/` or PATCH `/api/customers/{id}/`. Because the
  backend marks `balance` read-only, the submitted `balance` is **ignored on
  write** (it does not round-trip). So the "Balance owed" input today is
  effectively **cosmetic dead UI** — it looks editable but cannot persist.
- `openEdit` (272-282) copies `balance` and `credit_limit` into the form.
- Detail-panel stats (537-583): "**Balance owed**" stat (539-550),
  "**Credit limit**" stat (553-568) with the `credit-meter` and `% used`,
  "**Available credit**" stat (571-582), and `overLimit` notice (585-591).
  These display `selected.credit_limit` / `selected.balance`.
- List-row balance (476-499) shows `formatMoney(customer.balance)`.
- `openPay` pay-on-account modal (824-907) uses `selected.balance` for the
  prefill. Unaffected by the toggle.

> **Result of the current-state pass:** `balance` is consumed in
> CustomersPage (form, stats, list, pay-pre-fill) and SalesPage (selector +
> available credit). `credit_limit` is consumed in CustomersPage (form, stats,
> meter), SalesPage (selector + available credit), the customers serializer,
> admin, and the ledger ceiling. **No reporting consumer exists for either.**

---

## 2. Gaps and the new semantics required (from the owner requirements, t_5dabef7b)

The requirements ask for:

1. **Remove Balance Owed input** from the New Customer form.
2. **Rename `Credit Limit` → `On Account Limit`** terminologically.
3. **`Allow On Account Charge` toggle** + **`On Account Limit` field**:
   - Limit input **disabled by default** when the toggle is off.
   - **Enabled** when the toggle is on, so a manager can enter/adjust an
     explicit limit for trusted customers.
   - **Prefilled** from a new **global On Account Limit** setting on Settings.
4. Rationale: an initial Balance Owed on create is a loophole around the
   on-account limit; prefill-from-global + gating the editable field behind the
   toggle prevents accidental credit exposure.

The logic gaps this creates versus today:

- Today there is **no per-customer on/off switch** distinct from the limit.
  `credit_limit = 0` doubles as "no on-account credit allowed" (any credit
  would exceed 0 → `OverLimitError`), but there's no way to say "allow the
  customer credit generally" without also setting a numeric ceiling, and no way to
  say "this customer may never be invoiced on account" once a limit is set,
  short of setting it back to 0. `[inferred]`
- `can_invoice_on_account` today is **role-only**; a customer with
  `allow_on_account_charge = False` must not be invoiceable even by an
  authorized role. `[inferred]` — the toggle needs a correspondingly authoritative
  gate in the sales/ledger path, not just the form.

### New semantics (the contract)

- **`allow_on_account_charge`** (`BooleanField`, default `False`): whether this
  customer may be invoiced on account at all. `False` = walk-in-equivalent for
  invoicing (still may pay cash/card/split; still may be created/edited/deleted
  by admin). `True` = may be invoiced, **bounded by `on_account_limit`**.
- **`on_account_limit`** (`DecimalField(12,2)`, default `0`): ceiling on the
  running ledger balance for invoice credits, replacing `credit_limit` as the
  value enforced in `LedgerService._assert_guards`.
- **Default values on create:** `allow_on_account_charge` **off**; the On
  Account Limit input **prefilled from the global default setting** but the
  field only submits/enables when the toggle is on. On a fresh DB (global
  default = 0) a new customer is created with `on_account_limit = 0` and the
  toggle off → no on-account credit exposed. `[inferred from requirement
  rationale]`
- **Equivalence with today for existing data:** a customer created today with
  `credit_limit = 100` should migrate to `on_account_limit = 100`; today's
  `credit_limit = 0` should migrate to `allow = False` (equivalently, no
  credit). §8 gives the migration.

---

## 3. Data model contract

Keep the model fields on `Customer` (`backend/customers/models.py`), all with
the existing geometry:

| Field | Type | Default | Meaning / notes |
|---|---|---|---|
| `allow_on_account_charge` | `BooleanField` | `False` | **NEW.** Master on/off for invoicing this customer on account. Not tied to the numeric ceiling. |
| `on_account_limit` | `DecimalField(max_digits=12, decimal_places=2)` | `0` | **NEW name for `credit_limit`.** The numeric ceiling enforced in the ledger. |
| `balance` | `DecimalField(max_digits=12, decimal_places=2)` | `0` | **Unchanged**, still ledger-derived and **read-only** to writes. Do not remove. |

Decision: **rename the column** `credit_limit` → `on_account_limit` (field
rename + migration) rather than adding a second duplicate column.

- Pro: one source of truth; avoids two names for the same policy value; matches
  the terminology requirement exactly; the API/UI references are already few and
  enumerated above.
- Con: touches every `credit_limit` reference (all listed in §10). Those are
  all in-repo and under our control; there is no external consumer
  (`backend/`, `frontend/` only).
- `[inferred]` recommendation. Alternative (keep column name, relabel only) is
  rejected because it leaves `credit_limit`/`on_account_limit` synonyms across
  layers, inviting drift.

`LedgerEntry` stays **untouched** (append-only audit). `PayOnAccount` stays
untouched.

---

## 4. API contract

### 4.1 `CustomerSerializer` (`backend/customers/views.py:46-58`)

- Fields become:
  `['id', 'name', 'phone', 'balance', 'allow_on_account_charge', 'on_account_limit', 'notes', 'created_at', 'updated_at']`
- `balance` stays in `read_only_fields` (still `['balance']`).
- `allow_on_account_charge` writable (admin-only via the view).
- `on_account_limit` writable (admin-only via the view).
- Serializer-level validation (see §5) for the toggle/limit contract so 400s are
  clean and server-authoritative.

### 4.2 Request / response shape

Create (POST `/api/customers/`), admin only:

```jsonc
{
  "name": "Ada",
  "phone": "",
  "allow_on_account_charge": true,
  "on_account_limit": "500.00",
  "notes": ""
  // "balance" is NOT accepted (read-only); "credit_limit" is NOT accepted (renamed).
}
```

Response (and GET list/detail) — note `credit_limit` key is **gone**,
replaced:

```jsonc
{
  "id": 9,
  "name": "Ada",
  "phone": "",
  "balance": "0.00",
  "allow_on_account_charge": true,
  "on_account_limit": "500.00",
  "notes": "",
  "created_at": "...",
  "updated_at": "..."
}
```

- Update: same fields via PATCH `/api/customers/{id}/`; partial updates allowed
  (DRF ModelSerializer partial semantics already used by the UI).
- The toggle/limit rules in §5 make an all-or-nothing create valid but also
  permit toggle-off + omitted limit (defaults `allow=False`, `limit=0`).

### 4.3 Frontend `Customer` / `CustomerForm` interfaces

- `credit_limit: string` → `on_account_limit: string`.
- Add `allow_on_account_charge: boolean`.
- `balance` stays on the display `Customer` interface (it is shown in stats /
  list / Sales selector) but is **removed from the editable form type** and the
  submit payload (it never persisted anyway).

---

## 5. Backend rules (validation, services, policies, ledger)

### 5.1 Validation contract (serializer + service, enforced on write)

Authoritative rules (the server enforces; the UI mirrors for UX):

1. **`on_account_limit` must be non-negative** (≥ 0). Negative → 400
   `On account limit cannot be negative.` Mirror the existing frontend check
   (CustomersPage.tsx:300-304) and the existing service money rules
   (`Decimal`, no floats).
2. **When `allow_on_account_charge` is `False`:**
   - `on_account_limit` is **ignored / forced to `0`** if supplied. (Per the
     requirements: "ignored or cleared when charging is disabled.") The safest
     concrete rule: if toggle off, coerce `on_account_limit` to `0` on write so
     the DB never holds a "limit but no permission" contradiction.
3. **When `allow_on_account_charge` is `True`:**
   - `on_account_limit` is **required** and **non-negative** (rule 1).
     `[sourced: t_19738add body — "limit must be ... required when charging is
     allowed"]`
   - Edge: allow `on_account_limit = 0` with toggle on? Requirement says
     "non-negative, required" — a `0` textually satisfies both. Decide: **allow
     0** (it then means "customer is permitted to owe, but the ceiling enforces
     no credit" — functionally identical to toggle off, harmless), OR
     **require > 0** (cleaner: "allowed implies a usable ceiling"). Recommend
     **keep it non-negative with 0 allowed** to match the task body verbatim and
     avoid splitting existing `credit_limit=0` rows into an invalid state. Flag
     for reviewer. `[inferred]`
4. **`balance` is always rejected as user input.** It stays read-only in the
   serializer; the new form simply stops sending it. No backend removal needed
   beyond not advertising it.

### 5.2 Enforce the toggle authoritatively (not just in the form)

Two places must honor `allow_on_account_charge`, so a crafted request cannot
invoice a toggle-off customer:

1. **`can_invoice_on_account` (`backend/sales/policies.py:21-35`)** — add:
   `if not customer.allow_on_account_charge: return False`. Rationale: this is
   the documented single source of truth for invoicing authorization
   (`policies.py` docstring); the Sales screen and both payment paths already
   route through it. Gate here = the invoice is refused before any ledger work.
2. **`LedgerService._assert_guards` (`backend/customers/services.py:201-213`)**
   — for `direction == 'credit'`, before (or as part of) the ceiling check,
   refuse if `not customer.allow_on_account_charge`. This is the race-safe,
   row-locked backstop so the ledger itself never permits a credit for a
   toggle-off customer even if a caller bypasses the policy. (Pure defense in
   depth — policy already blocks the normal paths.)
   - Message: `This customer is not allowed to be charged on account.`

The credit **ceiling** check continues to reuse the same function, just reading
`customer.on_account_limit` (renamed) instead of `customer.credit_limit`
(`services.py:209-212`). Preflight and append both inherit the change.

### 5.3 What must NOT change

- `can_override_credit` and the account-exception (`approved`) path for
  **over-limit but allowed** customers — unchanged. The toggle only removes the
  *ability to owe at all*; among allowed customers the existing
  over-limit exception flow remains.
- `balance` derivation, `LedgerEntry` integrity, `pay_on_account`, `transactions`
  action, delete-with-ledger guard — all provision of `t_f47e22b3` unchanged.
- Admin-only gating of customer writes and of setting `on_account_limit`.
- Balance-owed readouts in the detail panel, list, and Sales selector.

---

## 6. Frontend contract

### 6.1 New Customer / Edit Customer form (`frontend/src/CustomersPage.tsx`)

1. **Delete the "Balance owed" input** (753-764). No `balance` field on the
   form state, no `balance` in `EMPTY_FORM`, `CustomerForm` interface, `openEdit`,
   or the submit `payload`.
2. **Rename the "Credit limit" label** → **On Account Limit** (767). Keep the
   `number` input with `min="0"`, `step="0.01"`.
3. **Add the "Allow On Account Charge" toggle** (checkbox/toggle) before/above
   the limit field. New form state: `allow_on_account_charge: boolean`.
4. **Conditional enablement:**
   - Toggle off (default): the On Account Limit input is `disabled` and not
     submitted (or submitted as `0`).
   - Toggle on: the input is enabled, required for submit, and validated
     non-negative.
5. **Pre-populate On Account Limit** on a **create** from the global default
   setting (§7): when the user toggles on for a *new* customer, the field fills
   with the global default (formatted); the manager may edit it. On **edit**,
   `openEdit` should prefill the input with the customer's current
   `on_account_limit` only when `allow_on_account_charge` is currently true
   (else leave disabled + empty per 4).
6. **Submit payload** changes shape:
   `{ name, phone, allow_on_account_charge, on_account_limit, notes }` (no
   `balance`, no `credit_limit`). When toggle off, send `on_account_limit: 0`
   (server also coerces; belt-and-braces).
7. **Client-side validation** (mirrors server):
   - toggle on ⇒ limit required and `>= 0` (reject negative with a message,
     replacing the existing `creditLimitValue < 0` check at 300-304).

### 6.2 Detail panel stats (537-591)

- Rename the "**Credit limit**" stat label (553) → "**On Account Limit**",
  update the `credit-meter`/`% used` and `availableCredit` math to read
  `selected.on_account_limit`.
- Optionally, when `allow_on_account_charge` is false, render the limit stat as
  "Not allowed" / "Charging not enabled" rather than a numeric bar (a nice-to-have
  clarity improvement; the numeric `formatMoney(on_account_limit)` still shows 0).
- Keep "Balance owed", "Available credit", and the over-limit notice; retitle
  `overLimit` only if `allow_on_account_charge` is true (otherwise the customer
  can't owe on account anyway).

### 6.3 Interfaces + empty form

- `Customer`: `credit_limit` → `on_account_limit`, add `allow_on_account_charge`.
- `CustomerForm`: drop `balance`, rename `credit_limit`, add the toggle.
- `EMPTY_FORM`: `{ name:'', phone:'', allow_on_account_charge:false,
  on_account_limit:'0', notes:'' }`.

### 6.4 Sales screen (`frontend/src/SalesPage.tsx`)

`sourced` and required because the API response key change breaks the selector:

- Line 493-494: `availableCredit = on_account_limit - balance`.
- Line 814-815 option text: `{c.name} (owes {balance}, on-account limit {on_account_limit})` (reword from "limit {credit_limit}").
- **Decide:** when a customer has `allow_on_account_charge = false`, their
  option should either be omitted from the invoice-only selector or disabled
  with a hint (e.g. "not allowed on account"). Since `can_invoice_on_account`
  now returns False for them, selecting them would produce a 403/400. Cleaner to
  **disable the option** (`Some customers can't be invoiced on account; ...
  Ask an admin to enable on-account charging.`). Flag for reviewer; `[inferred]`.

### 6.5 Accessibility

- Toggle = a real `<input type="checkbox">` (or a toggle button with
  `aria-checked`) with a proper `<label>`. The limit input `disabled`/`required`
  state must be reflected (`aria-disabled`, visible label "On Account Limit").
  Match existing `CustomersPage.css` conventions; the page already uses labelled
  fields.

---

## 7. Global default On Account Limit setting

Requirements: "Pre-populate the On Account Limit input with the default value
configured in the global On Account Limit setting on the Settings page."
`sourced` for the mechanism — see the default-target-margin building blocks
(`backend/business/services.py`, migrations `0004_appsetting` seeding,
`backend/business/settings_urls.py` → `/api/settings/pricing/`,
`frontend/src/SettingsPage.tsx` pricing tab, `frontend/src/pricingSettings.ts`,
`frontend/tests/unit/pricingSettings.test.ts`).

`[inferred]` extension along the identical pattern:

- **Model:** reuse `business.AppSetting` key `default_on_account_limit`
  (`CharField key`, `TextField value`). **No new table.**
- **Backend service** (`backend/business/services.py`): add
  `DEFAULT_ON_ACCOUNT_LIMIT_KEY = 'default_on_account_limit'`,
  `DEFAULT_ON_ACCOUNT_LIMIT = Decimal('0')` (fresh install = no default credit),
  plus `normalize_on_account_limit(raw)` (non-negative Decimal, ≤2dp),
  `get_default_on_account_limit()`, `set_default_on_account_limit(raw)` —
  mirroring the margin functions exactly (lines 28-66).
- **New settings endpoint:** add
  `path('on-account/', views.on_account_settings_view, ...)` to
  `backend/business/settings_urls.py` → `GET/PATCH /api/settings/on-account/`
  returning `{ "default_on_account_limit": <number> }`. GET accessible to any
  authenticated role (the New Customer form is admin-only anyway, but the
  margin GET precedent is role-open); PATCH manager/admin-only, mirroring
  `pricing_settings_view` (`business/views.py:86-118`). Unknown-key and
  required-key validation copied from that view (91-101). Reject negative /
  malformed values with a clean 400.
- **Migration** (`backend/business/migrations/0005_...`): `RunPython`
  `get_or_create` the row to paste the default, exactly like
  `seed_pricing_defaults` in `0004_appsetting.py`.
- **Frontend settings page** (`frontend/src/SettingsPage.tsx`): a new field in
  Settings — recommend a new "Customers" (or extend the **Pricing** tab) input
  labelled "**Default On Account Limit**" with the same save/dirty/
  leave-page-warning behaviour as the margin input (260-280).
- **Frontend helper** (`frontend/src/onAccountSettings.ts`, mirroring
  `pricingSettings.ts`): parse/format + `defaultOnAccountLimitFromSettings`.
- **CustomersPage prefill:** on create, read `GET /api/settings/on-account/`
  (or a reusable settings fetch) and, when the user flips the toggle on,
  prefill `on_account_limit` with the global default.

---

## 8. Migration &amp; backward compatibility

### 8.1 Customers migration (`backend/customers/migrations/0005_...`)

Operations:

1. `RenameField` `Customer.credit_limit` → `on_account_limit`
   (column renamed; existing decimal values preserved).
2. `AddField` `Customer.allow_on_account_charge` `BooleanField(default=False)`.
3. `RunPython` backfill, forwards:
   - `allow_on_account_charge = True` **iff** `on_account_limit > 0` (today's
     `credit_limit > 0` ⇔ the customer had usable credit). Customers whose
     limit was `0` become `allow_on_account_charge = False` (no credit), which
     matches "no credit" semantics already implied by a 0 ceiling.
   - Leave `on_account_limit` values as the old `credit_limit` (preserved by the
     rename).
   - Reverse (un-seed): set `allow_on_account_charge = on_account_limit > 0`
     back is lossless for the flag, and `credit_limit` is restored by the
     reverse `RenameField`; values preserved. Flag as reversible.
4. **Migration ordering:** the business `AppSetting` default row (0005 there) is
   independent — no cross-app dependency needed; each app migrates on its own.

> **Compatibility guarantee:** every pre-existing customer keeps its exact
> numeric limit, and only customers who had a positive limit become
> on-account-chargeable. A customer with `credit_limit = 0` today is
> equivalent to a new customer with the toggle off, so no behavior regresses.

### 8.2 API backward compatibility

- **Breaking (intended):** `credit_limit` is removed from the payload/response.
  Because the app and its tests are entirely in-repo and the serializer is the
  only writer, this is safe — but the `SalesPage` and any persisted client
  must be updated in the same change set (§6, §10) to avoid a selector that
  reads an undefined key.
- **Not breaking:** `balance` was already read-only and is simply no longer
  forwarded by the form. `id/name/phone/notes` unchanged. Consumers that only
  read `balance` keep working.

---

## 9. Edge cases

1. **Toggle on, limit omitted** from the payload → serializer requires it
   (400 `on_account_limit: required`). UI prevents this by making the field
   required when on.
2. **Toggle on, limit = 0, customer tries to invoice** → toggle says allowed,
   ceiling says no credit (`OverLimitError` for any > 0 credit). Functionally
   an allowed-but-empty account; a manager must raise the limit. Acceptable per
   §5.1 rule 3 (0 allowed). Reviewer decides whether this should instead be
   blocked at the serializer (limit > 0 when on).
3. **Toggle off, stale payload sends `on_account_limit`** → coerced to 0
   (§5.1 rule 2). No contradiction stored.
4. **Toggle off customer selected as invoice in the UI** → option disabled +
   `can_invoice_on_account` False → clean refusal, cart/sale intact
   (existing UX contract in `docs/cashier-invoice-permission.md`).
5. **Rename ripple:** any code/test still referring to `credit_limit` after the
   rename must be updated (full list §10). Global grep in the final change set
   must return zero non-migration hits for `credit_limit`.
6. **Existing customer with positive limit but balance already over it** →
   unchanged; still requires an account exception to over-invoice.
7. **Balance Owed creation loophole closed:** new customers always start at
   `balance = 0` (ledger-derived); the removed input cannot seed debt.
8. **Zero-limits fresh install:** global default `default_on_account_limit = 0`
   ⇒ first customer's prefilled limit is 0; a manager must edit it before any
   credit. Safer than defaulting to a nonzero number.
9. **`on_account_limit` precision:** Decimal, 2dp, no float in the service
   path — reuse `LedgerService.coerce_amount`-style money handling / the
   `normalize_on_account_limit` in business.services for the setting.
10. **Leading/trailing whitespace / blank** on `on_account_limit` — reject blank
    when required; when toggle off, blank is coerced to 0 (not an error).

---

## 10. Impacted file paths (complete list)

Backend (rename `credit_limit` → `on_account_limit` + add toggle):

| File | Change |
|---|---|
| `backend/customers/models.py` | Rename field; add `allow_on_account_charge` (line 12 area). |
| `backend/customers/views.py` | `CustomerSerializer` fields + write/validation (46-58); keep `balance` read-only. |
| `backend/customers/admin.py` | `list_display` rename + add `allow_on_account_charge` (line 9). |
| `backend/customers/services.py` | `_assert_guards` reads `on_account_limit` (209-212) + toggle gate (credit) + messages. |
| `backend/customers/migrations/0005_*.py` | RenameField + AddField + backfill (new). |
| `backend/sales/policies.py` | `can_invoice_on_account` requires `allow_on_account_charge` (21-35). |
| `backend/sales/services.py` (655-663), `backend/sales/views.py` (514, 587) | Doc/comments referencing the ceiling (code already calls `service`); cosmetic if the service name it calls is stable. |
| `backend/sales/models.py:642` | Comment reference to on-account predicate (cosmetic). |
| `backend/sales/payments.py:438,447` | Stub comment "credit limit" — non-gating; optional reword. |
| `backend/business/services.py` | New on-account-limit setting accessors (mirror lines 28-66). |
| `backend/business/views.py` | New `on_account_settings_view` (mirror 86-118). |
| `backend/business/settings_urls.py` | New route `on-account/`. |
| `backend/business/migrations/0005_*.py` | New: seed `default_on_account_limit`. |

Tests to update (rename + new behaviours): `backend/customers/tests.py`
(uses `credit_limit` at 23,33,134,187,217,225,233), `backend/customers/test_migration_0003_...py`
(factory arg `credit_limit=` at 63,66,345), `backend/tests/test_ledger_integrity.py`
(`CreditLimitTests` 300-381 constructs `credit_limit=D(...)`), `backend/tests/sales/*`
(any customer fixtures using `credit_limit`), `backend/tests/sales/conftest.py`.

Frontend:

| File | Change |
|---|---|
| `frontend/src/CustomersPage.tsx` | Form remove Balance input + rename label + add toggle + conditional enablement + prefill + payload; `Customer`/`CustomerForm`/`EMPTY_FORM`; stat labels/meter. |
| `frontend/src/CustomersPage.css` | Optional styles for the toggle / disabled input / answer. |
| `frontend/src/SalesPage.tsx` | `credit_limit` → `on_account_limit` (493-494, 814-815); disable toggle-off options (493-495, 810-815). |
| `frontend/src/SettingsPage.tsx` | New "Default On Account Limit" field (+ tab decision). |
| `frontend/src/onAccountSettings.ts` | New helper (mirror `pricingSettings.ts`). |
| `frontend/tests/unit/*` | `salesPage.test.tsx` (selector/available credit) + new form tests. |

Docs / non-code (update terminology; non-gating but keep in sync):

- `docs/cashier-invoice-permission.md`, `docs/runbooks/cashier-invoice-runbook.md` (lines 11,19,31-32),
  `README.md:37`, `SPEC.md:21,37-38,59,62-63` (references kept; describe new toggle),
  `CHANGELOG.md` (new Unreleased entry), `prototype/pos-customers.html`
  (lines 24,57-58 — static prototype; optional).

**Not impacted:** dashboard/reporting services (no customer-field aggregates),
`PayOnAccount`, `LedgerEntry`, session/backup/inventory/suppliers modules.

---

## 11. Recommended test cases

### Backend (customers + ledger + sales policy)

1. Create customer toggle off ⇒ `allow_on_account_charge=False`,
   `on_account_limit=0`; `balance` stays `0.00` (no loophole).
2. Create toggle on + `on_account_limit=500` ⇒ persisted; response shape has
   `allow_on_account_charge`/`on_account_limit`, **no `credit_limit`**.
3. Toggle on + negative limit ⇒ 400.
4. Toggle on + limit omitted ⇒ 400 (required).
5. Toggle off + limit `999` sent ⇒ coerced to `0` (ignored/cleared).
6. Non-admin write still 403 (both `create` and `update`) — `credit_limit`
   branch of the existing `CustomerAuthorizationTests` re-pointed at
   `on_account_limit` / `allow_on_account_charge`.
7. `can_invoice_on_account`: toggle-off customer → False for every invoicing
   role; toggle-on → True (update `test_invoice_permissions_qe.py`).
8. Invoice ledger credit on toggle-off customer (via `set_payment` and via
   `complete_sale` path) → rejected, `balance`/ledger unchanged.
9. Invoice on allowed customer at exactly the limit → allowed
   (update `CreditLimitTests` to `on_account_limit`); one cent over → `OverLimitError`;
   admin `account_exception` still authorizes over-limit for an **allowed**
   customer (unchanged flow).
10. Migration backfill: existing `credit_limit=100` → `on_account_limit=100`,
    `allow=True`; `credit_limit=0` → toggle False.
11. Settings: `GET /api/settings/on-account/` returns the stored default; PATCH
    persists; negative / malformed → 400; fresh DB seeds `0`.

### Frontend (CustomersPage / SalesPage)

12. New form has **no** "Balance owed" input.
13. Toggle off ⇒ limit input disabled, not required; create submits
    `allow_on_account_charge:false, on_account_limit:0`.
14. Toggle on ⇒ limit input enabled + required; negative rejected client-side.
15. Toggle on prefills `on_account_limit` from the global default (create).
16. Edit: toggle on prefills the customer's stored limit; toggle off shows the
    field disabled/blank.
17. Submit payload contains no `balance`/`credit_limit` keys.
18. Stat panel label reads "On Account Limit"; meter uses
    `on_account_limit`; a toggle-off customer shows "not allowed" hint (if the
    chosen UX).
19. SalesScreen selector shows `on_account_limit`; toggle-off customers are
    disabled / flagged; `availableCredit = on_account_limit - balance`.
20. Regression: existing customer create/delete/pay-on-account/transactions
    all still pass with the new fields present.

---

## 12. Out of scope / notes for reviewer

- **Reporting:** intentionally untouched — confirmed the customer fields are
  not aggregated anywhere.
- **`on_account_limit=0` with toggle on:** allowed (matches task body
  "non-negative"); reviewer may choose to require > 0 for stricter hygiene and
  should record that decision before coder implements.
- **Sales-screen toggle-off customer rendering:** recommendation is disable +
  hint (not hide), so cashiers can still see the customer exists. Reviewer to
  confirm.
- **Settings placement:** "Customers" vs "Pricing" tab — pick before UI work.
- **Permissions:** the admin-only gate on creating customers AND setting the
  limit is unchanged; the toggle is an admin-controlled field on an admin-only
  form. No new permission is introduced. `can_override_credit` remains the
  over-limit exception authority.
