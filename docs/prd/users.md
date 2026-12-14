# Users — Product Requirements Document

## Status

- **Status:** Draft for review
- **Date:** 2026-12-06
- **Owner:** Product / Engineering
- **Related:** [`../base.md`](../base.md), [`inventory.md`](inventory.md), [`inventory-adjustments.md`](inventory-adjustments.md), [`sales.md`](sales.md), [`customers.md`](customers.md), [`../glossary.md`](../glossary.md), [`../spec/users.md`](../spec/users.md) (implementation spec)
- **ADRs:** [`../adr/0001-role-model.md`](../adr/0001-role-model.md), [`../adr/0002-fixed-role-capabilities.md`](../adr/0002-fixed-role-capabilities.md), [`../adr/0003-credentials-and-sessions.md`](../adr/0003-credentials-and-sessions.md)
- **Back-office area:** Users (staff accounts, roles, authentication)

## Purpose

Define the v1 Users capability for the POS web app: staff accounts, the three fixed roles and what each may do, sign-in and sessions, the credential model (password and PIN), the supervisor approval contract that Sales depends on, the staff management screens, the user audit trail, and the bootstrap and development seed accounts.

This PRD is the source for planning and implementation of the Users area. Anything not listed here is out of scope unless added explicitly.

## Problem

The business currently runs on paper, with a single shared login doing everything. Without a Users capability the app cannot:

- attribute a sale, tender line, stock movement, payment or settlement to a named person;
- stop a cashier from pricing stock, granting discounts, receiving goods, or touching credit;
- let a cashier finish a sale that needs an override while no manager is on the floor;
- stop a till left signed in from acting as a manager;
- let a cashier read the day's figures to report them to an absent manager;
- give the shop's technical operator backend access without also giving them a till login;
- answer "who changed this account, and who was signed in at 14:10".

## Goals

- Named accounts with exactly one of three roles, and a single place that decides what a role may do.
- Fast sign-in at a shared till without weakening the account that reaches the Django backend.
- Automatic, auditable sign-out so a session cannot outlive the operator's presence.
- A supervisor approval path that is quick at the counter and always involves a second person.
- An immutable record of account changes, sign-in events and approvals.
- Accounts that are archived, never deleted, and whose usernames are never re-used.

## Non-goals (v1)

- Self-service password reset by email (no SMTP in the stack).
- SSO, LDAP, 2FA, hardware tokens.
- Configurable roles, per-permission checkboxes, or permission editing in App Settings (see [ADR 0002](../adr/0002-fixed-role-capabilities.md)).
- PIN sign-in for the `ADMIN` role (see [ADR 0003](../adr/0003-credentials-and-sessions.md)).
- Remote supervisor approval from another device, or queued approval requests.
- Cashier self-approval caps for discount, price override or credit.
- Manual early unlock of a locked account.
- A per-account session cap; concurrent sessions are allowed.
- HR/employment fields (hire date, wage, emergency contact), staff time clock or attendance.
- "Sign out all sessions", session inspection, or forced sign-out by an admin (archiving is the mechanism).
- Receipt-name badges, PIN printing, or barcode staff cards.
- Onboarding/setup wizard (recorded as a v1 non-goal in [`../base.md`](../base.md)).

## Users and permissions

| Capability | Cashier | Manager | Admin |
| --- | --- | --- | --- |
| View dashboard | Yes (view-only) | Yes | Yes |
| Trigger a backup | Yes | Yes | Yes |
| Export / download a backup copy | With manager approval | Yes | Yes |
| Ring sales, tender, complete sales | Yes | Yes | Yes |
| Price override / discount / credit override | Via supervisor approval (§4) | Yes | Yes |
| Cheque tender | No | Yes | Yes |
| View receipts | Yes (view-only) | Yes | Yes |
| Open / post a trading session | Yes | Yes | Yes |
| Void a sale in the open session | Yes | Yes | Yes |
| Return against a posted sale | No | Yes | Yes |
| Browse sales manager (list, detail, receipts) | Yes | Yes | Yes |
| Close the register (count, remove, reconcile) | Yes | Yes | Yes |
| View close records and download reports | Yes | Yes | Yes |
| Product catalogue create/edit/archive | No | Yes | Yes |
| View suppliers (list and detail) | Yes | Yes | Yes |
| Create/edit/archive suppliers | No | Yes | Yes |
| Define repack mappings | No | Yes | Yes |
| Execute repack | Yes | Yes | Yes |
| Receive stock, opening stock | No | Yes | Yes |
| Start a stock adjustment (create an `OPEN` sheet) | No | Yes | Yes |
| Populate a stock count sheet (counted quantity, cause and note while `OPEN`) | Yes | Yes | Yes |
| Post a stock adjustment | No | Yes | Yes |
| View adjustments and the stock variance report | Yes | Yes | Yes |
| Record / settle owner contribution | No | Yes | Yes |
| Customer create/edit/archive | No | Yes | Yes |
| Pay on account | Yes | Yes | Yes |
| Staff list | No | Yes | Yes |
| Create/edit/archive cashier and manager accounts | No | Yes | Yes |
| Create/edit/archive admin accounts | No | No | Yes |
| Change role to cashier or manager | No | Yes | Yes |
| Change role to admin | No | No | Yes |
| Reset password / PIN on cashier and manager accounts | No | Yes | Yes |
| Reset password / PIN on admin accounts | No | No | Yes |
| View user audit trail | No | Cashier and manager accounts only | All accounts |
| Approve another user's override | No | Yes | Yes |
| Django admin backend | No | No | Yes |

