# App Settings — Implementation Spec

- **Implements:** [`../prd/app-settings.md`](../prd/app-settings.md)
- **Conventions:** [`README.md`](README.md)
- **Django app:** `app_settings` · **Build order:** second (everything reads it)

## 1. Models

**`StoreSettings`** — a singleton, `pk = 1`, created by migration and guarded by `CHECK (id = 1)`.

| Column | Type | Notes |
| --- | --- | --- |
| `business_name` | varchar(100), not null | seeded `MY STORE` — a neutral placeholder, never the project name ([`../base.md`](../base.md) "Identity on documents"); the first-run card or App Settings replaces it |
| `phone` | varchar(50), not null | seeded `—` |
| `email`, `website` | varchar, null | case preserved |
| `logo` | file, null | `upload_to=logos/`, replaced atomically (write temp, `os.replace`) |
| `timezone` | varchar(64), not null | IANA canonical, default `Pacific/Pohnpei` |
| `currency` | char(3), not null | ISO 4217, default `USD` |
| `default_margin` | DECIMAL(5,2) | 0–100, default 30 |
| `default_credit_limit` | DECIMAL(12,2) | > 0, default 100 |
| `idle_timeout_minutes` | smallint | 1–120, default 15 |
| `theme_default` | enum(`LIGHT`,`DARK`) | default `LIGHT` |
| `localisation_frozen_at` | datetime, null | set when the first session is posted |
| `first_run_completed_at` | datetime, null | drives the Business info card and its banner |
| `version` | int | optimistic locking |

**`TaxCategory`**: `name` (unique, uppercased), `is_archived`. **`TaxRate`**: `category` FK, `rate` DECIMAL(5,2), `effective_from` date, `created_by`, `reason`; unique `(category, effective_from)`; the rate in force for a sale is `max(effective_from <= sale_date)`.

**`ShortcutBinding`**: `action` (unique, from the fixed action list in `sales.md` §11), `combo` (unique), `updated_by`; no row = default from code.

**`AppSettingsAuditEntry`** extends `AuditBase` with `tab`.

## 2. Services

| Function | Behaviour |
| --- | --- |
| `get()` | request-scoped cache of the singleton; a write bumps `version` and clears it |
| `update(tab, actor, data, reason)` | validates per tab, writes audit per field, `Idempotency-Key` `app_settings.update` |
| `on_session_posted(sender, session, **kw)` | signal receiver for `core.events.session_posted`: sets `localisation_frozen_at` once, inside the posting transaction. This app knows the *fact*, not the caller — `close` never imports it |
| `tax_rate_for(category, on_date)` | the versioned lookup; used by Sales |
| `timezone_choices()` | reads the generated fixture (§4) |
| `set_logo(file, actor)` | validates content type (`image/png|jpeg|webp`) and size ≤ 5 MB, rejects SVG by magic-byte sniff, writes atomically |

## 3. Freeze

`PATCH /api/settings/localisation` returns `409 localisation_frozen` when `localisation_frozen_at` is set, with the PRD's message including the session reference. The check is re-run inside the transaction — a concurrent close that wins the race must not be overwritten.

## 4. Timezone list

`manage.py build_timezone_list` parses IANA `zone1970.tab` from the pinned `tzdata` distribution and writes `app_settings/data/timezones.json` (canonical zones only, with display labels). The build stamps the tzdata version into the file; the API serves that file. No runtime parsing, no `Intl.supportedValuesOf`.

`GET /api/settings/localisation/options` → `{timezones: [{id, label}], currencies: [{code, symbol}]}`.

## 5. API

