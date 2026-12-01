# Global On Account Limit — Settings tab, persistence, and New Customer default — implementation notes

**Decision this research serves.** Where to add a **Customers** tab to the app Settings
page, how the **global On Account Limit** value is stored and read, what validation rules
apply to it, and how the default flows into the **New Customer** form's credit-limit field —
so two implementers (backend persistence/API, and the Settings tab + New Customer wiring)
can build against one agreed contract.

**Requirement (T18).** Settings page gains a **Customers** tab with a single **On Account
Limit** input; the stored value is the **default** that pre-populates the On Account Limit
field on the **New Customer** form. `[sourced: parent card t_fc7f38a2]`

**Scope.** No production changes. Observations are `[sourced]` (read from repo state) or
`[inferred]` (reasoned from the surrounding code patterns). This note is the research
handoff; the field/contract it suggests still needs a planner sign-off before code.

---

## One-sentence summary

The customer already stores its per-customer credit ceiling in `Customer.credit_limit`
(`DecimalField(12,2)`, default `0`, admin-only to change); the new feature adds one **global**
default for that field, persisted as an `AppSetting` key/value row (following the exact
`default_target_margin_percent` pattern) exposed via a new `GET/PATCH /api/settings/customers/`
endpoint, edited in a new **Customers** tab on `SettingsPage`, and read by `CustomersPage`'s
New Customer modal to pre-fill `credit_limit` on create only.

---

## Files map

| Concern | File |
|---|---|
| Settings page (tab data + Store/Pricing/Backup/Appearance panels, dirty-guard, blocker) | `frontend/src/SettingsPage.tsx` |
| Settings tab / panel CSS | `frontend/src/SettingsPage.css` (`settings-tabs`, `settings-tab`, `settings-panel`) |
| New Customer / Edit Customer modal + create payload | `frontend/src/CustomersPage.tsx` |
| Client settings parsing/formatting (margin precedent to mirror) | `frontend/src/pricingSettings.ts` |
| API fetch wrapper | `frontend/src/api.ts` (`apiFetch`, `ApiError`) |
| Settings API views (`pricing_settings_view`, `business_view`) | `backend/business/views.py` |
| Settings service: `AppSetting` accessors + validation (margin precedent) | `backend/business/services.py` |
| `AppSetting` key/value model (global setting store) | `backend/business/models.py` |
| Margin key seed (fresh-install pattern) | `backend/business/migrations/0004_appsetting.py` |
| Settings routing | `backend/business/settings_urls.py`, `backend/config/urls.py` |
| `Customer` model (`credit_limit` field) | `backend/customers/models.py` |
| Customer serializer / viewset (create/update gate, `credit_limit` writable) | `backend/customers/views.py` (`CustomerSerializer`, `CustomerViewSet`) |
| Customer URL registration | `backend/config/urls.py`, `backend/customers/urls.py` |
| Credit-ceiling enforcement on invoice (read-only consumer of the *value*) | `backend/customers/services.py` (`LedgerService._assert_guards`) |

Tests to extend (see §Contract): `backend/business/test_pricing_settings.py` (mirror for the
customers setting), `backend/business/test_pricing_settings_qe.py`;
`frontend/tests/settings.spec.ts`, `frontend/tests/customers.spec.ts`,
`frontend/tests/unit/pricingSettings.test.ts` (mirror for a new `customerSettings` module).

---

## 1. Settings page — where the Customers tab goes `[sourced]`

- The Settings page is `frontend/src/SettingsPage.tsx`, route `/settings`
  (`AppRouter.tsx:55-58`, manager/admin-gated via `RequireRole`).
- Tabs are a plain array of `{ id, label }`:
  `TabId = 'store' | 'pricing' | 'backup' | 'appearance'` (`SettingsPage.tsx:32-39`). **Add
  `{ id: 'customers', label: 'Customers' }`** to both the `TabId` union and `TABS` — no other
  registration is needed; the tab list is data-driven (`:556-577` renders `TABS.map`).