Notes:

- **Cashiers may view the dashboard read-only** — every tile, no hidden figures. The shop is often run with the manager off site; the cashier must be able to read the day's figures and summarise them. The only controls a cashier gets there are **Close** (a link into the close register) and **Back up now**, both of which every role may use ([`dashboard.md`](dashboard.md)).
- **Users and customers are separate domains.** An `ADMIN` account is a system role and may or may not be the person who owns the business. The Customers "owner account" is a customer record (§Definitions in [`customers.md`](customers.md)) and has no bearing on sign-in, roles or permissions.
- **Manager authority is bounded by role, not by ownership of the record.** Managers act on accounts whose role is `CASHIER` or `MANAGER`; admin accounts are visible but read-only to them (§2.3).

## Definitions

| Term | Meaning |
| --- | --- |
| **User** | A staff account that can sign in: username, display name, role, credentials, status. Owned by the Users app. |
| **Role** | Exactly one of `CASHIER`, `MANAGER`, `ADMIN`. The single source of truth for authorisation. |
| **Cashier** | The on-floor operator role: rings sales, takes payment, executes repack, records pay-on-account payments, views receipts and dashboard. |
| **Manager** | Operational authority: catalogue, receiving, mappings, opening stock, customers, credits, settlements, overrides; plus staff administration up to the manager role. |
| **Admin** | Manager authority, staff administration over every account, and the Django admin backend (`is_staff` + `is_superuser`). |
| **Operator** | The user credited with an action at the moment it happens. Distinct from the business owner. |
| **Password** | The full-strength credential. Required for every account; the only credential accepted for `ADMIN` sign-in. |
| **PIN** | A 4–6 digit secondary credential. Used for cashier/manager sign-in and for re-authenticating a supervisor inside the approval modal. Not a replacement for the password on admin accounts. |
| **Sign-in** | Authenticating a username with a password or PIN, creating a server-side session. |
| **Session** | The authenticated state between sign-in and sign-out/expiry, identified by a server-side session record. |
| **Idle timeout** | 15 minutes without a request ends the session by default; configurable 1–120 minutes in App Settings (§Idle timeout policy), never "never". |
| **Absolute session limit** | 12 hours from sign-in ends the session regardless of activity. |
| **Lockout** | Temporary rejection of all credentials for an account after repeated failures (§3.3). |
| **`must_change_password`** | Account flag forcing the owner to set a new password before any other action, used when someone else chose the password. |
| **Actor** | The signed-in user attempting the blocked action. |
| **Approver** | A manager or admin who authorises the actor's action in the approval modal; always a different account from the actor. |
| **Archived user** | A user with `is_active = false`: cannot sign in, keeps history, restorable, username permanently reserved. |
| **Bootstrap** | The one-time, interactive creation of the first admin account on a new deployment (§6.1). |

## Functional requirements

### 1. User records

#### 1.1 Fields