| Method | Path | Tab |
| --- | --- | --- |
| `GET/PATCH` | `/api/settings/business` | Business info (+ `POST /logo`) |
| `GET` | `/api/shop` | public shell read — `business_name`, `logo_url`, `currency`, `timezone`; no writes (ADR 0032) |
| `GET/PATCH` | `/api/settings/localisation` | Localisation (409 after freeze) |
| `GET/PATCH` | `/api/settings/localisation/options` | reference data |
| `GET/POST` | `/api/settings/tax/categories` | Tax (admin write, manager read) |
| `POST` | `/api/settings/tax/categories/{id}/rates` | new effective-from rate; never an in-place edit |
| `POST` | `/api/settings/tax/categories/{id}/archive` | `{reason}`; warns with active-product count |
| `GET/PATCH` | `/api/settings/defaults` | margin, credit limit |
| `GET/PATCH` | `/api/settings/interface` | theme default, shortcuts (+ `POST /reset`) |
| `GET/PATCH` | `/api/settings/security` | idle timeout |
| `GET` | `/api/settings/backups` | run list (admin write, manager read) — data owned by `close` |
| `GET/PATCH` | `/api/settings/backups/destination` | the export directory in force; PATCH is admin only, tests exists/directory/writable **before** saving, and audits old → new (PRD §6.3) |
| `GET` | `/api/settings/backups/files` | the files in that directory: name, size, time, hash (PRD §6.6) |
| `POST` | `/api/settings/backups/restore` | `{filename \| upload, confirm: "RESTORE"}`; admin only; refuses while a trading session is open or a restore is running; takes the safety dump first (PRD §6.6) |
| `GET/POST` | `/api/settings/denominations` | editor — `{value, label, kind, reason}` adds a row; data owned by `close` |
| `POST` | `/api/settings/denominations/{id}/retire` | `{reason}`; deactivates the row, never deletes it |
| `GET` | `/api/settings/audit` | filterable history |
| `GET` | `/api/settings/first-run` · `POST …/skip` | card state |

## 6. Frontend

`/settings` with role-filtered tabs and URL hash (`#tax`); each tab is an independent form with its own save. Frozen values render as text with a lock and the PRD's explanation. **Go to Admin backend** is an `<a href="/admin/" target="_blank" rel="noopener">` shown to admins only. The first-run card appears once for a manager/admin when `first_run_completed_at` is null and renders as a card inside the dashboard, not a modal.

## 7. Tests

| Invariant | Test |
| --- | --- |
| Singleton | a second row cannot be inserted (constraint) |
| Seed | fresh install has `STANDARD 0%`, `EXEMPT 0%`, USD, `Pacific/Pohnpei`, 13 denominations (6 coins, 7 notes) |
| Identity | no seeded value and no rendered document contains the project name; receipts render `business_name` alone |
| Zone list | `Pacific/Pohnpei` present, `Pacific/Ponape` absent, file carries a tzdata version |
| Freeze | PATCH succeeds before the first post, 409 after, including under two concurrent requests |
| Tax versioning | adding 12% leaves an existing sale's tax line unchanged |
| Tax archive | the screen renders the count from the inventory read (`GET /api/products?tax_category=…&status=active`); archived category still resolves on old sales |
| Shortcuts | duplicate combo → 422 naming both actions; browser-reserved combo → 422 |
| Idle | 0, −5, 121 rejected; value applied to a live session on its next request |
| Logo | 6 MB rejected, SVG rejected, PNG accepted; replacing deletes the old file |
| Audit | every changed field has an entry with old and new; reasons required exactly where the PRD lists |
| Backup destination | a missing path, a file and an unwritable path are each refused with the sentence a run would fail with; a valid one saves and the next dump writes there; the change is audited old → new |
| Restore rails | a manager, a wrong confirmation and an open trading session each refuse; a successful restore records the safety dump, reloads and verifies the counts; a failed verification is reported as a failure |
| Coupling | `import app_settings.services` imports no other app's models; cross-app reads go through the caller's named service functions only |
| Public shell read | anonymous, cashier, manager and admin get the same four keys with the seeded values; a cashier is still 403 on every `/api/settings/*` read; `Cache-Control: no-store`; no business row written |

## 8. Decisions where the PRD is silent

| # | Decision | Why |
| --- | --- | --- |
| A1 | Singleton as `pk=1` with a check constraint | no "which row?" bug, no `ordering` ambiguity |
| A2 | Timezone list generated at build into a JSON fixture | deterministic output, no runtime tzdata parsing, tzdata version visible |
| A3 | `localisation_frozen_at` written by the close transaction | one writer, and the freeze cannot happen without an actual post |
| A4 | Logo rejected by magic bytes, not extension | an `.png` that is HTML is still stored XSS |
| A5 | Shortcuts stored sparsely (no row = default) | reset-to-default becomes a delete, and new actions ship with a default |
| A6 | The public shell read is one `/api/shop` route, not a split of the settings routes | The sign-in screen needs identity before a session and the till needs currency as a cashier; one projection of the same singleton unblocks both, keeps every management route manager/admin, and avoids a second source of truth |
