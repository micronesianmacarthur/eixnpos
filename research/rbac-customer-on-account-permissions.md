# RBAC & Customer On-Account Permissions — Findings

**Task:** t_ebcc1021 — Where Admin/Manager roles live, which backend + frontend points enforce customer creation and the Allow On Account Charge / On Account Limit controls, and which tests cover them.
**Scope:** Read-only investigation. No production code changed.
**Decision the implementer faces:** *change the backend customer-write guard from `has_admin_role` to `has_manager_role` so a Manager can create customers and set the on-account controls, then add Manager-positive tests.*
**Status:** `[current]` = read directly at the cited page/line on branch `wt/t_ebcc1021`.

---

## 1. Where roles live (single source of truth)

| Layer | Location | What it defines |
|---|---|---|
| Backend role constants | `backend/accounts/roles.py:19-22` | `MANAGER_ROLES = ('manager', 'admin')`; `ADMIN_ROLE = 'admin'`. |
| Backend predicates | `backend/accounts/roles.py:34-62` | `has_manager_role(user)` (role ∈ MANAGER_ROLES or superuser) and `has_admin_role(user)` (role `== admin` or superuser). `is_staff` alone grants nothing. `apply_role_to_staff` (`:65-83`) keeps `is_staff` derived from role. |
| Backend permission classes | `backend/accounts/permissions.py:6-33` | `IsManagerOrAdmin` → `has_manager_role`; `IsAdminRole` → `has_admin_role`. Both import the helpers above — never inline role checks. |
| Frontend role union | `frontend/src/authContext.ts:3` | `export type Role = 'cashier' \| 'manager' \| 'admin';` |
| Frontend role list / helpers | `frontend/src/users.ts:31` (`USER_ROLES`), `frontend/src/Sidebar.tsx:37-39` (`canManage(role)` = manager or admin) | Sidebar `managerOnly` menu items (Sales Manager, Users) filtered by `canManage`. |
| Frontend route guard | `frontend/src/auth.tsx:119-130` `RequireRole({ roles })` | Redirects to `/` when `me.user.role` not in `roles`. Wired in `frontend/src/AppRouter.tsx`. |

The integration/pos-v1 branch **already shipped the renamed fields** — `Customer` uses `allow_on_account_charge` + `on_account_limit` (not the legacy `credit_limit`). See `backend/customers/migrations/0005_on_account_controls.py`.

---

## 2. Backend enforcement points

### 2a. The gate that must change (customer create/update/delete + on-account fields)

`backend/customers/views.py` — `CustomerViewSet._assert_admin()`:

```python
# views.py:120-132
def _assert_admin(self):
    if not has_admin_role(self.request.user):
        raise PermissionDenied(
            'Managing customers (create/update/delete) and setting the '
            'on-account limit requires admin authority.')
```

Called from **all three write paths**:
- `perform_create` (`views.py:134-136`) → `POST /api/customers/`
- `perform_update` (`views.py:138-140`) → `PATCH/PUT /api/customers/{id}/`
- `destroy` (`views.py:142-151`) → `DELETE /api/customers/{id}/`

The viewset's `permission_classes = [IsAuthenticated]` (`:118`) — every authenticated user can `GET`/list; **only `_assert_admin` blocks writes**, and it admits **admin only** (Manager → 403). This is the single backend change that unlocks Manager customer creation and the Allow On Account Charge / On Account Limit fields. The `CustomerSerializer` (`:55-112`) validates the toggle/limit pairing (negative rejected, limit required when toggle on, cleared to 0 when off) but does **not** touch authorization.

The on-account **fields themselves** are never protected independently — they ride on `perform_update`/`perform_create`. So setting them is already covered by the same `_assert_admin` change.

### 2b. On-account invoicing gates (Manager is ALREADY allowed — no change needed)