| Field | Required | Notes |
| --- | --- | --- |
| Username | Yes | Login identifier. Unique (case-insensitive), immutable after creation, 3–150 characters, no spaces. Case is preserved as entered. |
| Display name | Yes | Human-readable name shown on receipts, tender lines, audit entries and the staff list. Non-empty after trimming. Uppercased on entry per the input convention in [`../base.md`](../base.md). |
| Email | No | Validated as an email address when provided. Not unique; not used for anything that sends mail in v1. Case preserved. |
| Phone | No | Free text. |
| Role | Yes | `CASHIER` / `MANAGER` / `ADMIN`. Default `CASHIER` on the create form. |
| PIN | Yes | 4–6 digits. Unique among active accounts. Stored hashed, never displayed, never recoverable. |
| Password | System | Stored hashed by Django's password hasher. Never displayed, never recoverable. |
| Status | System | Active / Archived (`is_active`). Default Active. |
| `must_change_password` | System | Boolean, default on for accounts created by another user (§3.6). |
| Locked until | System | Timestamp of the lockout expiry, or empty (§3.3). |
| Last sign-in | System | Timestamp of the most recent successful sign-in; empty if never. |
| Created at / Updated at | System | Timestamps. |
| Version | System | Optimistic-locking token for edits. |

Derived, never edited directly: `is_staff` and `is_superuser` follow `role` (`ADMIN` → both true, otherwise both false), per [ADR 0001](../adr/0001-role-model.md). There is no staff number or staff code; the internal id is not shown as a business identifier.

#### 1.2 Create

- The system shall provide a **New user** form in the Users area, reachable by Manager and Admin.
- The form uses two cards: (1) identity — display name, username, role, email, phone; (2) credentials — initial password, initial PIN, and the `must_change_password` switch (default on).
- The creator types the initial password and PIN; the account is flagged `must_change_password` so the creator's choice never becomes the account's standing password (§3.6).
- Role options in the form are limited by the creator's own authority: a manager may choose `CASHIER` or `MANAGER` only (§2.3).
- Creation writes an immutable audit entry (actor, target, role, timestamp) and sets the audit entry's reason as not required.
- Creation is protected against double-submit with a server-side idempotency key.

#### 1.3 Edit

- Manager/Admin may edit display name, email, phone and role, within the authority limits of §2.3.
- Username and creation timestamp are not editable.
- Credentials are not editable as fields; they are changed via reset actions (§3.6, §3.7) or by the user on their own account page.
- Editing writes one audit entry per changed field with old and new values.
- A reason is required for role changes (§7).
- Editing is protected by optimistic locking (§9) and must not alter historical sales, tender lines, stock movements, audit entries, payments or settlements.

#### 1.4 Username immutability

- Usernames are set at creation and never changed.
- A mistyped username is corrected by **archiving the account and creating a new one**, not by renaming it.
- Rationale: the username is the identifier written into every audit entry, sale, tender line and stock movement; renaming turns one person's history into two identities' history.

#### 1.5 Archive

Users are **archived, never hard-deleted**.

- Archiving sets `is_active = false`; the record and all history remain.
- Archiving **immediately invalidates the user's live sessions** — the next request re-checks `is_active` and is rejected, so the till stops accepting them at the next click rather than at the next timeout.
- The **username remains reserved forever**; it cannot be re-used by a new account, active or archived.
- Blocked: archiving **your own** account; a manager archiving an **admin** account; archiving the **last active admin** (§2.5).
- Confirmation is required and a reason is required; the action is audited.
- An archived user cannot sign in by password or PIN, cannot be an approver, and does not appear in any selection list.
- Archived users are **read-only**: no edits, no role changes, no credential resets.

#### 1.6 Restore

- Restoring sets `is_active = true` with the role, display name and historical data unchanged.
- Allowed to Manager/Admin within the §2.3 limits (a manager may restore a cashier or manager account, never an admin account).
- Confirmation required, reason required, audited.
- Restoration never restores credentials that were reset while archived; the account keeps its last stored password and PIN.

### 2. Roles and capabilities

#### 2.1 Fixed roles

- Exactly three roles exist: `CASHIER`, `MANAGER`, `ADMIN` (see [ADR 0001](../adr/0001-role-model.md)).
- Adding a fourth role, or changing what a role may do, is a code and PRD change — never a runtime configuration change (see [ADR 0002](../adr/0002-fixed-role-capabilities.md)).

#### 2.2 Single source of capability

- The capability matrix in §Users and permissions is the authoritative statement of what each role may do; feature PRDs reference it rather than restating permissions.
- Enforcement lives in the **service layer** behind one authorisation helper, not in scattered view-level permission checks and never only in the UI.
- The UI hides or disables what a role cannot do, but hiding is a usability affordance, not the control.

#### 2.3 Manager authority limits

A manager may act only on accounts whose role is `CASHIER` or `MANAGER`:

- may create cashier and manager accounts, and edit, archive or restore them;
- may change a role between `CASHIER` and `MANAGER` (in either direction), but never to or from `ADMIN`;
- may reset the password and PIN of cashier and manager accounts;
- may **not** create an `ADMIN`, promote anyone to `ADMIN`, or edit, archive or reset any admin account;
- may read the audit trail of cashier and manager accounts, never of admin accounts.

Admin accounts are visible in the staff list to a manager but carry no actions. Attempts to act on an admin account are rejected server-side, not merely disabled in the UI.

#### 2.4 Restrictions on your own account

No user, including an admin, may:

- change their own role;
- archive their own account;
- reset their own password or PIN without knowing the current password (§3.7).

A peer with sufficient authority performs these actions instead. Self-service credential changes require the current password.

#### 2.5 Last active admin

- The system must always retain at least one active `ADMIN`.
- Demoting or archiving the last active admin is blocked with: "This is the last active admin — promote another admin first."
- The check runs inside the same transaction as the change, so two concurrent demotions cannot both succeed.

#### 2.6 Peer manager actions

A manager may demote or archive **another manager** (audited). The rule is deliberately permissive: with one or two managers, "the other manager has left and must be removed" is a real event, and the audit trail plus admin oversight covers the abuse case better than leaving a stale account with manager authority active.

### 3. Authentication and sessions

#### 3.1 Sign-in

- A single sign-in screen at the application root; any unauthenticated request redirects there.
- The form takes **username** and a **secret** field that accepts either the password or, where permitted, the PIN (§3.2).
- Usernames match **case-insensitively** but are stored as entered; `Admin` and `admin` are the same account.
- Failure returns one generic message — "Username or secret is incorrect." — with no indication of which part failed or whether the account exists.
- On success: `last_sign_in` is updated, the lockout counter is cleared, and a sign-in event is written to the audit trail (timestamp, username, client IP).
- Landing page: every signed-in user lands on the **Dashboard**, whatever their role ([`../base.md`](../base.md) "Navigation"); `Users` and `App Settings` are hidden from cashiers. If `must_change_password` is set, the change screen comes first (§3.6).

#### 3.2 PIN sign-in

- `CASHIER` and `MANAGER` may sign in with username + PIN.
- `ADMIN` may **not** sign in with a PIN, even when one is set. An admin authenticating with a PIN is rejected as an incorrect credential. The admin PIN exists solely for the approval modal (§4.3).
- Verification order: try the password first; if it fails and the account's role permits PIN sign-in, try the PIN. A failure of both counts as one failed attempt.
- Rationale and consequences are recorded in [ADR 0003](../adr/0003-credentials-and-sessions.md).

#### 3.3 Lockout

- One consecutive-failure counter per account, counting password failures, PIN failures at sign-in, and PIN failures in the approval modal.
- Threshold: **5 consecutive failures** → the account is locked for **10 minutes** from the last failure.
- While locked, every credential is rejected with "This account is locked. Try again in N minutes."
- Locks clear **automatically**; there is no manual unlock in v1. The start and the automatic clearing of a lock are both audited.
- Any successful sign-in or approved approval resets the counter to zero.

#### 3.4 Sessions

- Server-side session records; the cookie is `HttpOnly`, `SameSite=Lax`, and `Secure` whenever the app is served over HTTPS.
- **Idle timeout: 15 minutes by default** without a request ends the session. The value is configurable by a manager in App Settings (1–120 minutes, no "never"), and can be disabled **only in development** by environment ([`app-settings.md`](app-settings.md) §5, [ADR 0012](../adr/0012-idle-timeout-configurable.md)).
- **Absolute limit: 12 hours** from sign-in ends the session regardless of activity.
- Both expiries send the user to the sign-in screen with a specific message ("signed out after 15 minutes of inactivity" / "session reached its 12-hour limit").
- No work is lost to the *sale* — completion is durable — but an idle timeout mid-cart **does** lose the cart: unfinished carts are not persisted ([`sales.md`](sales.md), [ADR 0006](../adr/0006-single-sales-table-no-drafts.md)). The sign-in screen says so plainly rather than implying recovery.
- No "remember me" in v1.
- **No per-account session cap**: the owner may be signed in at home while a manager is on the till. Every action is attributed and audited, so banning concurrent sessions would cost availability for no security gain.
- The idle value is configurable (App Settings); the **12-hour absolute limit stays fixed** and is not exposed anywhere.

#### 3.5 Sign-out

