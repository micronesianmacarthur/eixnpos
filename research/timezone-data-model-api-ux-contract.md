# Implementation contract: business timezone (IANA)

**Decision this supports:** expose and manage the store's business timezone end-to-end (model → serializer → API → frontend settings UI → timestamp localization), so the business day, dashboard bucketing, and receipt/report timestamps reflect the store's locale instead of UTC.

**Status:** research → contract for coder tasks. No production code written in this task.

---

## 1. Current state (sourced from the repo, branch `wt/t_33d8d958`)

### Already in place — does NOT need re-building

| Layer | Location | What exists |
|---|---|---|
| **DB column** | `backend/business/models.py:36` `BusinessInfo.timezone` = `CharField(max_length=50, blank=True, default='')`, `help_text="IANA timezone ... Empty = UTC."` | Column exists, migration `0003_businessinfo_timezone` **already applied** (current migration head is `0004_appsetting`). |
| **tz helper** | `backend/sessions/models.py:18` `business_tzinfo()` | Reads `BusinessInfo.timezone`, falls back to `'UTC'` on empty **or on invalid/unknown zone** (wrapped in try/except → `ZoneInfo('UTC')`). |
| **Consumers** | `sessions/models.py` `local_date_of()`; `sessions/views.py:97,112,154` session `business_day` capture at creation; `dashboard/services.py` all day/ISO bucketing (`_business_tz_name`, `_local_midnight_utc`, `_business_day`) | Business day and dashboard date boundaries already derive from `BusinessInfo.timezone`. |
| **Read API** | `backend/accounts/views.py:71,88` — `login_view` and `me_view` return `business_timezone` (`str(business_tzinfo().key)`) | Frontend already consumes this: `authContext.ts` `LoginResponse.business_timezone` / `MeResponse.business_timezone`, `DashboardPage.tsx:91`, `SalesManagerPage.tsx:1027,132-156` (`ymdInZone`, `isToday`). |
| **Django base** | `backend/config/settings.py:124` `TIME_ZONE = 'UTC'`, `125` `USE_TZ = True` | All DB instants stored in UTC; business-local view is derived, never stored separately. Do **not** change these settings. |
| **Dashboard echo** | `dashboard/services.py:179` `today_payload.business_timezone` | Dashboard payload already reports the effective zone. |

### The gap — what coder must build

1. **Serializer / `/api/business/` does not expose or persist `timezone`.**
   `backend/business/views.py` `BusinessInfoSerializer` has `fields = ['company_name', 'phone', 'email', 'address', 'website', 'backup_path']` — `timezone` is **missing**. Since DRF `ModelSerializer` restricts to listed fields, `GET /api/business/` omits it and `POST/PATCH` silently ignore it (sends full row otherwise, so no data loss; the field is just not writable/readable via API).
2. **No validation** guarantees `timezone` is a real IANA name. `business_tzinfo()` silently falls back to UTC, so a typo zone is invisible to the operator (the setting "works" but does nothing).
3. **Frontend Settings > Store has no timezone field.** `frontend/src/SettingsPage.tsx` — `BusinessInfo` interface (line 42) is `company_name/phone/email/address/website/backup_path`; the store form (408-502) and its `handleStoreSubmit` PATCH (151-160) send neither `timezone` nor `backup_path`. Store form has no timezone control.
4. **Onboarding form has no timezone field.** `frontend/src/BusinessInfoForm.tsx` — only company name / phone / email.
5. **No IANA list** is loaded or rendered anywhere in the frontend (`grep` for `Intl.supportedValuesOf`, `timeZones`, `tzList`, `iana` → nothing).

---

## 2. Data model contract

