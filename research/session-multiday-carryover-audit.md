# Session auto-close and multi-day carryover — inventory & gap audit

**Status/certainty:** `[sourced]` unless marked `[inferred]`. Everything below is
read off the repo at commit `ac2508f`. `[inferred]` marks a judgment call about
intended behaviour, not a guess about code existence.
**Scope addressed:** task `t_04fb3ebd` (audit only — **no code changed**).
**Companion research:** `research/register-auto-close-session-lifecycle.md`
(t_be9660b2) covers the *auto-close-is-absent* side in depth; this doc re-runs
that sweep against current HEAD and adds the multi-day carryover analysis that
the prior task only touched on.

---

## The decision these findings serve

> Is there any automatic/atomic path that closes an open register session, and
> what must change before a session/drawer may legitimately live across multiple
> business days without being closed each day?

**Bottom line (lead conclusion):**

1. **There is STILL no auto-close path anywhere.** No scheduler, no midnight
   rollover handler, no session signal receiver, no `AUTO_CLOSE_*` setting, no
   dashboard prompt that closes a shift. The T9 requirement ("session stays open
   until a user explicitly closes it") is satisfied by construction. This byte-for-byte
   agrees with t_be9660b2, now *locked by tests* (`test_session_lifecycle.py`).
2. **The model is strictly per-business-day, and carryover of a single drawer
   across days is NOT supported by the data model.** Each business day needs its
   own `Session` (unique `(register, business_day)` constrains the *open* set).
   The new "previous-day open sessions" surface (b5e5a22/a12d912) is a **hands-off
   reminder + manual-close link**, not a carry-over mechanism: the previous shift
   still holds yesterday's `business_day`, its sales, and its cash, and must be
   closed separately before today's trade is cleanly attributable.
3. **One concrete attribution hazard(`[sourced]`)**: a sale made on a day where
   only the *previous* day's session is still open gets `session=NULL` and is then
   swept into the previous session's reconciliation via the legacy time-window
   fallback — so its revenue lands under yesterday's `business_day` even though
   it was made today. Change point #A.

---

## PART 1 — Auto-close / atomic-close paths: complete inventory

Result: **none exist.** Enumerated sweep, current HEAD:

| # | Category | Where scanned | Finding |
|---|----------|---------------|---------|
| 1 | Scheduler framework | `pyproject.toml`, `uv.lock`, `INSTALLED_APPS` (`config/settings.py:14-35`) | No Celery / celery-beat / apscheduler / django-q / huey / arq. `django.contrib.sessions` is the *auth session* table, unrelated to register shifts. `[sourced]` |
| 2 | Management commands | `get_commands()`; only `accounts/management/commands/seed_{admin,business_admin}.py` | No `close_sessions` / `end_of_day` / `rollover` / `close_stale` command. `[sourced]` |
| 3 | OS/infra scheduling | `scripts/`, `README.md`, `prototype/`, `report/` | No cron, systemd timer, supervisor, or nightly job. `[sourced]` |
| 4 | Signal receivers on `Session` | `@receiver` / `.connect(` across `backend/` | Only `accounts/apps.py:44-45` (`post_migrate`→seed) and `config/settings.py:112` (`connection_created`→sqlite concurrency). Neither touches `Session`. Locked by `test_session_lifecycle.py:83-89`. `[sourced]` |
| 5 | DB auto-mutation | `sessions/models.py` | `Session` has no expiry/auto-close field, no trigger; `closed_at` written only by the close view. `[sourced]` |
| 6 | Day-end / midnight rollover handler | `dashboard/services.py`, `sessions/models.py` | `_local_midnight_utc` (`:74`) + all window math are **pure reads** that bucket *metrics* by business-local midnight; they never touch `Session.status`/`closed_at`. `[sourced]` |
| 7 | `AUTO_CLOSE_*` config | `dir(settings)` sweep; `config/settings.py` | No such setting. Locked by `test_session_lifecycle.py:72-81`. `[sourced]` |
| 8 | Frontend timed close / countdown | `RequireOpenSession.tsx`, `session.ts`, `ClosePage.tsx`, `StartSessionModal.tsx`, `DashboardPage.tsx`, `SalesManagerPage.tsx` | Timers found are read-only: `DashboardPage.tsx:78` `setInterval` = 30s composite refresh; `SalesManagerPage.tsx:1167,1173` `setTimeout` = stale-data pill (30s `setStale`). No timer closes a shift. `ClosePage.tsx` copy explicitly states "Closing is always manual". `[sourced]` |
| 9 | API endpoints / model callbacks | `sessions/views.py`, `sales/views.py`, `sales/services.py` | Only `open→closed` writer in the codebase is `SessionViewSet.close` (`sessions/views.py:178-278`), a user-POSTed endpoint. Sale completion, refund, void never touch `Session.status`. `[sourced]` |
| 10 | Tests asserting no auto-close | `backend/tests/test_session_lifecycle.py` (whole file) | Three architecture tripwires + cross-day behavior + role tests. `[sourced]` |

**The only "close-adjacent" atomic writes and why they're not auto-close:**
- `SessionViewSet.close` rotates the row with `select_for_update` inside one
  transaction (`sessions/views.py:199-231`): recomputes totals, sets
  `status=closed`, `closed_at`, writes the immutable `ZReportSnapshot` — all
  atomically, but **only ever reached by an authenticated user POST**.
- `run_backup` is invoked *after* a manual close (`sessions/views.py:261-269`)
  — backup, not close.
- Dashboard "Close & reconcile" links (`SessionSummaryCard.tsx`) open
  `/close?session=<id>` — a user action, not an auto-close.

### Recommended action for Part 1
**Nothing to change.** The requirement is met. If the team wants a *searchable
guarantee* rather than relying on tests alone, the cheapest durable option is an
ADR/harness note pointing at `test_session_lifecycle.py` (already exists) — no
production change warranted. Do **not** add an `AUTO_CLOSE_*` flag that nothing
reads.

---

## PART 2 — Multi-day carryover: where "same-day" is assumed and what must change

Definitions used here:
- a **session** = one `Session` row, scoped to a *single* `business_day`.
- **multiday carryover** = either (A) one drawer/session legitimately accumulating
  sales across >1 business day without closing, or (B) cleanly reconciling a shift
  left open overnight then closed the next morning.

### 2.0 Why the model is per-day by design `[sourced]`
- `Session.business_day` is captured once at open (`sessions/models.py:139`,
  `local_date_of`, set in `SessionViewSet.create` `:97,:112`) and **never
  rewritten at close** (ADR-001:60-61).
- `UniqueConstraint('register','business_day', condition Q(status='open'))`
  (`sessions/models.py:147-151`) allows **at most one open** session per
  register/day — so two *clean* business days = two open sessions on one register
  (verified: `SessionSaleAttributionTests.test_close_of_yesterday_open_session_does_not_absorb_todays_sale`,
  `test_session_lifecycle.py`). This is intentional (midnight handoff, ADR-001:122).

### 2.1 GAP-A — next-day sale absorbed into the previous open session (the main hazard) `[sourced]`
**Path:** `sales/views.py:59-60` `perform_create` → `sessions/models.py:44-75`
`resolve_open_session(cashier, now)`. It resolves the cashier's default register +
`local_date_of(now)` (TODAY), and returns the open session for `(register, TODAY)`.
- If today's session is open → sale attaches to it. ✅
- If only **yesterday's** session is open (store opened no fresh session today)
  → `resolve_open_session` returns `None` → **`sale.session = NULL`**
  (locked by `test_sale_creation_leaves_session_null_when_no_session_open`,
  `test_sessions.py:491-498`).

**Then the legacy window fallback kicks in.** `sales/cash.py:131-135`
(`compute_cash_sales` scope) and `sales/summary.py:105-111`
(`_session_sales_filter`) both include sales where
`session IS NULL AND created_at GTE session.opened_at AND created_at LTE (closed_at or now)`.
So when the operator later closes yesterday's session, **today's NULL-session sale
falls inside yesterday's `[opened_at, now]` window and is counted in yesterday's
`cash_sales` → `expected_cash` → `sales_total` (views.py:212-221) → Z-report and
summary.** Its `business_day` (derived from its own `created_at`) is today, but it
reports under yesterday. *`[sourced]` — mechanism traced; see "cheapest test" in 2.1a.*

**Why the existing handoff test doesn't catch it:** `test_close_of_yesterday_open_session_does_not_absorb_todays_sale`
(`test_sessions.py:536-564`) passes because it also opens a *today* session, so the
today sale is `session=today` (non-NULL) and the NULL fallback never reaches it.
The hazardous case (today's session NOT opened) is untested.

**2.1a Cheapest test that would expose it (rec, no prod change):** in a new test,
open a session for the cashier's register with `business_day = yesterday`, do NOT
open today's session, POST a today sale (pinning `created_at` today), close the
yesterday session, assert `sales_total`/`expected_cash`. Today it would absorb the
sale → demonstrates the gap.

**2.1b Recommended change (decision for planner/coder):** make the NULL fallback
honour the sale's *own* business day, i.e. only sweep `session IS NULL` sales that
map (`local_date_of(sale.created_at)`) to the session's `business_day`, OR force
creation to attach to the most-recent open accessible session even if that day has
passed. Prefer the **business-day-guard on the legacy window** as the minimally
invasive fix; it preserves legacy backfill behaviour for genuinely same-day NULL
sales while stopping cross-day absorption.

### 2.2 GAP-B — no balance/cash carry-forward between consecutive sessions `[sourced]`
- Close seeds nothing forward: `expected_cash = starting_cash + cash_sales`
  (`sessions/views.py:214`); the next day's `starting_cash` is **re-entered by hand**
  (`ClosePage.tsx:610-645` "Start the next session"; `RequireOpenSession.tsx` modal).
- There is no field on `Session` (or StartSession flow) for "opening float carried
  from previous day". If the store closes yesterday with `counted_cash=X` and opens
  today with the same drawer, `starting_cash` must be a manual `X` re-key.
- `[inferred]` requirement signal: if multi-day carryover means a drawer *continues*
  into the next day with the same float, `starting_cash`/reconciled float linkage
  is the missing piece. For the *current* per-day model this is a UX/reconciliation
  nicety; for scenario (A) it's a requirement.

### 2.3 GAP-C — reporting surfaces attribute cross-midnight sales differently `[sourced]`
- **Dashboard** buckets by *wall-clock business-local day* of `created_at`:
  `_range_aggregates` filters `Sale.created_at` (`dashboard/services.py:104-161`),
  windows by `_local_midnight_utc` (`:74`).
- **Sessions** bucket by `Sale.session` (or the NULL window fallback above).
- Consequence: a sale made after midnight but attached to / swept into yesterday's
  session will appear under **today** on the dashboard KPI and under **yesterday**
  on the session Z-report/summary. Same money, two day-buckets, two owning
  surfaces. The `test_qe_regression.py:45-78` tests pin the *dashboard* side
  (local-midnight windowing) but there is no cross-surface consistency test.

### 2.4 GAP-D — frontend gate is today-only; a previous-day shift looks like "no shift" `[sourced]`
- `RequireOpenSession.tsx` + `session.ts:currentSession()` resolve today's register/day
  only. With only yesterday's shift open, the gate shows the **"Start your shift" modal**
  (`RequireOpenSession.tsx:161-166,288-293`) and the copy tells the cashier to "close
  and reconcile… from the dashboard first" — it does **not** auto-route to closing the
  prior shift, and it does not block opening today's session while yesterday's is open
  (the per-day constraint permits both). `[sourced]`
- The dashboard *does* surface prior-day shifts separately and states shifts
  "never close automatically at midnight" (`SessionSummaryCard.tsx:191-208`;
  `dashboard/services.py:505-510,463-520`). Handled at the **display** layer; the
  transactional gate above remains today-only.

### 2.5 GAP-E — timezone default is UTC and rolls every *sales* window by UTC unless configured `[sourced]`
- `BusinessInfo.timezone` exists (`business/models.py:36-40`, migration
  `0003_businessinfo_timezone`) and `business_tzinfo()` (`sessions/models.py:18-28`)
  reads it, defaulting to `'UTC'`.
- So with an unconfigured store, **"business day" and every `_local_midnight_utc`
  boundary == UTC midnight**, not the store's local wall-clock. For carryover
  correctness the operator must set the IANA timezone. Delivered contract:
  `research/timezone-data-model-api-ux-contract.md` (t_33d8d958). No auto-close
  interaction, but the *day boundary* (and thus which session tomorrow's sale
  should target) shifts with this value. `[sourced]`

### Same-day assumptions NOT present (checked, low risk)
- No code closes a session when `business_day < local_date_of(now())` (no stale
  sweep). ✅
- `Session.closed_at`/`business_day` never drift from the day captured at open. ✅
- The DB uniqueness is scoped per `(register, business_day)` so cross-day coexistence
  is legal and deliberate. ✅

---

## PART 3 — Consolidated change/decision points (actionable; ordered)

| # | Change point | File(s) | Trigger / condition | Current tests | Recommendation |
|---|--------------|---------|---------------------|---------------|----------------|
| A | Guard the legacy NULL-session window so it can't absorb a sale from a *different* business day | `sales/cash.py:131-135`; `sales/summary.py:105-111` | A sale with `session=NULL` created on a day where only a prior day's session is open, then that prior session is closed | Gap untested (add test per 2.1a); `test_sessions.py:491-498` and `:536-564` pass today | Require: NULL swept sales' `local_date_of(created_at)` == session's `business_day`. Highest confidence / most important. |
| B | Decide (and document) the carryover data model | `sessions/models.py` (business_day/unique-constraint); close/start views | Cross-day drawer carry vs. per-day sessions | ADR-001:122 midnight handoff; lifecycle tests | If scenario (A) wanted: introduce explicit carry-forward field (e.g. `opening_float_carried_from`/`carried_cash`) + rule on `starting_cash`. If per-day only: no code needed, add a doc note. **Decision required by planner.**
| C | Cross-surface consistency test (dashboard vs session Z-report for a cross-midnight sale) | `dashboard/services.py:104-161` vs `sessions/views.py:212-221`/`summary.py` | Same sale bucketed to two different days across surfaces | `test_qe_regression.py:45-78` (dashboard only); no consistency test | Add test asserting the sale's dashboard day == its session day before shipping any carryover change. |
| D | (Optional UX) prior-day shift handling at the transaction gate | `RequireOpenSession.tsx`, `SessionSummaryCard.tsx` | Only prior-day shift open → gate offers "start today's" modal | `session-manual-close.spec.ts`, `session-guard.spec.ts`, `require-open-session.spec.ts` | Keep as-is if per-day model stands; revisit only if scenario (A) is adopted. |
| E | Timezone default | `sessions/models.py:18-28`; `business/models.py:36-40` | Unconfigured `BusinessInfo.timezone` | `dashboard/test_qe_regression.py:352-395` wraps tz | Ensure operator onboarding sets the IANA tz before multi-day reliance; already covered by t_33d8d958 contract. |

---

## PART 4 — Files & functions that would touch/serve carryover (map)

- **Session data model & business-day** — `backend/sessions/models.py`:
  `business_tzinfo:18`, `local_date_of:31`, `resolve_open_session:44`,
  `Session` unique-constraint `:147-151`, `business_day:139`.
- **The single close writer** — `backend/sessions/views.py`:
  `SessionViewSet.create:83`, `close:178`, `current:124`, `registers:170`,
  `summary:323`, `zreport:280`; shared cash math `:212-221`.
- **Sale→session attribution** — `backend/sales/views.py:50-60` (`perform_create`);
  `backend/sales/services.py` (TransactionService never touches session).
- **Legacy window (affected by fix A)** — `backend/sales/cash.py:91-135`;
  `backend/sales/summary.py:91-111, 114-168`.
- **Dashboard bucketing & prior-day surface** — `backend/dashboard/services.py`:
  `_local_midnight_utc:74`, `_range_aggregates:104`, `current_session_payload:463`,
  `previous_day_sessions` `:505-510`; `frontend/src/SessionSummaryCard.tsx:191-208`.
- **Frontend gate / prior-day link** — `frontend/src/RequireOpenSession.tsx`,
  `frontend/src/session.ts:33`, `frontend/src/ClosePage.tsx` (`/close?session=<id>`),
  `frontend/src/DashboardTypes.ts:71`.
- **Tests** — `backend/tests/test_session_lifecycle.py` (no-auto-close invariant),
  `backend/tests/test_sessions.py`, `backend/dashboard/tests.py:476-660`
  (previous-day + scoping), `backend/dashboard/test_qe_regression.py`,
  `frontend/tests/session-manual-close.spec.ts`.

---

## References
- `research/register-auto-close-session-lifecycle.md` (t_be9660b2, prior sweep)
- `research/dashboard-metrics-and-data-contract.md` (dashboard session payload)
- `backend/tests/test_session_lifecycle.py` — architecture tripwires + cross-day behaviour
- `docs/designs/adr-001-register-day-open-sessions.md:57-61,122-136` — day-capture, midnight handoff
- research/timezone-data-model-api-ux-contract.md (t_33d8d958) — timezone day boundary
- git: `b5e5a22` (previous-day surface), `a12d912` (previous-day close scoping)
