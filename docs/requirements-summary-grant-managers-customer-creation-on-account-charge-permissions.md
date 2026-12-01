# Requirements Summary — Grant Managers Customer Creation & On-Account Charge Permissions

**Decision (one line).** Manager-tier users gain the ability to create customers and set the **Allow On Account Charge** toggle and **On Account Limit**, enforced consistently server-side (`has_manager_role`) and front-end side (the "+ New customer", Edit, and on-account controls are only offered to manager-tier roles), while `DELETE` stays **admin-only** and the account-level exception `can_override_credit` stays **Admin/superuser-only**.

**Task:** t_d0fa99f4 — Requirements Summary: Grant Managers Customer Creation & On-Account Charge Permissions (parent of t_ebcc1021 / t_ade5b77a / t_a780a116 / t_7536afa8 / t_3729a0cd).
**Status:** implemented on sibling branches (`wt/t_a780a116`, `wt/t_ade5b77a`, `wt/t_7536afa8`), reviewed (comment #307) and approved. **No production code was changed by this summarising task.**
**Baseline:** `integration/pos-v1` (`aaf8a689ff211ea61275ecb57b2ac20991f743c3`) + the four implementation branches; merged onto a common union (`6c94113`).

**Grades.** `[sourced]` = observed in the repo at the baseline; `[inferred]` = reasoned consequence of the code; `[assumed]` = a decision this summary makes for implementers. A requirement statement is prescriptive even when it carries no grade.

---

## 1. Grounding facts (verified against baseline)

- **Roles are a single source of truth in `backend/accounts/roles.py`.**
  `MANAGER_ROLES = ('manager', 'admin')`, `ADMIN_ROLE = 'admin'`, and the predicates
  `has_manager_role(user)` (role ∈ MANAGER_ROLES, or any **superuser**) and
  `has_admin_role(user)` (role == 'admin', or any superuser) live at `roles.py:34–62`.
  `is_staff` alone never grants authority; `apply_role_to_staff` derives it from `role`
  for every write path. `[sourced]` (roles.py:19-82)
- **The *only* backend gate blocking Manager customer writes is**
  `CustomerViewSet._assert_admin()` at `views.py:120–132` (`has_admin_role`),
  called from `perform_create` (:134), `perform_update` (:138) and `destroy` (:142).
  `permission_classes = [IsAuthenticated]` (:118) lets every authenticated user `GET`
  the list; **only `_assert_admin` blocks writes**, and it admitted **admin only**.
  `IsManagerOrAdmin`/`IsAdminRole` live in `accounts/permissions.py:6-33`;
  `frontend/src/auth.tsx:119-130` `RequireRole` is the route guard; `/api/auth/me`
  exposes only `id/username/role/must_change_password`. `[sourced]`
- **The on-account fields live on the customer model, not the viewset.** `allow_on_account_charge`
  + `on_account_limit` persist via `CustomerSerializer` (:55); the serializer enforces the
  pairing (negative limit rejected, limit required when charging is allowed, cleared to `0`
  when disabled) but never touches authorization. `[sourced]`
- **On-account *invoicing* was already Manager-permitted.** `can_invoice_on_account`
  (`sales/policies.py:19,34-56`) admits `{'cashier','manager','admin'}`; per-customer toggle
  enforced in `sales/views.py:490-494`; `LedgerService._assert_guards` ceiling
  (`customers/services.py:198-239`). The **only** Manager-exclusion among on-account controls
  is the **account exception** `can_override_credit` (`customers/services.py:112-130`),
  which already requires superuser/admin/customers.can_override_credit. `[sourced]`
- **Global default is already Manager-writable.** `customer_settings_view`
  (`business/views.py:112-144`) uses `IsManagerOrAdmin`; `GET/PATCH/PUT /api/settings/customers/`
  admits managers. `[sourced]`
- **Frontend was the loose end, not hidden.** `/customers` route is un-gated (`AppRouter.tsx:46`),
  the "+ New customer" button rendered unconditionally (`CustomersPage.tsx:570-572`); the SPA never
  role-gated creation, so the Manager shortfall was **backend-only** (a 403 on save). `[sourced]`

---

## 2. Implementation track  (delivered by the child tasks)

**Backend — required (t_ade5b77a @ a6c6c80).**
- Split the single guard into two by intent:
  - `_assert_manager` (`has_manager_role`) now gates `perform_create`/`perform_update`,
    so a **Manager** can create customers and set `allow_on_account_charge` / `on_account_limit`.
  - `_assert_admin` retained for `destroy`, so **DELETE stays admin-only**.
  - `can_override_credit` **left unchanged** (Manager still denied the over-limit/negative-balance
    account exception) — a deliberate, separate scope decision, per `t_ade5b77a`.
- No model/migration/serializer-validation/sales-policy/ledger change; **Admin behaviour preserved**;
  cashier writes 403 server-side regardless of frontend state. `[sourced]`

**Frontend — required (t_a780a116 @ 8ad3c76).**
- New `frontend/src/roles.ts` mirrors `backend/accounts/roles.py`
  (`MANAGER_ROLES`, `ADMIN_ROLE`, `hasManagerRole()`/`hasAdminRole()`).
- `CustomersPage.tsx`: "+ New customer" and **Edit** (which owns the Allow On Account Charge
  toggle + On Account Limit) only to manager-tier roles; **Delete** admin-only (`hasAdminRole`);
  on-account controls **disabled** for any non-manager; modal limited to two gated openers;
  empty-state copy no longer invites a cashier to create a customer.
- Payload unchanged: `{name, phone, allow_on_account_charge, on_account_limit, notes}` (off ⇒ limit `0`).
- Backend 403 surfaces inside the modal (`role: alert`) and the modal stays open. `[sourced]`

**Tests — required (t_7536afa8 @ 6c94113).**
- 13 new cross-stack RBAC contract tests in `backend/tests/test_customer_rbac_contract.py`,
  pinning the permission matrix (admin create allowed; manager create/toggle/limit allowed;
  cashier denied for create and on-account PATCH), `on_account_limit` boundaries
  (max_digits=12 accepted; 13-digit and 3-decimal rejected; negative via PATCH), and a file-level
  parity contract between `frontend/src/roles.ts` and `backend/accounts/roles.py` + the viewset guard shape.
- Manager matrix + guard contract + max-digit boundary: reverting `views.py` fails 4/13;
  reverting the frontend files fails all 4 contract tests. `[sourced]`

**Review — required (t_3729a0cd @ 6c94113).** Cold-reviewed all six changed files on the union tip;
**approved** (comment #307). No implementation files were edited. `[sourced]`

---

## 3. Consolidated outcome

**R1 — Manager can create a customer with on-account charging.** `POST /api/customers/` succeeds for a
`manager`/`admin`-role user with a payload `{name, phone, allow_on_account_charge: true, on_account_limit, notes}`;
a required `on_account_limit` accompanies a `true` toggle; a negative or >12-digit limit is rejected (400). `[sourced]`

**R2 — Manager can toggle and set the per-customer on-account controls.**
`PATCH /api/customers/{id}/` may flip `allow_on_account_charge` (disabling clears the stored limit to `0`)
and edit `on_account_limit`; the toggle/limit pairing is enforced by the serializer, the role gate by
`_assert_manager`. `[sourced]`

**R3 — Manager cannot delete customers.** `DELETE /api/customers/{id}/` remains **admin-only** (the
`_assert_admin` destroy guard) AND returns 409 when the customer carries ledger history. If Manager DELETE
is ever wanted, split the destroy guard rather than widening the whole viewset. `[sourced]`

**R4 — Manager cannot override the account credit exception.** `can_override_credit` (over-limit / negative
balance payment) remains **Admin + superuser only**; it is deliberately out of scope for this task and
unchanged. `[sourced]`

**R5 — Global default untouched.** `default_on_account_limit` (`/api/settings/customers/`) was already
Manager-permitted; this task does not change it. `[sourced]`

**R6 — Frontend parity.** The "+ New customer" / Edit / on-account controls appear only for
manager-tier roles; a non-manager hitting a 403 sees an actionable error inside the open modal. `[sourced]`

---

## 4. Acceptance criteria

- **AC-1 (manager create).** A `manager`-role user `POST /api/customers/` with
  `allow_on_account_charge=true` + a valid limit succeeds (201) and persists both fields; a cashier POST
  is 403 with no row written. `[sourced]`
- **AC-2 (on-account toggle/limit).** A manager `PATCH` toggles `allow_on_account_charge`
  (disabling clears the limit to `0`) and edits `on_account_limit`; invalid limits (negative, >12 digits,
  3-decimal) return 400 and write nothing. `[sourced]`
- **AC-3 (admin parity).** `admin` behaviour is byte-for-byte unchanged: manager-create cases pass, admin
  create/PATCH/destroy remain allowed, and existing admin on-account cases stay green. `[sourced]`
- **AC-4 (cashier denied).** Cashier `POST`/`PATCH`/`PUT`/`DELETE` on `/api/customers/` are 403 server-side;
  the UI never offers creation or on-account controls to a cashier. `[sourced]`
- **AC-5 (DELETE admin-only).** Manager `DELETE` → 403; admin `DELETE` on a zero-ledger customer → 204.
  `[sourced]`
- **AC-6 (frontend gating).** `+ New customer` and Edit show only for hasManagerRole roles; on-account
  controls disabled for non-managers; the modal has exactly two gated openers; tsc clean. `[sourced]`
- **AC-7 (test/contract).** Backend manager suite + contract tests green (56 tests), full backend suite
  1062 OK (2 skipped), frontend contract unit 400/400 (30 files), Playwright customers.spec.ts 10/10. `[sourced]`
- **AC-8 (regression).** The four flagged items from review (#307) are documented but **do not block**:
  (a) superuser-with-role=cashier UI-parity gap (documented, no capability flag exposed), (b) 4/13 QE contract
  tests assert source text rather than behaviour, (c) manager update scope covers name/phone/notes too (intentional,
  matches the Edit gate), (d) no e2e re-run / no live non-admin browser session. `[sourced]`

---

## 5. Files referenced

- `backend/accounts/roles.py` — `MANAGER_ROLES`, `ADMIN_ROLE`, `has_manager_role`/`has_admin_role`, `apply_role_to_staff`.
- `backend/accounts/permissions.py` — `IsManagerOrAdmin`, `IsAdminRole`.
- `backend/customers/views.py` — `CustomerViewSet._assert_manager` / `_assert_admin` split, `perform_create`/`perform_update`/`destroy`.
- `backend/customers/serializers.py` — `CustomerSerializer` on-account pairing rules (unchanged).
- `backend/customers/services.py` — `can_override_credit` (unchanged, Manager-denied) + `LedgerService._assert_guards`.
- `backend/customers/tests.py` — `CustomerManagerAuthorizationTests` (manager create/toggle/limit/validation/delete-denied + cashier-denied).
- `backend/tests/test_customer_rbac_contract.py` — 13 cross-stack RBAC contract tests.
- `frontend/src/roles.ts` — role constants + `hasManagerRole`/`hasAdminRole`.
- `frontend/src/CustomersPage.tsx` — "+ New customer" / Edit / on-account gating; two gated openers.
- `frontend/tests/unit/customersPagePermissions.test.tsx` — 8 role-permission UI tests.
- `backend/customers/urls.py` / `backend/config/urls.py` — `api/customers/` and `api/settings/` mount points (unchanged).

---

## 6. Outstanding decisions for the owner (non-blocking, documented per review #307)

1. **Superuser-with-role=cashier UI parity.** `is_superuser` bypasses role checks server-side but the SPA
   role union shows no capability flag, so a `role='cashier'` superuser sees no customer-management controls.
   Documented as `should-fix` in #307; the path to close it is out of scope for T21 (would need an
   auth/me capability flag + route/UI changes in other pages).
2. **QE contract-test style.** 4/13 QE tests assert source text rather than behaviour; drift alarms only.
   Recommended follow-up: switch them to behavioural assertions. Non-blocking.
3. **Inline role comparisons** in ProductPage/InventoryPage/SalesManagerPage/SalesPage that could migrate to
   `roles.ts` — follow-up, not part of T21.
4. **Manager DELETE** — because the whole viewset was split on intent, DELETE remained admin-only by design.
   If Manager DELETE is later wanted, the destroy guard should be split off from the rest of `_assert_admin`
   rather than broadening the create/update gate. `[assumed]`

## 7. Scope (explicitly NOT built)

- `can_override_credit` / over-limit & negative-balance account exception: unchanged, Manager-denied. `[confirmed]`
- `DELETE` for Manager: unchanged, admin-only. `[confirmed]`
- Live/browser validation of the UI (no non-admin browser session); Playwright is green but not re-run for T21.
- Any change to the global `default_on_account_limit` setting.