- **Field name:** `timezone`
- **Model:** `BusinessInfo` (singleton row, `backend/business/models.py`)
- **Type:** IANA timezone identifier string (`America/Los_Angeles`, `Europe/Berlin`, `Asia/Singapore`, …). Stored exactly as the canonical IANA name.
- **Django type:** keep `CharField(max_length=50, blank=True, default='')`. Longest IANA name is well under 50 (`America/Argentina/ComodRivadavia` = 34), so no length change needed.
- **Default value behavior:**
  - DB default `''` on a fresh install.
  - `''` **means UTC** in every consumer (`business_tzinfo()` maps empty → `'UTC'`). This is the semantic invariant — never change it.
  - The API/UX may serialize/display `''` as `'UTC'` (see §4), but the stored value stays `''` unless the operator picks an explicit zone. This keeps existing rows (already `''`) valid with no backfill.
- **Where it is stored:** the singleton `business_info` table (DB table renamed from `business_businessinfo`; model `db_table = 'business_info'`, see `0003_rename_businessinfo_table`). Not on `AppSetting` — the margin/pricing lives there; timezone lives on the business singleton it already coexists with.

---

## 3. Validation rules (server + client)

1. **Accept:** `''` (blank) — the "UTC/not yet set" state. Never required.
2. **Accept:** any valid IANA timezone name.
3. **Reject:** anything that does **not** resolve via `zoneinfo.ZoneInfo(name)`. This covers typos (`America/Chikago`), non-zone text (`"Sydney"`, `"PST"` — IANA has no three-letter abbreviations), and out-of-length values.
4. **Reject:** non-string payloads (list, object, number) with a 400 field error.
5. **Normalization on save:** store the name passed in as-is (no casing coercion — IANA is case-sensitive `Area/Location`). Trim surrounding whitespace before validation/store. Reject if `ZoneInfo` raises `ZoneInfoNotFoundError`/`ValueError`.
6. **Server is the source of truth.** Client-side validation is UX-only (block obvious bad input before submit); the serializer must independently enforce the rule so a hand-crafted PATCH cannot persist an invalid zone.
7. **Recommended shared helper** (new, or reuse): a single function, e.g. in `backend/business/services.py`, `normalize_timezone(raw) -> str`, that trims, validates with `zoneinfo.ZoneInfo`, and raises `ValueError` on invalid — mirroring the existing `normalize_target_margin_percent` pattern (§ same file). `business_tzinfo()` then need not change, but coder should point it at the same canonical list (it already coerces via ZoneInfo).

---

## 4. API contract

### `/api/business/` (GET / POST / PATCH) — the write + read surface

Host: `backend/business/views.py` `business_view`. **Change:** add `'timezone'` to `BusinessInfoSerializer.Meta.fields`.

- **GET `/api/business/`** — already authenticated (any role). Response gains `"timezone": "America/Los_Angeles"` (or `""` when unset).
- **POST / PATCH `/api/business/`** — already manager/admin-only (permission check `IsManagerOrAdmin`). Body may include `"timezone": "..."`. Partial (`PATCH`) updates other fields as today; `timezone` joins the same set.
- **Errors:** invalid zone → `400` with body `{"timezone": ["<message>"]}` (DRF field-level). Empty string → accepted.
- **No other endpoint needs changing for read/write.** Users, settings, products, sessions endpoints are out of scope.

### Existing derived responses (change nothing, but they must stay truthful)

- `POST /api/auth/login/` and `GET /api/auth/me/` already return `business_timezone` derived from `business_tzinfo().key`. **After** a timezone save, the frontend must re-fetch `/api/auth/me/` (`authContext.refresh()`) so this value and downstream date logic use the new zone. This is a frontend wiring change, not a backend change.
- `dashboard today_payload.business_timezone` likewise reflects the stored value automatically (it reads `business_tzinfo()` at request time).

---

## 5. Migration needs