- Sign-out is available on every screen and ends the session server-side (not just clearing the cookie).
- Signing out mid-sale is safe for the sale — completion is durable — but the open cart is lost, because carts are not persisted (ADR 0006).
- Sign-out writes no audit entry beyond ending the session.

#### 3.6 Forced password change

- `must_change_password` is set whenever a password is chosen by someone other than the account's owner: account creation (§1.2) and password reset (§3.7). It is **not** set by `bootstrap-admin` (§6.1) or by `seed_dev` (§6.2), where the operator set their own credential.
- Enforcement is **global**: any authenticated request carrying the flag is redirected to the change-password screen, with the sole exceptions of the change screen itself and sign-out. This includes Django's `/admin`. API requests receive a `403` with a distinct error code instead of a redirect.
- The change screen requires the new password twice; the policy is: minimum 8 characters, not equal to the username, not equal to the previous password. No character-class requirements.
- On success the flag clears, an audit entry records "forced change completed", and the user lands normally.

#### 3.7 Changing your own credentials

- A **My account** screen lets any signed-in user change their own password and their own PIN.
- Both require the **current password** as confirmation (not the PIN, which may be shared or observed).
- New PIN: 4–6 digits, distinct from the current PIN, unique among active accounts.
- New password: same policy as §3.6.
- Self-changes are audited with actor and subject being the same account, recorded as a self-change rather than a reset.
- There is **no self-service reset**: a forgotten password or PIN is reset by a manager/admin per §2.3.

### 4. Supervisor approval

#### 4.1 Scope

Sales §8 requires supervisor authorisation for **price override**, **line discount** and **credit override** performed by a cashier. Sales owns the modal UI; this PRD owns eligibility, re-authentication and the record. The modal is not used where the role already permits the action.

**Paying on account is not a credit override.** A cashier tenders any part of a sale on account without a second signature whenever the customer has a credit profile with available credit — the capability matrix above lists *Pay on account* as a cashier capability for exactly that reason. The customer's limit is a hard ceiling and an on-account sale that would exceed it is rejected for everyone ([`customers.md`](customers.md) §2.4), so nothing at the till can "override" credit. What this section calls a **credit override** is a change to the customer's credit profile or limit, which is manager/admin work in Customers, never a till dialog.

Stock adjustments are deliberately **outside this scope**: they post under role authority instead, so a manager posting their own count needs no second account ([ADR 0016](../adr/0016-stock-adjustments-are-manager-posted.md)).

#### 4.2 Eligibility

An approver must be:

- an active account;
- role `MANAGER` or `ADMIN`;
- a **different account from the actor** — a user cannot approve their own action, and a manager performing the action themselves needs no modal at all.

#### 4.3 Re-authentication

- The modal collects the approver's **username + PIN** (not password) so the approval takes seconds at the counter.
- `ADMIN` participates here with its PIN — this is the one place an admin PIN is verified.
- Verification runs the same checks as sign-in (§3.2), including the lockout counter (§3.3). A locked approver cannot approve.
- Success leaves the actor's session intact; no session is created or destroyed by approving.

#### 4.4 Record

Each approval writes an immutable record containing: sale context, action type, actor, approver, reason (**required**), old value, new value, timestamp.

#### 4.5 No supervisor present

- With no eligible approver on site, the action is simply unavailable: the control is disabled with "requires a manager".
- The sale proceeds at catalogue price. There is no queuing, no remote approval and no cashier self-approval cap in v1.

#### 4.6 Failures

- Wrong PIN, unknown username, archived account, insufficient role, or approver equal to actor each produce an inline error in the modal and do not block the sale.
- Every failure is counted against the **approver's** lockout counter and logged as an auth event.

### 5. Staff screens

#### 5.1 Staff list

Reachable from the main navigation (Manager/Admin only).

| Column | Notes |
| --- | --- |
| Display name | Primary sort key. |
| Username | Monospace, case as entered. |
| Role | Cashier / Manager / Admin badge. |
| Status | Active / Archived. |
| Contact | Email or phone; "—" when both are empty. |
| Last sign-in | Timestamp or "Never". |
| Actions | View · Edit · Archive / Restore (role-gated; no actions on admin accounts for managers). |