- Each tab renders a `div.settings-panel` keyed `id={settings-panel-<tabId>}` behind a
  `hidden={activeTab !== '<tabId>'}` toggle, containing a `.mm-card`
  (`:579-604`, `:606-697`). The Pricing panel (`:613-695`) is the closest template: header,
  loading/`pricingLoadFailed`, a `settings-form` with one `.mm-field` input, a
  `.mm-hint`, error/success `.mm-alert` rows, and a Cancel/Save footer.
- Keyboard tab navigation and the dirty-state guard are tab-list-driven:
  `handleTabKeyDown` wraps on `TABS.length`, and the `useBlocker(dirty)` /
  `beforeunload` guard (`:352-369`) is driven by a `dirty` that ORs the per-section
  dirty flags. A new Customers section **must** add its own dirty flag to that OR to get
  the unsaved-changes guard for free.
- Tab order decision: put **Customers after Pricing** (both are store-policy numeric
  defaults; Store/BusinessInfo stays first). This is a UI-order choice only for the
  planner to confirm.

## 2. How global settings are stored and read `[sourced]`

- Persistence is the `AppSetting` model — a flat key/value table with a unique `key`
  (`CharField(100)`) and a `value` `TextField`, living in `backend/business/models.py:4-19`.
  Values are text because settings have differing types; **the service layer owns parsing**
  (nothing reads `value` directly).
- The one existing typed numeric setting is the target margin, and it is the template to
  copy:
  - `backend/business/services.py:13-27` — key constant `default_target_margin_percent`,
    fresh-install default `Decimal('15')`, bounds, `_MARGIN_ERROR`.
  - `normalize_target_margin_percent` (`:37-68`) — accepts ints / finite floats / numeric
    strings; rejects `None`, bools, blank/non-numeric, NaN/Inf, out-of-range, and >2 fraction
    digits.
  - `get_default_target_margin_percent` (`:104-119`) — reads the row, normalizes, **falls back
    to the fresh-install default (15) when the row is missing or corrupt**.
  - `set_default_target_margin_percent` (`:122-129`) — validates, then `update_or_create` the
    key storing `_canonical(value)` (no exponent/trailing-zero notation).
- Fresh installs are seeded via a data migration (`0004_appsetting.py:9-21`), so the value is
  visible from day one rather than appearing after first save. **A new migration must seed
  the On Account Limit row.**
- API exposure follows `pricing_settings_view` (`backend/business/views.py:68-100`):
  - `GET` open to any authenticated role (the New Customer form needs the default for any
    role that opens it); `PATCH/PUT` are manager/admin-only via `IsManagerOrAdmin`
    (`:77`).
  - Rejects a non-object body, unknown keys, a missing required field; maps `ValueError` to a
    field-level `ValidationError`; echoes the canonical value back as a numeric JSON
    (`_pricing_settings_payload`, `:62-65` — int when whole, e.g. `15` not `"15.00"`).
  - Routed in `backend/business/settings_urls.py` under the `/api/settings/` prefix
    (`config/urls.py:9`). Pricing lives at `/api/settings/pricing/`.

## 3. New Customer form `[sourced]`

- The Customer page is `frontend/src/CustomersPage.tsx` (route `/customers`,
  `AppRouter.tsx:46`). The create/edit modal is a single form (`:681-822`); mode is
  `'create' | 'edit'`.
- `EMPTY_FORM` (`:62-68`) seeds `credit_limit: '0'`. `openCreate()` (`:266-270`) simply
  `setForm(EMPTY_FORM)`. **This is where the global default must be injected on create** —
  pre-fill `form.credit_limit` from the fetched default before/at `openCreate`.
- The On Account Limit field maps to **`credit_limit`**: the label is "Credit limit"
  (`:766-781`, `type=number min=0 step=0.01`). A New Customer On Account Limit has **no
  separate column** — it *is* `Customer.credit_limit`. The global setting is a **default for
  that field**, not a new per-customer field.