- **No new migration required.** The `timezone` column and its AddField migration (`0003_businessinfo_timezone`) are already in the migration chain (`0002 → 0003_rename → 0003_timezone → 0004`); head is `0004_appsetting`.
- **No data backfill** — existing rows have `''` which now and always means UTC.
- **Optional/hardening (not required):** a DB `CHECK` that `timezone` either be `''` or resolvable is impractical in SQL for IANA validity; keep validation at the serializer/service layer (the same place the margin setting validates). If coder wants belt-and-braces, a `validate_timezone` field validator suffices — no migration.
- Add **tests only**: an API test asserting `GET` returns `timezone` and `PATCH` persists+validates it (mirror `BusinessApiTests` in `backend/business/tests.py`).

---

## 6. Frontend requirements

### 6.1 Loading the IANA timezone list

- **Preferred:** use the built-in **`Intl.supportedValuesOf('timeZone')`** to enumerate IANA zones in the browser. Supported in current evergreen browsers (Chrome/Edge 99+, Firefox 101+, Safari 15.4+); this is a local/offline SPA so no extra dependency, no network needed, and the list always matches the engine's tz DB.
- **Fallback (recommended hardening):** a small static array of common IANA zones (start with `['UTC', 'America/Los_Angeles', 'America/Denver', 'America/Chicago', 'America/New_York', 'Europe/London', 'Europe/Berlin', 'Europe/Madrid', 'Asia/Singapore', 'Asia/Tokyo', 'Australia/Sydney', ...]`) used when `Intl.supportedValuesOf` is unavailable, so the control still renders. For a single-shop local POS this is sufficient.
- **Where:** new small module `frontend/src/timezones.ts` exporting `getTimeZoneOptions(): string[]` (or the region-grouped variant) + a shared `IANA` constant + `normalizeTimeZone(value)` that treats `''`/falsy as `'UTC'` for display. Keep logic out of the component so tests and the module agree (mirrors `pricingSettings.ts` pattern).
- **Display:** a `<select>` with options; visually group by region if effort allows (`America/…`, `Europe/…`) using `<optgroup>` derived from the part before the first `/`. Plain alphabetical select is an acceptable v1.

### 6.2 Settings > Store tab (primary control)

`frontend/src/SettingsPage.tsx`:

1. Add `timezone` to the `BusinessInfo` interface and to both the working `store` state and the `savedStore` snapshot state (initialize `''`).
2. In `loadStore`, read `data.timezone` into state (`data.timezone || ''`).
3. Render a `Timezone` field inside `storeForm()` — a `<select>` populated from `getTimeZoneOptions()`, `value={store.timezone}` where `''` shows as `'UTC'`, `onChange` → `handleStoreField('timezone', value)`.
4. **Include `timezone` in the store PATCH body** in `handleStoreSubmit` (`timezone: store.timezone`).
5. Update `isStoreDirty` and `storeFieldSnapshot` to include `timezone` so dirty-state tracking, cancel, and the unsaved-changes blocker treat the timezone like the other store fields.
6. **After a successful save**, call `authContext.refresh()` (or otherwise trigger `/api/auth/me/` re-fetch) so `me.business_timezone` reflects the saved zone. This is what makes SalesManagerPage's `ymdInZone`/`isToday` and the dashboard's local dates switch immediately. Do the same after the initial load if `me` is stale.
7. Add an inline hint: "Business day and report timestamps use this timezone."

### 6.3 Onboarding form (`BusinessInfoForm.tsx`)

- Optional but recommended for a clean first-run: add the same timezone `<select>` (defaulting to UTC, optional) to `BusinessInfoForm` so the store's zone is chosen during setup rather than left to remember in Settings. If coder keeps it out of onboarding, it must still exist in Settings (that is the required path). Marking this **optional** to keep the mandatory surface small.

### 6.4 Where NOT to touch

- Do not add a React date library; the `Intl.DateTimeFormat(..., { timeZone })` pattern already used in `SalesManagerPage` is the established approach.
- Do not alter `SalesManagerPage`/`DashboardPage` date algorithms — they already correctly use `me.business_timezone` / `overview.business_timezone`; the missing piece is only keeping that value fresh after a save (6.2 step 6).

---

## 7. Acceptance criteria