| Gate | Location | Policy today |
|---|---|---|
| Invoice a registered customer on account | `backend/sales/policies.py:19,34-56` `can_invoice_on_account` | `INVOICE_ROLES = {'cashier','manager','admin'}` + customer toggle — **manager included**. |
| Customer must allow on-account charge | `backend/sales/policies.py:22-30` `customer_allows_on_account_charge`; enforced in `backend/sales/views.py:490-494` (403) | Per-customer toggle authoritative for every role. |
| Credit ceiling on running balance | `LedgerService._assert_guards` `backend/customers/services.py:198-239` | `allow_on_account_charge` required; `new_balance > on_account_limit` needs `approved` (over-limit → `OverLimitError`). |
| **Over-limit / negative-balance account exception** | `can_override_credit` `backend/customers/services.py:112-130` | Superuser OR `has_admin_role` OR `customers.can_override_credit` permission. **Manager is NOT enough** (`test_ledger_integrity.py:274,380`). Settled as a deliberate design (`services.py:116-120`, `:235-239`). |

⚠️ **Decision for planner:** if "Manager can perform the same on-account actions as Admin" is meant to include *approving an invoice that exceeds `on_account_limit` or drives the balance negative* (the account exception), then `can_override_credit` must also admit `has_manager_role`. If it means only *creating the customer and setting the toggle/limit*, `_assert_admin` alone suffices. The task wording ("customer creation and on-account actions") and the field-focused framing (toggle + limit field) point to the **create/set path**, but the implementer must confirm which reading the parent card `t_d0fa99f4` intends before touching `can_override_credit`, because that gate is the last hard credit control a cashier cannot bypass.

### 2c. Global default setting (manager already allowed — no change)

`backend/business/views.py:112-144` `customer_settings_view` → `GET/PATCH/PUT /api/settings/customers/`; write guard is `IsManagerOrAdmin` (`:121-122`), i.e. **Manager can already edit the store-wide default On Account Limit**. Mounted at `backend/config/urls.py:9` (`api/settings/`). Key `default_on_account_limit`, default `0` (`backend/business/services.py`; migration `0005_appsetting_on_account_limit.py`).

---

## 3. Frontend enforcement points

| Route / control | Location | Gating today |
|---|---|---|
| `/customers` route | `frontend/src/AppRouter.tsx:46` | **NOT role-gated** — any authenticated user can open CustomersPage. So the route guard is *not* the blocker for Manager. |
| "New customer" button + create/edit form | `frontend/src/CustomersPage.tsx:570-572` (button, un-gated) and form (`:329-398` openCreate/openEdit, `:448-452` POST) | Rendered unconditionally for all roles. A Manager sees the button/form but the backend `_assert_admin` 403s the PATCH/POST. **No frontend change is required to expose it** — the failure is backend-only. |
| `/settings` route (Customers tab) | `frontend/src/AppRouter.tsx:55-57`, `frontend/src/SettingsPage.tsx:43-49` (TABS incl. `customers`) | Manager+ (`RequireRole ['manager','admin']`). Manager already reaches the Settings → Customers tab; the write is also manager-allowed (`§2c`). |
| Sales cart invoice-to-account UI | `frontend/src/SalesPage.tsx` | `isManager = me.user.role`-derived cosmetics only; API (`can_invoice_on_account`) is the boundary. No change needed for Manager. |

**Net frontend effect:** nothing in the SPA hides customer creation from a Manager. The only thing a Manager hits today is a backend 403 on save. So the migration is a **backend-only permission change**, optionally accompanied by friendlier error text in `CustomersPage.tsx` when a 403 arrives.

---

## 4. Existing tests covering these permissions

