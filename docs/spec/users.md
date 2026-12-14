# Users — Implementation Spec

- **Implements:** [`../prd/users.md`](../prd/users.md)
- **Conventions:** [`README.md`](README.md) (money, time, auth, errors, audit, testing)
- **Django app:** `users` · **Build order:** first (owns `AUTH_USER_MODEL`, ADR 0001)

## 1. Models

`User(AbstractUser)` — the project's `AUTH_USER_MODEL`, created in the first migration of the whole project.

| Column | Type | Notes |
| --- | --- | --- |
| `username` | varchar(150), unique | Stored as typed; uniqueness is case-insensitive via the table's `utf8mb4_0900_ai_ci` collation — asserted by a test, not assumed |
| `display_name` | varchar(150), not null | Uppercased on entry (base.md input convention) |
| `email` / `phone` | varchar | Optional; email validated, case preserved |
| `role` | enum(`CASHIER`,`MANAGER`,`ADMIN`) | The only editable identity field |
| `pin_hash` | varchar(128) | `make_password()` output |
| `pin_fingerprint` | char(64), nullable | `HMAC-SHA256(SECRET_KEY, pin)` — lets uniqueness be enforced without storing the PIN |
| `must_change_password` | bool | Set by create/reset, cleared by the owner's own change |
| `failed_attempts` | smallint | Consecutive credential failures |
| `locked_until` | datetime, nullable | UTC |
| `is_active` | bool | `False` = archived; username stays reserved |
| `version` | int | Optimistic locking token |
| `last_sign_in` | datetime | |

Derived, never written by the UI: `is_staff = is_superuser = (role == ADMIN)` — set in `services.set_role()` in the same transaction as the role change.

## 2. Services (`users/services.py`)

| Function | Invariants |
| --- | --- |
| `create_user(actor, …)` | actor may only create roles ≤ their own authority; sets `must_change_password=True`; writes audit; `Idempotency-Key` `users.create` |
| `set_role(actor, user, role)` | actor's authority ≥ target role and ≥ new role; refuses self-change; refuses demoting the last active admin (`select_for_update` on all admin rows); flips `is_staff`/`is_superuser` in the same transaction |
| `archive_user(actor, user, reason)` | refuses self, refuses admin unless actor is admin, refuses last active admin; deletes the user's session rows in the same transaction |
| `restore_user(actor, user, reason)` | role unchanged; audit |
| `reset_credentials(actor, user, kind)` | password or PIN; sets `must_change_password` for passwords; `Idempotency-Key` |
| `change_own_password(user, current, new)` | verifies `current`; policy: ≥ 8, ≠ username, ≠ previous |
| `change_own_pin(user, current_password, new_pin)` | current **password**, not PIN; 4–6 digits; unique among active |
| `authenticate(username, secret)` | case-insensitive lookup; password first, then PIN when `role != ADMIN`; one failure counter; returns `(user, reason)` |

Uniqueness of PIN among active accounts: a generated column `active_pin = IF(is_active = 1, pin_fingerprint, NULL)` carries a unique index, because MySQL has no partial index. A collision returns `409 pin_in_use` with the message the PRD specifies, and never reveals whose PIN it is.

## 3. Sessions and lockout

- Login sets `request.session['started_at']` (UTC) and calls `set_expiry(idle_minutes * 60)`.
- `SessionPolicyMiddleware` (after `AuthenticationMiddleware`):
  1. no user → API 401 / HTML redirect;
  2. `started_at` older than 12 h → `logout()`, then redirect with the absolute-expiry message;
  3. otherwise re-apply `set_expiry(idle_minutes * 60)` (sliding idle).
- The idle value is read once per request from `app_settings.services.get().idle_timeout_minutes`; `POS_DISABLE_IDLE_TIMEOUT=1` with `DEBUG=True` skips only step 3.
- Lockout: `failed_attempts` incremented with `F()`; at 5 set `locked_until = now + 10 min` and reset the counter; every attempt against a locked account returns `429 locked` without touching the counter. Success clears both fields.
- Archived users are rejected by `ModelBackend.user_can_authenticate` and their sessions die on the next request.
- The public API reads are /api/auth/login and /api/shop (ADR 0032); every other /api/ path requires a session.