### Initial setup
- [ ] A fresh install has `BusinessInfo.timezone == ''`; `GET /api/business/` returns `"timezone": ""`; frontend Settings shows the timezone select pre-set to "UTC".
- [ ] The store's business day is derived in UTC until changed (session creation computes `business_day` via `business_tzinfo()`), matching today's behavior — no regression.
- [ ] Onboarding (if timezone added to it) lets the operator pick or skip — a valid zone is never hard-required.

### Settings updates
- [ ] `PATCH /api/business/` with `"timezone": "America/Los_Angeles"` returns `200` with `"timezone": "America/Los_Angeles"` echoed; `GET` afterwards returns it.
- [ ] `PATCH` with an invalid zone (`"America/Chikago"`, `"PST"`, a number, a list, or a whitespace-only string) returns `400` with a per-field error and does **not** change the stored value.
- [ ] `PATCH` with `"timezone": ""` clears to the UTC/empty state (stored `''`).
- [ ] The Serializer enforces validation independently of any client-side check (a raw API PATCH is rejected), and a non-manager role receives `403` on write (unchanged behavior).
- [ ] Settings > Store: the select reflects the saved zone after reload; dirty/cancel/unsaved-changes-blocker behavior treats `timezone` consistently with `company_name`; saved confirmation appears.
- [ ] After saving a timezone, `me.business_timezone` (from `/api/auth/me/`) reflects the new zone (verified by re-fetch after save).

### Timestamp localization
- [ ] Opening a session after the zone is set captures `business_day` in the store's local date: e.g. with `America/Los_Angeles` and a UTC instant of `2026-11-30T02:00:00Z` (i.e. `2026-11-29 18:00 PT`), the session's `business_day` is `2026-11-29`, not `2026-11-30`.
- [ ] Dashboard local-date bucketing and `today_payload.business_timezone` switch to the new zone without restart (server reads it per request).
- [ ] `/sales-manager` "today" determination (`ymdInZone`/`isToday` with `me.business_timezone`) uses the saved zone after the save→refresh cycle, and falls back to UTC when `''`.
- [ ] No stored instants are rewritten: all datetime fields stay UTC in the DB; only the *displayed/bucketed* interpretation changes (verified by a test that stores a UTC instant and asserts the local rendering).

---

## 8. Test plan (coder)

Backend (`backend/business/tests.py`, extend `BusinessApiTests` + new model test):
- GET returns `timezone` (default `''`).
- PATCH persists a valid zone and echoes it.
- PATCH rejects invalid/abusive values per §3 with `400` + field error; value unchanged.
- PATCH accepts `''`.
- (`business_tzinfo` fallback already covered indirectly by sessions/dashboard tests; add one asserting an invalid stored zone still resolves to UTC.)

Frontend (vitest + `frontend/tests/settings.spec.ts` / a new unit test for `timezones.ts`):
- `getTimeZoneOptions` returns a non-empty array; fallback constant used when `Intl.supportedValuesOf` is absent (mock).
- Store form renders the timezone select, pre-fills from the GET payload, sends `timezone` in the PATCH body, and updates `me.business_timezone` via refresh after save.

---

## 9. Open questions / decisions for coder

1. **Serializer placement:** whether to keep `timezone` as a plain ModelSerializer field with a `validate_timezone(self, value)` method on `BusinessInfoSerializer`, or route through a `business/services.py::normalize_timezone` helper (preferred — matches `normalize_target_margin_percent`, keeps the canonical rule importable by `business_tzinfo` if needed).
2. **Onboarding inclusion:** mandatory (recommended) or defer to Settings-only. If included, the onboarding PATCH must also send `timezone`.
3. **Select granularity:** region-grouped `<optgroup>` vs flat alphabetical (flat is acceptable v1).
4. Whether to display the effective "UTC" label for `''` in the select or leave a literal "—" placeholder plus an explicit `UTC` option. Recommendation: an explicit `UTC` option so the label is unambiguous and saves as `''`.
