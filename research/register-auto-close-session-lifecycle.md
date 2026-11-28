# Register auto-close logic and session lifecycle — findings

**Status:** `[sourced]` — every claim below is backed by the repo at commit `e123047`.
**Scope addressed:** task `t_be9660b2`.
**Bottom line:** There is **no automatic or scheduled close** of open register sessions anywhere in the codebase. Closes are **exclusively user-triggered** via one API endpoint. The requirement "session remains open across day end/midnight until a user explicitly closes it" is **already satisfied by current behaviour** — no code currently violates it.

---

## The decision this report serves

> Should a change be made so an open register session is *not* auto-closed at day-end/midnight?

**Recommended answer: no change is required on this axis.** There is nothing to disable. The only work downstream (`t_668050fc`) would legitimately do is *defensive* — add a test proving no auto-close path exists, or a config flag if the team wants an explicit, searchable guarantee — not a behavioural fix.

---

## Auto-close triggers: complete list

**None exist.** Enumerated search coverage:

| Category | Search evidence | Result |
|---|---|---|
| Task scheduler framework | `pyproject.toml`, `uv.lock`, `INSTALLED_APPS` — no celery, celery-beat, apscheduler, django-q, huey, or any background-task framework. | `[sourced]` absent |
| Management commands | Only `accounts/management/commands/seed_admin.py`, `seed_business_admin.py`. No `close_sessions` / `end_of_day` / rollover command. | `[sourced]` absent |
| OS-level / infra scheduling | `scripts/dev.sh`, `scripts/setup-db.sh`, `README.md`, `docs/research/pos-docker-hardware.md` — no cron, systemd timer, supervisor, or nightly job. | `[sourced]` absent |
| Signal receivers | `grep signals|post_save|pre_save|@receiver|.connect(` across `backend/`. Only `accounts/apps.py:44-45` (post_migrate → seed default admin) and `config/settings.py:112` (connection_created → sqlite concurrency). Neither touches `Session`. | `[sourced]` |
| DB auto-mutation | `Session` has **no** expiry field, no trigger, no scheduled/DB-side status flip. `closed_at` is only ever written by the close view. | `[sourced]` |
| Date-rollover logic | `business_day` is set **once** at creation and never rewritten (below). Dashboard `_local_midnight_utc` (`dashboard/services.py:74`) is read-only reporting-window math — it never mutates session state. | `[sourced]` |
| Frontend timed close | `RequireOpenSession.tsx`, `session.ts`, `ClosePage.tsx`, `StartSessionModal.tsx` — no timer closes a session. The `setInterval` in `DashboardPage.tsx:78` and `setTimeout` in `SalesManagerPage.tsx:1167` are display-refresh / stale-banner only. | `[sourced]` |

**Explicit counter-test proving the intended behaviour:** `backend/tests/test_sessions.py:444` — `test_close_of_yesterday_open_session_does_not_absorb_todays_sale`, named "Midnight handoff on one register: yesterday's session is still open and today's session is open on the same register." It opens a session for `yesterday` and one for `today` on the same register, closes yesterday's manually, and asserts yesterday's reports zero revenue (today's sale stays on today's session). i.e. a shift **does** carry uncanceled across midnight; two open sessions coexist on one register across day boundaries.

---

## Session schema (`backend/sessions/models.py`)

`Session` (`sessions/models.py:104-146`):

- `cashier` FK → audit-only (who opened), **not** scope, never gates close/view (`:108`).
- `starting_cash`, `cash_counts`, `cash_removed`, `expected_cash`, `counted_cash`, `variance`, `sales_total`, `notes` — reconciliation figures.
- `status` CharField, choices `open`/`closed`, default `open` (`:105-110`).
- `opened_at` `auto_now_add=True` (`:111`); `closed_at` nullable, written only at close (`:112`).
- `register` FK (PROTECT), non-null (`:126-128`); `business_day` DateField, non-null (`:129`).
- DB constraint `only_one_open_session_per_register_per_day` (`:137-141`): `UniqueConstraint(fields=['register','business_day'], condition=Q(status='open'))`. This prevents a **second open** for the same register+day, but does **nothing** to close or roll over a prior day's open session. Yesterday's open + today's open on the same register are allowed (different `business_day`).

`Register` (`:78-102`): `name`, `identifier` (unique, nullable), `business` FK, `cashiers` M2M (empty = all authenticated cashiers).

`ZReportSnapshot` (`:148-176`): OneToOne to Session; immutable `summary_data` JSON captured atomically at close.