- Create submits `POST /api/customers/` with `credit_limit: form.credit_limit.trim() || '0'`
  (`:309-323`); backend `CustomerSerializer` exposes `credit_limit` as writable and
  `CustomerViewSet.perform_create` requires admin (`views.py:78-80`). Client-side validation:
  `creditLimitValue < 0` → "Credit limit cannot be negative." (`:300-304`). Field precision is
  enforced by the input's `step=0.01` plus the model's `decimal_places=2`.
- On edit, `openEdit` (`:272-282`) copies the existing customer's `credit_limit` — the default
  must **not** override edits.

---

## Data contract (suggested — for planner sign-off)

| Item | Value | Notes |
|---|---|---|
| Settings storage key | `default_on_account_limit` | `AppSetting.key`. Mirrors `default_target_margin_percent` naming. |
| Type stored | canonical decimal text (no exponent / trailing zeros) | via `_canonical` (`services.py:29-35`). |
| Fresh-install default | `0` | Seeded by a new data migration. Matches `Customer.credit_limit` default and current "No credit allowed" UI behavior (`CustomersPage.tsx:558-560`). |
| Fallback when unset / corrupt | `0` | Same rule as the margin's fallback-to-15 (`services.py:104-119`). |
| API field name | `default_on_account_limit` | JSON number, int-when-whole (e.g. `0`, `500`, `1250.5`). |
| API endpoint | `GET/PATCH/PUT /api/settings/customers/` | new view `customer_settings_view` in `business/views.py`, routed in `business/settings_urls.py`. GET open to any authenticated role; writes manager/admin-only. |
| Client module | `frontend/src/customerSettings.ts` (new) | parse/format/read-from-payload helpers mirroring `pricingSettings.ts`, plus `DEFAULT_ON_ACCOUNT_LIMIT = 0`. |
| Persistence of create default | none additional | The default is read at form open and sent as `credit_limit` on `POST /api/customers/`; the global row is **not** written on customer create. |

### Validation rules for the value `[sourced: margin precedent; inferred: applied to a currency]`

The On Account Limit is **currency**, so bounds mirror the Customer field rather than a
percentage:

- **Required & type:** must be present and numeric (int, finite float, or numeric string).
  Reject `None`, booleans, blank/whitespace, non-numeric text, `NaN`, `Infinity`,
  `Decimal` exponents outside the usable range. `[inferred]`
- **Non-negative:** `value >= 0`. Reject anything negative (`-0.01` and below).
  Matches the customer form rule and the ledger's credit-ceiling semantics (a limit is a
  ceiling, never below zero). `[sourced: CustomersPage.tsx:300-304]`