- Search on username and display name (partial, case-insensitive, debounced).
- Filters: role (all / cashier / manager / admin), status (active / archived / all).
- Default view: active users, sorted by display name A–Z. Pagination 25 rows per page.
- Primary action: **New user** (disabled for a manager's admin option, which does not exist in their form).
- PIN, password and lockout state are never rendered in the list.
- Empty state: "No staff accounts yet — create the first one."; zero results: "No staff match your search."

#### 5.2 User detail

Cards, top to bottom:

1. **Identity** — display name, username (read-only), role badge, status, contact details, created/updated timestamps, last sign-in. Actions: Edit, Archive/Restore, Set role (within authority).
2. **Credentials** — password state ("set", with the last reset date and who performed it), PIN state ("set", same), `must_change_password` state, lockout state with time remaining. Actions: Reset password, Reset PIN. Values are never shown or retrieved.
3. **Audit trail** — per §7, permission-gated: admins see every account's trail; managers see cashier and manager accounts only.

#### 5.3 My account

- Available to every signed-in user, from the user menu in the top bar (`/account`).
- Shows display name, username, role (all read-only) and the credential actions of §3.7.
- Display name changes go through a manager/admin, so a cashier cannot alter the name printed on receipts.

#### 5.4 Audit trail view

- Filterable by date range and event category (master change / auth event).
- Newest first, paginated, read-only, never editable.
- Archived targets remain resolvable and render as "Display name (archived)".

### 6. Bootstrap and seeding

#### 6.1 Production bootstrap

- The first admin is created by a **one-time interactive management command**, `manage.py bootstrap-admin`, run once per deployment (e.g. `docker exec -it <container> python manage.py bootstrap-admin`).
- It prompts for username, display name and password (twice), validates them against §1.1 policy, and creates the account with `role = ADMIN` (`is_staff` and `is_superuser` follow), `must_change_password = false`, active.
- It **refuses to run if any active admin already exists**, and fails cleanly on a taken username.
- No admin credentials are ever read from environment variables, compose files or image layers.
- From that point, every other account is created through the staff screens.

#### 6.2 Development seed

- `manage.py seed_dev` creates three accounts so role gating can be exercised immediately:

| Username | Password | PIN | Role | Display name |
| --- | --- | --- | --- | --- |
| `admin` | `admin` | `0000` | `ADMIN` | Administrator |
| `manager` | `manager` | `1111` | `MANAGER` | Manager |
| `cashier` | `cashier` | `2222` | `CASHIER` | Cashier |

- All three are created with `must_change_password = false` so local work stays frictionless.
- The command is **idempotent** — existing accounts are left untouched unless `--reset-password` is passed.
- It **refuses to run when `DEBUG` is false** unless `--force` is passed, so it cannot create `admin/admin` on the shop's server by accident.
- It is invoked by the project's development setup script, never by a migration. Sample products, customers and sales are out of scope; each app seeds its own.

### 7. Audit trail

- Every account change and authentication event writes an immutable `UserAuditEntry`: target user, actor, timestamp, category, action, field, old value, new value, reason, and client IP for auth events.
- Categories and actions:
  - **Master change** — create, edit (one entry per changed field), role change, archive, restore, password reset, PIN reset, forced password change completed, self password change, self PIN change.
  - **Auth event** — sign-in success, sign-in failure, lockout started, lockout cleared automatically, approval granted, approval rejected.
- A **reason is required** for role changes, archive, restore, password reset and PIN reset; it is optional for display-name and contact edits and absent for auth events.
- Credential **values and hashes are never recorded** — a reset entry states who reset it and when, never what it was set to.
- The trail is append-only, never editable, and never deleted.
- Visibility: `ADMIN` for any account; `MANAGER` for cashier and manager accounts; `CASHIER` for none.

### 8. Validation and errors

- All rules are validated server-side; client-side validation is additive and identical in wording.
- Inline errors near the offending field; entered form state is preserved on failure.
- Representative validations:
  - username required, unique case-insensitively, no spaces, immutable;
  - display name required;
  - email format when provided;
  - role required and within the actor's authority;
  - PIN exactly 4–6 digits and unique among active accounts;
  - password minimum 8 characters, not the username, not the previous password;
  - cannot act on your own role or archive your own account;
  - cannot act on an `ADMIN` account without being an admin;
  - cannot remove or demote the last active admin;
  - cannot reset the PIN of an archived account;
  - approval requires an active manager/admin other than the actor.
- Dangerous actions (archive, restore, role change, password reset, PIN reset) require explicit confirmation.

### 9. Concurrency and idempotency

- Username uniqueness is enforced by a database unique index plus a case-insensitive service check; two simultaneous creations of the same username cannot both succeed.
- Create, password reset and PIN reset submissions use server-side idempotency keys to block duplicate submissions.
- Edits use **optimistic locking** via a version token: if the account changed after the form loaded, the save is rejected with "This account was updated by someone else — reload and retry."
- Role changes, archive/restore and credential resets run in a transaction that locks the account row; the last-active-admin check (§2.5) runs inside that transaction.
- Lockout counters are updated atomically so parallel failed attempts cannot exceed the threshold without locking.

## UI/UX requirements

- Desktop-first workstation layout (keyboard/mouse/monitor); responsive behaviour must not break at smaller widths.
- High-contrast light mode default with dark-mode toggle; same UI tokens as the rest of the app.
- Card-based layout consistent with the Inventory and Customers screens.
- The sign-in screen is a single centred card: shop name, username, secret, sign in. No account creation, no "forgot password" link.
- The approval modal is a small dialog that does not close the sale screen or disturb the cart; Esc dismisses it; the actor's cart is untouched by a failed approval.
- Visible focus indicator on all interactive elements; mouse fully sufficient for every action.
- Labels/ids on all form fields; dialog semantics and focus management for modals; keyboard-operable controls.
- The signed-in user's **display name** is always visible in the top bar; clicking it opens a menu holding their identity (display name, username, role), **My account**, **App Settings** for manager/admin only, and **Sign out**. Nothing else lives in that menu. It is keyboard-operable — opens with `Enter`, `Space` or `↓`, closes with `Esc`, returns focus to the trigger — and the role is never hidden in practice, because it is the identity block's own line.
- A persistent, non-dismissable banner appears on the change-password screen explaining why it is shown.
- Loading, empty and error states for the staff list, user detail and audit trail.
- Lockout state is shown clearly on the user detail screen, including time remaining.

## Data and audit requirements

- Users-owned models: `User` (§1.1), `UserAuditEntry` (§7). Both live in the `users` app.
- `is_staff` and `is_superuser` are derived from `role`; no other app sets them.
- Credentials are stored with Django's password hasher (a single hasher configuration for both password and PIN); no plaintext or reversible storage anywhere.
- Sessions are server-side records; the client holds only the session cookie.
- Audit entries, approvals and sign-in events are immutable in v1.
- Archived users remain resolvable by historical sales, tender lines, stock movements, payments and settlements.
- Cross-app access goes through public service layers: other apps ask the Users service for identity and role facts, and never import the User model to make authorisation decisions.

## Dependencies

| Dependency | Why |
| --- | --- |
| Sales | Operator attribution on sales, tender lines, voids and returns; the trading session's open/post authority; capability matrix for override/discount/credit/cheque; supervisor approval contract (§4) that Sales renders and calls. |
| Inventory | Operator attribution on receipts, movements, repacks, contributions and settlements; repack execution open to all logged-in users. |
| Customers | Operator attribution on payments and owner settlements; manager/admin-only settlement authority. |
| Dashboard | Cashier read-only view plus the Close and Backup actions; the shared landing page for every role. See [`dashboard.md`](dashboard.md). |
| Close | Posting a session — count, removal, reconcile, close — is open to every role and is the only path to `POSTED`. See [`close.md`](close.md). |
| App Settings | The sign-in idle timeout and its audit; ADR 0002 still forbids App Settings from editing role capabilities. See [`app-settings.md`](app-settings.md). |

## Reporting requirements (v1 minimum)

- **Staff list**: filterable by role and status, searchable by username and display name, with last sign-in.
- **User audit trail**: per account, filterable by date and category, readable by `ADMIN` and (for non-admin accounts) `MANAGER`.
- **Sign-in log**: successful and failed sign-ins by user, date range and result, for answering "who was on the till at 14:10".

## Deferred / Future

| Item | Why deferred | Follow-up |
| --- | --- | --- |
| Self-service password reset by email | Needs SMTP, verified addresses and reset tokens | Auth v2 |
| Configurable roles / permission editor | Fixed three-role model keeps v1 coherent | [ADR 0002](../adr/0002-fixed-role-capabilities.md) follow-up |
| PIN sign-in for `ADMIN` | Short secret must not reach the Django backend | [ADR 0003](../adr/0003-credentials-and-sessions.md) |
| Remote / queued supervisor approval | Needs a delivery channel the stack lacks | Approval v2 |
| Cashier self-approval caps | Converts a permission into an unmonitored limit | Sales/UX v2 |
| Manual early unlock | Would reintroduce social-engineering risk | Auth v2 |
| Session inspection / sign-out all sessions | Archive covers the operational need | Auth v2 |
| 2FA, SSO, LDAP | Not needed for a single-shop till | Auth v2 |
| HR fields, attendance, staff time clock | Separate concern | Workforce spec |
| Making the 12-hour absolute session limit configurable | A ceiling on the session, not a preference | Not planned |

## Cross-PRD notes

- Sales §8 note ¹ ("requires supervisor approval modal") is now backed by the eligibility and re-authentication rules in §4 of this PRD.
- `customers.md` lists "permission/role configuration" as an App Settings dependency. That is superseded: role capabilities are fixed in code for v1 ([ADR 0002](../adr/0002-fixed-role-capabilities.md)); the dependency line has been amended.
- The dashboard's cashier access is read-only apart from Close and Backup; see [`dashboard.md`](dashboard.md).

## Acceptance criteria

1. **Roles**: exactly three roles exist; `ADMIN` implies `is_staff` and `is_superuser`; no groups or per-permission checkboxes anywhere in the UI.
2. **Create**: a manager can create a cashier or manager account with display name, username, role, initial password and PIN; the account is flagged `must_change_password`; an admin-only option exists for admins alone.
3. **Escalation blocked**: a manager cannot create an `ADMIN`, cannot promote anyone to `ADMIN`, and cannot edit, archive or reset an admin account — server-side rejected, not just hidden.
4. **Guardrails**: nobody can change their own role, archive themselves, or reset their own credentials without the current password; the last active admin cannot be demoted or archived.
5. **Username**: immutable after creation, unique case-insensitively, never re-used after archiving; `Admin` and `admin` collide.
6. **Archive**: sets an inactive state, invalidates live sessions on the next request, blocks sign-in, preserves history, renders "Name (archived)", and is restorable by a permitted actor.
7. **Sign-in**: username + password works for all roles; username + PIN works for cashier and manager; an `ADMIN` PIN is rejected at sign-in; failures return one generic message.
8. **Lockout**: five consecutive credential failures lock the account for ten minutes; the lock clears automatically; both start and clear are audited; a successful sign-in resets the counter.
9. **Sessions**: 15 minutes idle and 12 hours absolute both end the session with a distinct message; no remember-me; concurrent sessions are allowed; a cart open at sign-out is lost, because carts are not persisted.
10. **Forced change**: an account whose password was set by someone else cannot do anything but change it — including at `/admin`; API calls receive a `403` with a distinct code; completing the change clears the flag and is audited.
11. **Self-service**: a user can change their own password and PIN by entering the current password; both are audited as self-changes; no self-service reset exists.
12. **Approval**: a cashier's price override, discount or credit override is authorised only by an active manager/admin using username + PIN, always a different account from the actor, with a required reason and an immutable record.
13. **Approval limits**: approval failures count toward the approver's lockout; a locked approver cannot approve; with no eligible approver the action is unavailable and the sale continues at catalogue price.
14. **Staff list**: searchable by username and display name, filterable by role and status, 25 rows per page, showing role, status, contact and last sign-in, with no credential material rendered.
15. **User detail**: identity, credentials state (never values), lockout state and a permission-gated audit trail are shown; archive/restore and resets are role-gated.
16. **My account**: shows display name, username and role read-only, with password and PIN change by current password; display name changes go through a manager.
17. **Audit**: one immutable entry per changed field, reason required for role/archive/restore/reset, credential values never recorded, sign-in events included; managers read cashier and manager trails only.
18. **Bootstrap**: `bootstrap-admin` creates the first admin interactively, sets `role=ADMIN`, forces no password change, and refuses when an active admin exists; no admin password comes from environment variables.
19. **Seed**: `seed_dev` creates `admin`/`manager`/`cashier` with the documented PINs, is idempotent, and refuses to run with `DEBUG` off unless forced; it is never invoked by a migration.
20. **Concurrency**: duplicate creates/resets are idempotent; concurrent edits are rejected rather than overwriting; role changes and archives lock the row and enforce the last-admin rule transactionally.
21. **Dependencies**: Sales consumes the approval contract and attributes every sale to the signed-in operator; Inventory attributes movements and allows repack for all logged-in users; Customers attributes payments and keeps settlements manager/admin-only; cashiers can view the dashboard read-only.

## Open questions

None. All previously identified questions are resolved. Any implementation-detail ambiguity should be captured in a follow-up implementation/spec document, not as a PRD open question.