## 4. API

| Method | Path | Notes |
| --- | --- | --- |
| `POST` | `/api/auth/login` | `{username, secret}`; sets session + CSRF; returns `{user, must_change_password, landing}` |
| `POST` | `/api/auth/logout` | ends the session server-side |
| `GET` | `/api/auth/me` | identity + role + must-change flag |
| `POST` | `/api/auth/password` | `{current, new}` — allowed while `must_change_password` is set |
| `POST` | `/api/auth/pin` | `{current_password, new_pin}` |
| `GET/POST` | `/api/users` | list (25/page, search on username/display name, role/status filters) and create |
| `GET/PATCH` | `/api/users/{id}` | detail; optimistic locking via `version` |
| `POST` | `/api/users/{id}/role` | `{role, reason}` |
| `POST` | `/api/users/{id}/archive` · `/restore` | `{reason}` |
| `POST` | `/api/users/{id}/reset-password` · `/reset-pin` | `{value}`; response never echoes it |
| `GET` | `/api/users/{id}/audit` | paginated, permission-gated by role |

## 5. Commands

- `manage.py bootstrap-admin` — interactive; refuses when an active admin exists; sets `role=ADMIN`, `must_change_password=False`.
- `manage.py seed_dev` — `admin/admin`, `manager/manager`, `cashier/cashier` with PINs 0000/1111/2222; idempotent; refuses unless `DEBUG` or `--force`.

## 6. Frontend

`/sign-in` (single card, username + secret, generic failure text), `/change-password` (blocking screen when the flag is set), `/users` list + `/users/:id` detail, `/account` (password + PIN). The sign-in screen shows the business name and logo from settings and nothing else.

The top bar's user menu is the only door to `/account` and to sign-out: the display name is the trigger, and the menu holds the identity block (display name, username, role), **My account**, **App Settings** for manager/admin only, and **Sign out** — nothing else. It is an MUI `Menu` on a `Button` with `aria-haspopup="menu"` and `aria-expanded`; `Enter`/`Space`/`↓` open it, `Esc` closes it and returns focus to the trigger, and the sign-out error stays in the existing snackbar. The theme toggle stays outside the menu.

## 7. Tests

| Invariant | Test |
| --- | --- |
| First migration | app starts on an empty DB with `AUTH_USER_MODEL=users.User` |
| Username case | `Admin` cannot be created beside `admin` |
| PIN uniqueness | second user with the same PIN is rejected; changing to a taken PIN is rejected |
| Admin PIN login | rejected at `/api/auth/login`, accepted in the approval modal |
| Lockout | 5 failures → 429 for 10 minutes; success resets; both audited |
| Absolute session | 12 h after sign-in the session dies even with activity |
| Idle | 15 min default; 1 and 120 boundaries; 0 and 121 rejected |
| Forced change | API 403 `must_change_password` on every endpoint except password + logout |
| Self-service | self role change and self archive are 403 |
| Last admin | demoting/archiving the only admin is 409 |
| Archive | archived user's live session is dead on the next request; username still reserved |
| Authority | manager cannot create/promote to admin; admin untouchable by manager |
| Coupling | `import users.services` imports no other app's models; cross-app reads go through the caller's named service functions only |
| User menu | the display name opens the menu with the identity block, My account, App Settings only for manager/admin and Sign out; `Esc` closes and focus returns to the trigger; a cashier has no App Settings item |

## 8. Decisions where the PRD is silent

| # | Decision | Why |
| --- | --- | --- |
| U1 | `pin_fingerprint` (HMAC) for uniqueness, `pin_hash` for verification | the PRD requires unique PINs; hashes cannot be compared |
| U2 | Case-insensitive uniqueness relies on the `utf8mb4_0900_ai_ci` collation, asserted in a test | avoids a redundant normalised column; catches a collation change |
| U3 | Lockout returns `429`, not `403` | distinguishable from a permission failure in logs and in the UI |
| U4 | `must_change_password` blocks every API route but password-change and logout | the PRD says "anything but change it"; this is that sentence as middleware |