**Business-day helpers (`sessions/models.py:18-75`):**
- `business_tzinfo()` (`:18`) — IANA tz from `BusinessInfo.timezone`, default `UTC`.
- `local_date_of(dt)` (`:31`) — maps a datetime to the business-local calendar date.
- `resolve_open_session(cashier, at=None)` (`:44`) — the open session a sale should attach to, by default register + `local_date_of(at)`. Returns the open session for that `(register, day)`; returns `None` (not another register's, not a roll-forward) when absent.

---

## Status transitions

```
            POST /api/sessions/                          POST /api/sessions/{id}/close/
   (start)  [create]  ──────────────►  open  ──────────────────────────────►  closed
             cashier, server-set          │  (closes: sets status, closed_at,
             register+business_day        │   computes expected/variance,
                                          │   writes cash_counts/counted_cash,
                                          │   files ZReportSnapshot + PDF, backup)
                                          │
                                          └── nothing else ever flips open→closed
```

- **Open → closed:** ONLY `SessionViewSet.close` — `backend/sessions/views.py:178-277`. Manual, called by any authenticated user with access to the session's register. On close: row locked via `select_for_update` (`:202`), idempotent guard (`:203`), computes cash figures, sets `status=closed`, `closed_at=now()` (`:222-223`), writes the Z-report snapshot in the same transaction (`:230`), then best-effort PDF persistence + `run_backup(bp)` (`:237-268`, failures logged, non-blocking).
- **Never auto-triggered:** no scheduled job, signal, or read-side lazy-close flips `open`.

---

## Assumptions about daily reset — current behaviour

1. **The business day is captured once, at open**, from the store's local IANA wall-clock date (`local_date_of`, `sessions/models.py:31`). It is **never rewritten on close** (`ADR-001`, `docs/designs/adr-001-register-day-open-sessions.md:60-61`).
2. **A shift that crosses midnight stays on the day it started.** Documented as intended in `ADR-001:122` ("Shift handoff across midnight") and verified by `test_sessions.py:444`.
3. **There is no daily reset / roll-over job.** At midnight the app does nothing to open sessions. An open session from the previous day simply keeps showing as "open" for yesterday's `business_day`. The operator opens a *new* session for today on the same register (enforced by the per-day unique constraint).
4. **Reporting windows are separate from session lifecycle.** `dashboard/services.py` `_local_midnight_utc` (`:74`) and downstream `start_utc`/`end_utc` boundaries (`:168,192-193,258-269,299,315-316`) partition *revenue metrics* by local-midnight, but these are pure reads and never touch `Session.status` or `closed_at`.

---

## Recommended change points (if the team wants explicit guarantees, *not* required behaviourally)

1. **Defensive test (cheap, no prod change):** extend `backend/tests/test_sessions.py` to assert that `advance(now)` past local midnight (simulate a much later `timezone.now()`) leaves the old `open` session `status='open'` and `closed_at IS NULL`. Locks the "no auto-close" invariant so a future scheduler can't silently violate it.
2. **Explicit config flag (optional):** add an `AppSetting`/env flag such as `AUTO_CLOSE_SESSIONS_AT_MIDNIGHT` defaulting to `False`, consulted if a close-command is ever introduced. The requirement body says "if needed"; current code needs no gate because no auto-close exists.
3. **If auto-close is *ever* wanted later**, the insertion point is a new management command (e.g. `sessions/management/commands/close_stale_sessions.py`) that closes `status='open', business_day < local_date_of(now())`, run by an external cron/systemd timer. Do **not** implement it within these tasks — it contradicts the T9 requirement.
4. **Nowhere to change for T9 compliance:** there is no date-rollover flag, no scheduled job, and no permission/audit issue to untangle — explicit close already records `status`, `closed_at` and the Z-report snapshot atomically.

---

## References

- Session model/constraints/business-day helpers — `backend/sessions/models.py:18-176`
- Close endpoint (the sole flip) — `backend/sessions/views.py:178-277`
- Create / current (open resolution) — `backend/sessions/views.py:83-168`
- Midnight-handoff counter-test — `backend/tests/test_sessions.py:444-472`
- Design intent (no auto-close, midnight handoff human-orchestrated) — `docs/designs/adr-001-register-day-open-sessions.md:57-61, 122-126`
- Dashboard window math (read-only midnights) — `backend/dashboard/services.py:74,168-316`
- Sole DB constraint (second-open block, not close) — `backend/sessions/models.py:137-141`
