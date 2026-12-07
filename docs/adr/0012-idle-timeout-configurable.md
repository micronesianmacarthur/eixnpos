# ADR 0012 — The sign-in idle timeout is configurable; "never" and the absolute limit are not

- **Status:** Accepted
- **Date:** 2026-12-06
- **Deciders:** Product owner, Engineering
- **Related:** [`../prd/app-settings.md`](../prd/app-settings.md), [`../prd/users.md`](../prd/users.md), [`0003-credentials-and-sessions.md`](0003-credentials-and-sessions.md)

## Context

`users.md` §3.4 fixed the sign-in session at **15 minutes idle / 12 hours absolute** and left the
values in code, deferring any settings exposure. The owner wants the idle value editable by a
manager, and a way to switch it off while developing.

The control being loosened is the one that decides how long a till stays signed in after the
operator walks away, so every widening of it is a widening of the window in which a sale is
attributed to someone who is not there.

## Decision

1. **The idle timeout is editable by `MANAGER` and `ADMIN`** in App Settings, in whole minutes,
   range **1–120**, default 15.
2. **The absolute limit stays fixed at 12 hours** and is not exposed anywhere. No configuration can
   produce a session that outlives a trading day.
3. **There is no "never" option in the interface.** A zero or disabled value is rejected by the
   server, whatever the client sends.
4. **Development may disable the idle timeout by environment only**: `POS_DISABLE_IDLE_TIMEOUT=1`,
   honoured **only when `DEBUG` is on**. In any other configuration the variable is ignored and
   logged, so a production deployment cannot accidentally inherit it from a copied `.env`.
5. Every change is **audited** with old and new value, actor and timestamp, and requires a reason.
6. A new value applies to the current session on its next request (the idle window is evaluated
   per request, not baked in at sign-in).

## Consequences

- A manager can now set two hours and materially weaken attribution; the audit entry naming them is
  the compensating control, and it is the reason a reason is required.
- `users.md` §3.4 and its "fixed in v1" dependency row are amended to point here.
- The dev escape hatch is deliberately not a setting: anything in the settings table would be
  reachable in production, and "disable the idle timeout" is not a decision a shop should be able
  to make from a form at 5 pm.
- Because the absolute limit is untouched, the worst case remains a 12-hour session, not an
  unbounded one.