| Test | Location | Covers |
|---|---|---|
| Role predicates | `backend/accounts/test_roles.py:14-50` | `has_manager_role` / `has_admin_role` truth table. |
| Permission classes | `backend/accounts/test_permissions.py` | `IsAdminRole` etc. |
| **Customer authorization (cashier + admin only — no Manager case)** | `backend/customers/tests.py:120-249` `CustomerAuthorizationTests` | Cashier PATCH balance → 403 (`:154`), cashier POST → 403 (`:166`), cashier PUT negative → 403 (`:176`), **cashier PATCH `on_account_limit` → 403 (`:187`)**, cashier DELETE → 403 (`:197`), admin can manage + pay on account (`:215`). ⚠️ No Manager variant anywhere — so *no existing test will fail* when Manager is granted the ability; new Manager-positive tests must be added. |
| On-account API contract (admin) | `backend/customers/tests.py:252-389` `CustomerOnAccountControlsTests`; `backend/customers/test_admin_on_account_controls.py` | Toggle/limit pairing, clearing on disable, admin form path, retired `credit_limit`. |
| **Account exception (Manager excluded)** | `backend/tests/test_ledger_integrity.py:272-280` (`test_permission_holder_may_grant_but_plain_manager_may_not`), `:378-387` (`test_can_override_credit_matrix`: manager False) | `can_override_credit` — asserts Manager is **denied**. **If `can_override_credit` is broadened, these flip by design.** |
| Invoice-on-account roles | `backend/tests/sales/test_invoice_permissions_qe.py:46-98` | `can_invoice_on_account` for cashier/manager/admin; toggle-off customer denied for every role. Manager already admitted. |
| Cross-stack settings constant parity | `backend/tests/test_on_account_limit_cross_stack_qe.py`; `backend/tests/test_on_account_contract.py`; `backend/business/test_customer_settings.py` | Constant/API parity, ordering, default handling. |
| Frontend e2e + unit | `frontend/tests/customers.spec.ts`, `frontend/tests/unit/customersPage.test.tsx` (only `role: 'admin'` fixtures) | UI flows under an **admin** fixture only. No Manager-fixture customers spec exists — add one to lock the enabled UI. |
| Frontend role-gated routing | `frontend/tests/dashboard-access.spec.ts` | `RequireRole` redirect behavior (pattern to mirror for a Manager access spec). |

---

## 5. Concrete change list for "Manager = Admin on customer + on-account"

**Backend (required):**
1. `backend/customers/views.py:120-132` — change `CustomerViewSet._assert_admin` to require `has_manager_role` (or use `IsManagerOrAdmin`) instead of `has_admin_role`. Update the docstring/message. This unlocks `POST/PATCH/PUT/DELETE /api/customers/` (routes in `backend/customers/urls.py`, mounted at `api/customers/`) and, by extension, both on-account fields.

**Backend (only if "on-account actions" includes the credit exception — confirm with planner):**
2. `backend/customers/services.py:112-130` — optionally admit `has_manager_role` in `can_override_credit`. This is the sensitive gate; see the ⚠️ note in §2b.

**Tests (required):**
3. `backend/customers/tests.py` — add a `CustomerAuthorizationTests` Manager block: Manager can create a customer with `allow_on_account_charge=True` + `on_account_limit`, can PATCH the fields, can DELETE; keep the existing cashier-forbidden and admin cases green.
4. If (2) is done, update `backend/tests/test_ledger_integrity.py:272-280,378-387` (Manager now allowed) — intentional flip.

**Frontend (optional, no gate change):**
5. `frontend/src/CustomersPage.tsx` — surface the backend 403 from `_assert_admin` with an actionable message (today it's a bare error); no role-hiding logic needed since the button is already shown.
6. Add a Manager-fixture case to `frontend/tests/customers.spec.ts` and/or `frontend/tests/unit/customersPage.test.tsx`.

---

## 6. Unknowns (cheapest resolution)

1. **Scope of "on-account actions"** — create/set only, or also the over-limit/negative-balance account exception (`can_override_credit`)? Decides whether §5.2 is in scope. Ask the parent card `t_d0fa99f4` / owner.
2. Whether Manager should be able to **delete** customers, or just create + set the on-account controls. `_assert_admin` currently governs delete too; granting Manager the whole viewset grants delete. If delete must stay admin-only, split the destroy guard rather than the whole `_assert_admin`.

*Grades: all enforcement points read directly from the cited files (`[sourced]`). The Manager-excluded `can_override_credit` and the missing-Manger-test gap are `[verified]` against `backend/tests/test_ledger_integrity.py` and `backend/customers/tests.py`. This note is research only; no production file was modified.*
