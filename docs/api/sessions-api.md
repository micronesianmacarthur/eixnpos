# API Reference — Session Scoping

## Manual close only — no automatic closing

Sessions are never closed on a schedule. No cron job, scheduled task, or
day-end/midnight rollover changes a session to `closed`; the only status change
is an explicit `POST /api/sessions/{id}/close/` (the **Close Session & Print
Z-Report** button). An open session therefore stays open across days until a
cashier, manager, or admin with access to the register closes it. There is no
feature flag or configuration setting for auto-close. While it stays open, the
shift carries over: it remains the register's active session on later business
days, later sales link to it, and `current/` reports it with `carriedOver: true`.
See [Register session lifecycle: manual close only](../register-session-lifecycle.md)
and the [runbook](../runbooks/session-lifecycle-runbook.md).

## `GET /api/sessions/current/`

**Returns the open session for the caller's current register, falling back to an
earlier-day shift that is still open (multi-day carryover).**

### Purpose

Determine whether a cashier has an open shift session and, if so, which one. The session is **scoped to a register and a business day**, not to a single cashier. Any cashier assigned to that register may view and continue the session. With no `day` parameter, if the register has no open shift for today but has an open shift from an earlier business day, that earlier shift is returned as current with `carriedOver: true`, so the UI resumes it instead of showing the "start your shift" modal. An explicit `day` disables that fallback and inspects only that day.

### Query Parameters

| Parameter | Type | Description |
|---|---|---|
| `register` | integer | **Optional.** The ID of the register to query. Defaults to the caller's lowest-pk accessible register when omitted. |
| `day` | string (YYYY-MM-DD) | **Optional.** The business day to query. Defaults to the business-local date of the request instant. When omitted, an unclosed earlier-day shift is returned if today has none; when supplied, the lookup is strict to that day and does not carry over. |

### Response (when an open session exists)

```json
{
  "open": true,
  "sessionId": "sess_abc123",
  "startedAt": "2026-11-16T09:15:30Z",
  "startingCash": "150.00",
  "register": 1,
  "day": "2026-11-16",
  "carriedOver": false
}
```

### Response (when no open session exists)

```json
{
  "open": false
}
```

### Response (carried-over shift)

When no `day` is supplied and today has no open session, but a shift from an
earlier business day is still open, that shift is returned as current.
`day` is the day it originally started and `carriedOver` is `true`:

```json
{
  "open": true,
  "sessionId": "sess_abc123",
  "startedAt": "2026-11-15T23:50:00Z",
  "startingCash": "150.00",
  "register": 1,
  "day": "2026-11-15",
  "carriedOver": true
}
```

### Error semantics

- **403 Forbidden** — the caller lacks access to the specified `register`. The response **does not reveal** whether a session exists on that register. This prevents information leakage.
- **404 Not Found** — the `register` ID does not exist.
- **400 Bad Request** — the `day` parameter is not a valid `YYYY-MM-DD` date.

### Auth

`IsAuthenticated` (401 unauthenticated otherwise). unchanged from the previous behavior.

### Notes

- The business day is the store's local wall-clock calendar date in the business's configured IANA timezone (defaulting to UTC). It is **captured once at session creation** and never rewritten — a carried shift keeps its original day.
- Exactly **one** open session may exist per `(register, business_day)`. While a shift is open it carries over across days and keeps owning the register, so starting a second shift on that register returns `409 Conflict` until the carried shift is closed (see `POST /api/sessions/` below).
- `carriedOver` is `true` only when the returned shift started on an earlier business day than the request instant. It is `false` for a same-day shift and is absent when `open` is `false`.
- The `cashier` field on the session is **audit-only**: it records who opened the shift but does **not** gate access. Any cashier with access to the register may view and continue the session.
- The `day` parameter, when omitted, defaults to the business-local date of the request instant and permits carryover. When provided, the lookup is strict to that day (no carryover) and the value must be a valid `YYYY-MM-DD` date string; an invalid value returns `400 Bad Request`.

## `POST /api/sessions/`

**Start a new shift on a register.**