- **Currency precision:** at most 2 fraction digits (mirror `Customer.credit_limit`'s
  `decimal_places=2` and the ledger's `CENTS = Decimal('0.01')`). The margin precedent uses an
  explicit digit-count check; a money value should reject `>2` decimals with a message like
  *"Enter an amount with at most 2 decimal places."* `[inferred]`
- **Upper bound:** `Customer.credit_limit` is `DecimalField(max_digits=12, decimal_places=2)`
  → max **9,999,999,999.99** (10 integer digits). Cap the global default there so storing it
  can never overflow a customer row; reject larger values with a clear message. The margin
  precedent enforces an explicit `MAX`; do the same. `[sourced: models.py:12, max_digits=12]`
- **Error shape:** field-level DRF `ValidationError` keyed by the field name
  (e.g. `{"default_on_account_limit": ["Enter an amount between 0 and 9999999999.99."]}`),
  surfaced by the frontend's existing `ApiError`/`firstNonEmptyError`
  (`api.ts:41-64`). `[sourced]`

### Edge cases

| Case | Behavior |
|---|---|
| Setting unset (no row) | `get_default_on_account_limit()` returns `0`; New Customer form pre-fills `0` ("No credit allowed"). `[inferred]` |
| Stored row corrupt / unparseable / out-of-range | Service falls back to `0` (mirror margin `services.py:104-119`); the Settings tab shows the fallback, not an error, and re-saving overwrites it. `[inferred]` |
| Zero (`0`) | Valid and meaningful: default credit limit of 0 = new customers get no credit until an admin raises it. Same semantics as today's `credit_limit=0`. `[sourced: CustomersPage.tsx:558-560]` |
| Negative / non-numeric / NaN / Inf / float >2dp / over 9,999,999,999.99 | Rejected with a clear message on the settings save; the stored value is unchanged (mirror margin behavior: failed PATCH does not alter the row). `[inferred]` |
| Currency precision | Stored/echoed canonicalized (e.g. `500.00` → `500`; `1250.500` rejected before storing); rendered as a number in the payload. `[sourced: services.py:29-35; views.py:62-65]` |
| Frontend load failure (API down / not yet merged) | Settings tab shows a load-failed state with retry (mirror `SettingsPage` `pricingLoadFailed`); New Customer form falls back to `0` and still works — the default is advisory, never a hard gate on the form. `[inferred]` |
| Edit customer vs create | `openEdit` uses the customer's own `credit_limit`; the global default is read **only** at `openCreate`. `[sourced: CustomersPage.tsx:266-282]` |
| Settings changed mid-session | New Customer requires a fresh fetch (or the page loads the default on mount and re-reads at each `openCreate`) — the default is read at create time, not cached globally. Decision for the planner; note it in the tab wiring. `[inferred]` |

### Integration points (for the two implementer cards)

**Backend (`t_169db074`, coder):**
1. `backend/business/services.py`: add `DEFAULT_ON_ACCOUNT_LIMIT_KEY`,
   `DEFAULT_ON_ACCOUNT_LIMIT = Decimal('0')`, `MIN/MAX_ACCOUNT_LIMIT`,
   `normalize_on_account_limit()`, `get_default_on_account_limit()` (fallback `0`),
   `set_default_on_account_limit()`. Copy the margin service shape.
2. `backend/business/views.py`: add `customer_settings_view` (`GET/PATCH/PUT
   /api/settings/customers/`) mirroring `pricing_settings_view` (open GET, manager/admin
   writes, unknown-key/missing-field/non-object rejection, canonical echo).
3. New data migration seeding `default_on_account_limit = '0'` (copy `0004_appsetting.py`).
4. `backend/business/settings_urls.py`: register the new `customers/` route.
5. Tests in `backend/business/test_pricing_settings.py`-style file (validate persistence,
   fallback, bounds/precision rejection, auth boundaries). **No** Customer-model change —
   `credit_limit` already exists.

**Settings tab + New Customer (`t_e454edd6`, coder):**
1. `frontend/src/SettingsPage.tsx`: add `'customers'` to `TabId` and a Customers entry to
   `TABS`; add a new Customers panel (load on mount with loading/error+retry, input
   `type=number min=0 step=0.01`, Save/Cancel, dirty flag into the existing `dirty` guard).
2. New `frontend/src/customerSettings.ts` with `DEFAULT_ON_ACCOUNT_LIMIT = 0` and
   parse/format/`defaultOnAccountLimitFromSettings` helpers (mirror `pricingSettings.ts`).
3. `frontend/src/CustomersPage.tsx`: on `openCreate`, fetch the default from
   `/api/settings/customers/` (fall back to `0` on failure) and pre-fill `form.credit_limit`;
   keep `openEdit` using the customer's own value. Save/create payload unchanged.

**Planner (`t_c513fdac` / `t_d8fd6bfa`):** confirm the storage key + endpoint names above, the
"Customers after Pricing" tab order, and whether the default is fetched once on page mount or
fresh on every `openCreate`.

## Open questions
- Should the Settings On Account Limit default also apply the ceiling automatically to a
  pre-existing customer with no explicit credit limit, or only to **new** customers as the
  requirement states? (Requirement is create-only; enforcement reuses the existing
  `credit_limit` on invoice, unchanged.)
- Confirm the exact label text: requirement says "On Account Limit"; the existing customer
  field is labeled "Credit limit". Use "On Account Limit" for the shared label but map to
  `credit_limit`.
