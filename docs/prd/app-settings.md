# App Settings — Product Requirements Document

## Status

- **Status:** Draft for review
- **Date:** 2026-12-06
- **Owner:** Product / Engineering
- **Related:** [`../base.md`](../base.md), [`sales.md`](sales.md), [`inventory.md`](inventory.md), [`customers.md`](customers.md), [`close.md`](close.md), [`dashboard.md`](dashboard.md), [`users.md`](users.md), [`../glossary.md`](../glossary.md), [`../spec/app-settings.md`](../spec/app-settings.md) (implementation spec)
- **ADRs:** [`../adr/0002-fixed-role-capabilities.md`](../adr/0002-fixed-role-capabilities.md), [`../adr/0009-backup-runs-are-recorded.md`](../adr/0009-backup-runs-are-recorded.md), [`../adr/0012-idle-timeout-configurable.md`](../adr/0012-idle-timeout-configurable.md)
- **Back-office area:** App Settings

## Purpose

Define the v1 App Settings area: the shop's business identity, its localisation (timezone and currency), tax categories and rates, the operational defaults other features prefill from, the interface defaults (theme, keyboard shortcuts, sign-in idle timeout), the backup panel, and the denomination editor the close register reads.

This PRD is the single owner of every setting the rest of the app reads. Role capabilities are **not** settings ([ADR 0002](../adr/0002-fixed-role-capabilities.md)).

## Problem

Six PRDs already read values that nothing owns yet: the timezone that every date bucket depends on, the currency every amount is labelled with, tax rates, the default margin, the default credit limit, the keyboard map, and the backup list. Without this area:

- the timezone and currency would be code constants, wrong for the shop and impossible to correct;
- a tax rate change would have nowhere to live, and historical receipts would have no record of the rate they charged;
- nobody could add a coin or note to the close sheet without a migration;
- the backup evidence would be visible only through Django admin;
- a manager would have to ask the owner to change the default margin.

## Goals

- One place that owns every setting, with one rule for who may change what.
- Localisation set before trading and frozen once the books are final.
- Tax rates that can move without rewriting history.
- Operational defaults a manager can change without an admin.
- A backup panel that lists runs, triggers them, and gets a verified copy off the machine.
- Every change audited, with a reason where a mistake would be expensive.

## Non-goals (v1)

- Editing roles, permissions or capability lists ([ADR 0002](../adr/0002-fixed-role-capabilities.md)).
- A setup wizard, tour or multi-step onboarding (replaced by the single Business Info card, §8).
- Multi-currency, exchange rates or currency conversion.
- Multi-jurisdiction tax, per-region tax, or tax-exclusive pricing.
- Per-user keyboard shortcuts (the map is shop-wide), and per-user theme *storage* beyond the local override.
- Encryption of backup files, backup retention policy or scheduled backups.
- Downloading a backup from App Settings by a cashier — the cashier path is the dashboard card (§6.4).
- Logo variants (light/dark/favicon) or image editing.
- Importing or exporting settings, or copying settings between installs.
- "Terminal configuration" — there is no terminal, no drawer and no printer in v1; the phrase is removed from `base.md`.

## Users and permissions

Sections are tabs; each tab is independently permitted. A cashier never sees this area at all — [`../base.md`](../base.md) "Navigation" hides `Users` and `App Settings` from that role — so a cashier's only settings-adjacent action is the dashboard's backup export.

| Tab | Admin | Manager | Cashier |
| --- | --- | --- | --- |
| Business Info — name, phone, email, website, logo | write | write | — |
| Localisation — timezone, currency | write | read³ | — |
| Tax — categories and rates | write | read | — |
| Defaults — margin, credit limit | write | write | — |
| Interface — theme default, keyboard shortcuts | write | write | — |
| Security — sign-in idle timeout | write | write | — |
| Backups — run list, trigger, export | write | read + trigger | — |
| Denominations | write | — | — |
| Shop shell read — GET /api/shop (not a tab) | any, incl. anonymous | any, incl. anonymous | any, incl. anonymous |

Notes:

- ¹ A cashier cannot open App Settings. Their trigger and export path is the Dashboard backup card: triggering a backup is open to every role, while a cashier's **export or download** requires **manager/admin approval with username + PIN** (§6.4), with actor and approver both recorded.
- ² Managers see the run list and may trigger a run here; **export and download from this tab are admin-only** — that is the "read + trigger" split in the row above.
- ⁴ Role capabilities are deliberately absent from this table; there is no permission editor ([ADR 0002](../adr/0002-fixed-role-capabilities.md)).
- ³ Managers see Localisation read-only and cannot edit it at all once it is frozen (§2.3).
- ⁵ GET /api/shop is the one settings read outside the area: it returns business_name, logo_url, currency and timezone to an anonymous caller and to every signed-in role, writes nothing and is not audited. It exposes no management field and gives no access to /settings or any /api/settings/* route.
- "Go to Admin backend" is visible to `ADMIN` only and opens the Django admin in a new tab.

## Definitions

| Term | Meaning |
| --- | --- |
| **Business info** | The shop's own identity: name, phone, email, website, logo. Printed on receipts and the close report, shown on the sign-in screen. |
| **Localisation** | The shop timezone (IANA name) and currency (ISO 4217 code) — the two settings every date bucket and every amount depends on. |
| **Frozen** | A setting that can no longer be changed through the interface because a session has been posted. |
| **Tax category** | A named rate band (e.g. `STANDARD`, `EXEMPT`) that products reference and sale lines snapshot. |
| **Rate version** | One row of a tax category's rate history: an amount and the date it took effect. |
| **Operational default** | A value prefilled into another screen: product margin, customer credit limit. |
| **Denomination** | A coin or note in the store's currency, with value, label, kind and display order. Owned by Close, edited here. |
| **Backup run** | One dump attempt with start, finish, status, size, filename, actor and surface ([ADR 0009](../adr/0009-backup-runs-are-recorded.md)). |
| **Export** | Writing a successful run's file to the configured export directory, verified by re-reading it and comparing hashes. |

## Functional requirements

### 1. Business Info

| Field | Required | Notes |
| --- | --- | --- |
| Business name | Yes | 1–100 characters, shown on receipts, the close report and the sign-in screen. It is the **only name printed on a document** — the project name never appears ([`../base.md`](../base.md) "Identity on documents"). |
| Phone | Yes | Free text, up to 50 characters. |
| Email | No | Validated when provided; case preserved. |
| Website | No | Validated URL when provided; case preserved; rendered as a link. |
| Logo | No | PNG, JPEG or WebP, **≤ 5 MB**. SVG is rejected. Stored on local disk and served by the app, so it renders offline. |

- The logo renders at the top of receipts, the close report header and the sign-in card; when absent, the business name alone is shown, never a broken placeholder.
- Changing any field is audited; no reason is required.
- The logo is stored under a stable filename and replaced atomically on upload, so a page loading mid-upload does not see a half-written file.

### 2. Localisation

#### 2.1 Timezone

- The timezone is an **IANA name** from a list the **server** generates: a pinned tzdata, filtered to canonical zones via IANA's `zone1970.tab` so legacy links are excluded. The list is served by the API; the frontend never derives it from `Intl.supportedValuesOf`, whose output is stale and alias-ridden (it offers `Pacific/Ponape` for some zones and omits canonical names).
- Submissions are validated server-side against the same list; an unknown or legacy name is rejected.
- The browser's zone is offered as the default in the Business Info card and on this tab, never applied silently.

#### 2.2 Currency

- An **ISO 4217 code** from a fixed list; symbol and display pattern come from the locale data, and all money stays a 2dp `Decimal`.
- One currency per install; there is no conversion and no second currency anywhere.

#### 2.3 Freezing

- Both values are editable while **no session has been posted**.
- The **first posted session freezes them permanently** ([ADR 0005](../adr/0005-trading-session.md)'s boundary). After that the tab is read-only for everyone, including admin, and says why:

  > "Localisation is locked: session S-000001 was closed on 6 Dec. Changing the timezone or currency now would reinterpret every past report."

- A change made while unfrozen requires a reason and is audited with old and new values.
- Correcting a mis-set zone after freeze is an administrative data operation, not a settings edit; this PRD provides no button for it.

### 3. Tax

- **Categories**: name (unique, uppercased), rate, archived flag. Seeded with `STANDARD` at **0%** — the v1 shop is in Micronesia, which levies no sales tax — and `EXEMPT` at 0%. Both remain versioned and editable, so the day a rate applies it is a new rate row, not a code change.
- **Rates are versioned**: creating a change adds a new row with `effective_from = today`; there is no back-dating and no editing of a past rate.
- A sale line **snapshots the rate it applied**; changing a rate never alters a posted sale, a receipt or a close report.
- Products keep their category reference; archiving a category is allowed with a warning listing how many active products use it, and those products keep working.
- A rate must be ≥ 0 and ≤ 100, 2dp. Editing rates and categories is **admin-only**; managers see the tab read-only.
- Every rate change is audited with old, new, effective date and a required reason.

### 4. Defaults

- **Global default margin** — a percentage (0–100, 2dp) used by Inventory to prefill a proposed retail price from cost when a product is created or received. It never overwrites a price an operator typed, and it is not used during repack execution.
- **Global default credit limit** — money, 2dp, **> 0**, prefilled into a new customer credit profile and editable per customer afterwards.
- Both require a reason on change and are audited. Both are manager-editable.

### 5. Interface

- **Theme default** — Light or Dark, applied to new accounts and to any device that has not chosen. A user's own toggle always wins and is stored with their session/device preference; changing the shop default never overrides an explicit choice.
- **Keyboard shortcuts** — the shop-wide map from [`sales.md`](sales.md) §11:
  - only the documented actions are bindable; each action has at most one shortcut;
  - a duplicate binding is rejected with the conflicting action named;
  - browser-reserved combinations (browser shortcuts such as `Ctrl+W`, `F5`, `Ctrl+Shift+I`) are rejected;
  - a per-row **Reset to default** and a **Reset all** exist; an empty binding is allowed and shows as "unbound" in the till's help overlay.
- Changes apply to the till on next load; a reason is not required.

### 6. Backups

#### 6.1 Run list

- The last 50 runs, newest first: started, finished, status (`RUNNING` / `SUCCEEDED` / `FAILED`), size, filename, triggered by, surface (`CLOSE` / `DASHBOARD` / `SETTINGS`), and the error on failure.
- A `RUNNING` row older than ten minutes renders "did not finish" — the dashboard's rule, applied here too.

#### 6.2 Trigger

- **Back up now** runs the same dump the close prompt runs; one run at a time; the button is disabled while a run is `RUNNING`.

#### 6.3 Export

- **Export a copy** writes the selected run's file to the configured **export directory** (a mounted volume), then **re-reads the file and compares its hash** before reporting success.
- **The destination is visible and settable from the panel.** It shows the path in force — the deployment's `BACKUP_EXPORT_DIR` unless App Settings overrides it — and an admin may change it: an absolute path, **tested before it is saved** (exists, is a directory, the app can write to it), stored in App Settings, audited with old and new. A path that fails the test is refused with the sentence the run would have failed with. Runners read the stored path, so a corrected destination takes effect on the next run without a redeploy; the environment value stays the default for a fresh install.
- If the directory is missing, unwritable, or the hash differs: the export fails loudly with the reason, and no success state is shown.
- The export is audited with actor, approver (when applicable), filename, size and hash.
- Per-OS mounting differs and is documented; the app always sees a POSIX path, and the browser download remains the fallback that behaves identically on every host.

#### 6.4 Download and the cashier path

- **Download** saves the file through the browser. **Managers and admins export and download directly**; a cashier does not reach this tab at all.
- From the **Dashboard backup card**, any role may trigger a backup, but a **cashier's export or download** requires a **manager/admin username + PIN approval** — the same second-person rule as overrides ([`users.md`](users.md) §4) — with actor and approver both recorded. With no manager present, the cashier's copy is unavailable.
- Downloading is never silent: the confirmation names the file, its size and where it goes.

#### 6.5 Restore drill

- A restore drill is part of acceptance: download a file, restore it into a scratch install, and confirm a session, its sales and its close record are intact.
- The documented restore procedure lives with the deployment docs ([`../ops/restore.md`](../ops/restore.md)), and the drill uses it.

#### 6.6 Restore from a file

- An admin can restore a dump **from the panel**: the files in the published export directory are listed (name, size, time, hash) and a dump may also be uploaded. Restoring replaces the whole database, so the rails are part of the requirement, not advice:
  - **admin only**, and the confirmation requires typing `RESTORE`;
  - the app takes a **safety dump** first — recorded as a `BackupRun` — and refuses to continue if it fails;
  - the restore runs with the application in **maintenance mode**: no writes and no new sessions. It refuses to start while a trading session is open; the screen says why, and the operator closes the session first;
  - afterwards the app verifies the loaded data against the dump (the sale count and the last sale number it reported) and states the result; a failed verification is a loud failure, never a success;
  - actor, file, hash, the safety dump and the outcome are audited.
- The panel never hides the risk: the confirmation names the file, its size and that every record after it will be lost.

### 7. Denominations

- The set of coins and notes: value (money 2dp), label, kind (`COIN` / `BILL`), display order, active flag.
- Seeded at install with the USD set the close register counts: coins **1¢, 5¢, 10¢, 25¢, 50¢, $1**; notes **$1, $2, $5, $10, $20, $50, $100**. The close screens are generated from this data ([`close.md`](close.md) §2).
- Adding or retiring a denomination requires a reason and is audited. A denomination can be deactivated rather than deleted, so historical close records keep resolving.
- Editing is admin-only.

### 8. First-run Business Info card

- On the first sign-in by a manager or admin, a **single card** titled "Business info" is shown: business name (required), phone (required), timezone (prefilled from the browser's IANA zone), currency (prefilled from the locale), logo (optional).
- It is **not a wizard**: one card, one save, no steps, no tour.
- It is **skippable**. Skipping leaves defaults in place and a banner persists on the dashboard and at the top of App Settings until the fields are saved.
- Until the first session is posted, timezone and currency remain editable on the Localisation tab; after that they freeze (§2.3).
- The card never blocks the till, and never appears for a cashier.

### 9. Saving, validation and audit

- Each tab saves independently; nothing is saved implicitly by switching tabs.
- Navigating away from a tab with unsaved changes prompts ([`../base.md`](../base.md) "Navigation").
- Validation is server-side and inline; a rejected save preserves the entered values.
- Every changed field writes an audit entry: tab, field, old value, new value, actor, timestamp, reason where required.
- Reasons are required for: timezone/currency changes (while unfrozen), tax rate and category changes, default margin, default credit limit, idle timeout, denomination changes.
- Secrets and credentials are never stored in settings.

## UI/UX requirements

- **Tabs**, horizontal, role-filtered, deep-linkable (`#tax`, `#backups`), keyboard navigable as a tablist; on mobile they collapse into a scrolling strip.
- Each tab is a card with a short description of what the value affects, so a manager knows why the timezone matters before changing it.
- Read-only tabs render their fields disabled with a one-line explanation, never hidden — a manager seeing the tax rate is the point.
- **Go to Admin backend** appears in the page header for admins only, opens `/admin` in a new tab, and carries `rel="noopener"`.
- Frozen values render as text with a lock icon and the reason; no disabled form fields that look editable.
- The unsaved-changes prompt is a dialog with "Stay" as the default action.
- Loading, empty, error and success states per tab; a failed save never loses input.
- Keyboard-first: every control reachable by tab, radio groups for Light/Dark, number inputs with steppers for minutes and margins.

## Data and audit requirements

- Owned models: `StoreSettings` (singleton), `TaxCategory`, `TaxRate` (versioned, `effective_from`), `ShortcutBinding`, `AppSettingsAuditEntry`.
- `Denomination` is owned by Close and edited here; `BackupRun` is owned by Close/ops and read here ([ADR 0009](../adr/0009-backup-runs-are-recorded.md)).
- The sale line's `tax_rate_applied` snapshot is owned by Sales; this PRD only supplies the rate that applies at the moment of the sale.
- Settings are server-authoritative: the frontend reads them per page load, caches nothing across loads, and never derives a value (timezone list, currency list, shortcut map) locally.
- Audit entries are immutable and never deleted.
- Money is 2dp `Decimal`; percentages are 2dp `Decimal`; minutes are integers.
- The singleton row is created by migration, so no screen has to handle "settings do not exist yet".

## Dependencies

| Dependency | Why |
| --- | --- |
| Sales | Consumes tax categories and rates, the shortcut map, and the theme default; supplies the sale-line rate snapshot this area's history depends on. |
| Inventory | Consumes the default margin for product/receive prefill and the tax categories on products. |
| Customers | Consumes the global default credit limit for new credit profiles. |
| Close | Owns denominations (edited here), the business name and currency on the report, and the backup runs listed here. |
| Dashboard | Owns the cashier-facing export entry point and reads timezone, currency, business name and backup state. |
| Users / RBAC | Roles and the idle timeout this area configures; the approval mechanism used for cashier exports. |
| Base doc | Owns the timezone convention (`base.md` "Time conventions") and the navigation rule that hides this area from cashiers. |

## Reporting requirements (v1 minimum)

- **Settings change history**: filterable by tab and date, showing field, old, new, who and why.
- **Backup run list**: as §6.1, with the ability to see the error for a failed run.
- No exports, no scheduled summaries.

## Deferred / Future

| Item | Why deferred | Follow-up |
| --- | --- | --- |
| Encrypted backup archives | A passphrase nobody wrote down turns a recoverable crash into an unrecoverable one | Ops spec |
| Backup retention and pruning UI | Retention is a documented host policy — 30 days, upgrade dumps exempt ([`../ops/deployment.md`](../ops/deployment.md), [ADR 0030](../adr/0030-dumps-live-30-days-and-leave-the-machine.md)) — and a half-built UI invites deleting the only pre-corruption dump | Not planned |
| Scheduled / automatic backups | Manual prompt plus dashboard trigger covers the need | Ops spec |
| Per-user keyboard shortcuts | Shop-wide map is sufficient for one till | Interface v2 |
| Multi-currency, exchange rates | Single-currency shop | Multi-currency spec |
| Multi-jurisdiction tax | One shop, one jurisdiction | Tax v2 |
| Logo variants, favicon generation | One logo is enough in v1 | Branding spec |
| Settings import/export between installs | Not needed for a single shop | Ops spec |
| Admin "unfreeze localisation" flow | A data operation, not a toggle | Migration runbook |

## Cross-PRD notes

- [`users.md`](users.md) §3.4 and its dependency row: the idle timeout is no longer fixed in code; it is manager-editable per [ADR 0012](../adr/0012-idle-timeout-configurable.md), and the absolute limit stays fixed at 12 hours.
- [`base.md`](../base.md): the App Settings feature line drops "receipt and terminal configuration" in favour of business info, localisation, tax, defaults, interface, backups and denominations; the onboarding non-goal becomes "no setup wizard", with the single Business Info card permitted here.
- [`close.md`](close.md)'s deferred "denomination editor UI → App Settings" is delivered by §7.
- [`dashboard.md`](dashboard.md) gains the cashier export action with manager approval (§6.4) and the matching acceptance criterion.
- [`customers.md`](customers.md) and [`inventory.md`](inventory.md) dependency rows now name this PRD rather than a future "App Settings" promise.

## Acceptance criteria

1. **Tabs and access**: App Settings renders as role-filtered, deep-linkable tabs; a cashier cannot reach the area; a manager sees the permitted tabs and read-only Tax and Localisation.
2. **Business info**: name and phone are required, email and website validated, logo accepts PNG/JPEG/WebP up to 5 MB and rejects SVG; the logo appears on receipts, the close report and the sign-in screen.
3. **Timezone list**: the list comes from the server, contains canonical zones only (no `Pacific/Ponape`-style legacy links, canonical `Pacific/Pohnpei` present when tzdata provides it), and rejects an unknown or legacy name on submit.
4. **Freezing**: timezone and currency are editable until the first session is posted, then read-only for everyone with the stated explanation; a pre-freeze change requires a reason and is audited.
5. **Tax history**: changing a rate adds an effective-from row rather than editing the old one; a posted sale's tax line is unchanged afterwards; the sale line carries the rate it applied.
6. **Tax archive**: archiving a category warns with the active product count and leaves existing products working.
7. **Defaults**: margin and credit limit are manager-editable, validated, audited, and require a reason; the credit limit must be > 0.
8. **Theme**: the shop default applies to new accounts and devices that have not chosen; a user's explicit choice survives a change to the default.
9. **Shortcuts**: only documented actions are bindable, duplicates and browser-reserved keys are rejected, reset-to-default works per row and globally.
10. **Idle timeout**: a manager can set 1–120 minutes; the absolute 12-hour limit is unchanged and not exposed; no "never" value is accepted; `POS_DISABLE_IDLE_TIMEOUT` is honoured only with `DEBUG`.
11. **Backup list**: runs show status, size, filename, actor, surface and failure reason; a stale `RUNNING` row renders "did not finish".
12. **Trigger**: Back up now runs one dump at a time and updates the list.
13. **Export**: writing to the configured directory re-reads the file and compares hashes before reporting success; a missing or unwritable path fails loudly.
14. **Cashier export**: the dashboard path requires manager/admin username + PIN, is unavailable with no approver, and records actor and approver.
15. **Denominations**: the close screens are generated from the data; a denomination can be deactivated without invalidating an old close record; every change is audited.
16. **First-run card**: a manager's first sign-in offers the Business Info card; skipping leaves defaults and a persistent banner; it never appears for a cashier and never blocks the till.
17. **Audit**: every changed field is recorded with old and new values; reasons are required exactly where listed; the history is filterable by tab.
18. **Restore drill**: a downloaded backup restores into a scratch install with a session, its sales and its close record intact.

## Open questions

None. Any implementation-detail ambiguity should be captured in a follow-up implementation/spec document, not as a PRD open question.