- **Body requires:** `register` (the register ID) and `starting_cash`.
- **Server validates:**
  1. The caller has access to the specified register (403 if not).
  2. No open session exists for `(register, business_day)` → `409` otherwise.
  3. No open shift from an earlier business day exists on that register → `409` otherwise (multi-day carryover). The detail names the earlier business day and tells the caller to close and reconcile it before starting a new session. This cross-day check is a view pre-check, not a database constraint.
- **Returns:** the created (open) session.
- **Atomic guarantee:** a database-level unique constraint on `(register, business_day)` where `status='open'` prevents concurrent opens on the same day; a `409` is returned if two requests race. The cross-day carryover check is not database-enforced.

## `POST /api/sessions/{id}/close/`

**Close the specified session.**

- Any cashier with access to the session's register may close it — not just the opener.
- The session's register is already stored on the session; the endpoint re-checks the caller's register access.
- Closing frees the `(register, day)` slot, allowing a new session to be opened.

## `GET /api/sessions/{id}/` (and list)

- Added register-access gate so a cashier cannot enumerate another register's sessions.
- Sessions are only visible on registers the caller has access to.

---

## RequireOpenSession Guard Behavior

The `RequireOpenSession` frontend guard (used on `/sales`, `/sales-manager`, and `/close` pages) operates as follows:

1. On mount (and on tab-focus/visibility revalidation), it calls `GET /api/sessions/current/` with **no** query parameters. The backend therefore resolves the caller's lowest-pk accessible register and the business-local date of the request instant.
2. `{open: false}` on first arrival shows a "start your shift" modal that collects starting cash and POSTs to `/api/sessions/`; dismissing it redirects to `/`. A revalidation that finds a previously open session now closed evicts the user to `/` (for example, the shift was closed in another tab).
3. `{open: true}` renders the guarded screen normally. A request failure fails open with a warning banner, so the screen stays reachable.
4. A shift left open on an earlier business day **is** current by default (no `day` parameter) and is returned with `carriedOver: true`, so the guarded screen opens directly in that shift and no "start your shift" modal appears. Passing `?day=YYYY-MM-DD` keeps the strict per-day lookup and does not fall back to a carried shift. The carried shift is never closed by the day change. See [the lifecycle guide](../register-session-lifecycle.md).
5. The guard **does not require the session to have been opened by the current cashier** — only that an open session exists for the resolved register (today's or a carried-over earlier day).

---

## Exactly One Open Session Per Register/Day

- A new database constraint (`UniqueConstraint` on `(register, business_day)` where `status='open'`) enforces that **only one** open session may exist for any given register/day combination.
- When a session is closed, the slot is freed and a new session may be opened.
- If two concurrent requests attempt to open a session on the same register/day, the database constraint guarantees only one succeeds; the other receives `409 Conflict`.
- This replaces the previous **global** single-open-session rule, which locked out all other cashiers regardless of register. The new rule is **register-scoped**: cashiers on different registers can each hold an open session simultaneously.
- **Multi-day carryover extends this in the API layer.** An open shift stays active across business days and keeps owning the register, so `POST /api/sessions/` also returns `409` while an earlier-day shift is still open on that register, even though the `(register, today)` day slot is empty. Close and reconcile the carried shift before starting a new one. This cross-day check is a view pre-check, not a database constraint, so a narrow concurrent-create window exists; the frontend guard resumes the carried shift instead of prompting for a new one.

---

## Example: User A Opens, User B Continues

1. **User A** is a cashier at the "Front End" register. User A calls `POST /api/sessions/` with `{ "register": 1, "starting_cash": 150.00 }`. Since no open session exists for Register 1 on today's business day, the request succeeds and User A now has an open session.
2. **User B** is another cashier who also has access to the "Front End" register (the register's `cashiers` M2M is empty in v1, meaning all authenticated cashiers have access). User B calls `GET /api/sessions/current/?register=1`. The response is `{open: true, sessionId: "sess_abc123, ...}` — even though User B did **not** open the session. User B can now view and continue the same shift.
3. When User A closes the session (or when the shift ends), the `(register=1, business_day=<today>)` slot is freed.
4. Later, User B (or any other cashier with access to Register 1) can call `POST /api/sessions/` with `{ "register": 1, "starting_cash": 0 }` to start a new session on the same register/day.