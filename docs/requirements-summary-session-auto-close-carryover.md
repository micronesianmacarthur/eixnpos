# Requirements Summary — Manual Session Lifecycle & Multi-Day Carryover (T14)

**Decision (one line).** A register session is closed only when a user explicitly
completes close and reconciliation; an unclosed shift stays that register's
active shift on every later business day until then, and the transactional UI
resumes it instead of prompting for a new one.

**Task:** t_4ab67d4c — T14 Requirements Summary: Strictly Disable Session
Auto-Close & Enforce Multi-Day Carryover
**Status:** requirements captured; implementation present on
`wt/t_3e31d12e @ 8def1cb` (no-auto-close guard) and `wt/t_b7d83944 @ c856ac3`
(multi-day carryover). Baseline for this summary: `ac2508f`.
**Audits:** `research/session-multiday-carryover-audit.md` (t_04fb3ebd) and the
independent re-verification in t_3e31d12e.

**Grades.** `[audited]` = confirmed by repository-wide source search; `[source]` =
read directly at an implementation commit; `[test]` = pinned by a test at that
commit (test results reported by the implementation worker, not re-run here).

## Relevant facts

- No automatic close path exists at HEAD or on any local/origin branch: no
  scheduler, management command, signal, setting, infra timer, or frontend
  timer calls a close. The only writer of `status='closed'`/`closed_at` is
  `SessionViewSet.close`; admin marks both fields read-only. `[audited]`
- `test_session_lifecycle.py` already asserted the absence of an auto-close
  setting and of a second lifecycle writer. t_3e31d12e added
  `backend/tests/test_auto_close_source_guard.py` to pin that invariant: only
  `sessions/views.py:close` may write lifecycle fields, the only frontend
  `/close/` POST is the `ClosePage.tsx` form submit (no timer), the dashboard
  earlier-day notice is read-only, close answers POST only, and anonymous close
  is rejected while manual POST still closes and records the closer. `[source]`,
  `[test]`
- t_b7d83944 added carryover without a schema change: `resolve_open_session`
  falls back to the register's most recent earlier-day open session;
  `GET /api/sessions/current/` returns it with `carriedOver: true` when no
  explicit `day` is given; `POST /api/sessions/` returns `409` while an earlier
  shift is open; the legacy `session IS NULL` close/summary sweep is capped at
  the shift's business-day end. `[source]`, `[test]`

---

## 1. Requirements

| ID | Requirement | Where satisfied | Grade |
| --- | --- | --- | --- |
| R-T14.1 | Nothing closes a session automatically: no time-based trigger (UTC midnight, day-end rollover), scheduled job, signal, or frontend timer changes `status` to `closed`. | No such path exists `[audited]`; `NoAutomaticCloseSourceGuardTests` and `NoAutomaticCloseArchitectureTests` pin it `[test]` | `[audited]`, `[test]` |
| R-T14.2 | A session changes status only when a user explicitly completes close and reconciliation, through the Close screen or `POST /api/sessions/{id}/close/`. | `SessionViewSet.close` is the sole lifecycle writer `[source]`; `ManualCloseStillWorksTests` `[test]` | `[source]`, `[test]` |
| R-T14.3 | An unclosed shift from an earlier business day stays active and carries over into the next day, and every later day while it remains unclosed. | `resolve_open_session` earlier-day fallback; one `Session` row reused (no new `session` per day) `[source]`; `MultiDayCarryoverTests` `[test]` | `[source]`, `[test]` |
| R-T14.4 | With a carryover shift, no "Start a New Session" modal is shown; the route guard resumes the existing shift. | `current/` returns the carried shift as open with `carriedOver: true` and no `day` parameter needed; frontend `CurrentSession.carriedOver` type added `[source]`; `test_current_reports_the_carryover_shift_as_open` `[test]` | `[source]`, `[test]` |
| R-T14.5 | Sales made on a later day while a shift is still open are linked to that carried shift, not orphaned as `session=NULL` and swept into a different day's reconciliation. | `resolve_open_session` returns the carried shift on the sale-create path `[source]`; `test_next_day_sale_is_attributed_to_the_carryover_session` `[test]` | `[source]`, `[test]` |
| R-T14.6 | The operator cannot open a second shift on a register while an earlier shift is still open; they must close and reconcile the carried shift first. | `POST /api/sessions/` returns `409` with a detail naming the earlier business day `[source]`; `test_new_session_is_refused_while_a_carryover_shift_is_open` and `..._allowed_after_..._closed` `[test]` | `[source]`, `[test]` |
| R-T14.7 | Closing a carried shift reconciles every day it spanned against the single starting float; `business_day`, opener, and starting cash are not rewritten. | Close and `compute_session_summary` use the one session row across days `[source]`; `test_carryover_reconciles_sales_from_every_day_it_spanned` `[test]` | `[source]`, `[test]` |
| R-T14.8 | Legacy unlinked (`session=NULL`) sales from after the shift's business day are not absorbed into its reconciliation; same-day legacy rows still are. | Cash/summary legacy fallback capped at `business_day_end(shift.business_day)` `[source]`; `test_later_day_null_sale_is_not_absorbed_into_carryover_reconciliation` and `test_same_day_unlinked_sale_still_counts_for_legacy_backfill` `[test]` | `[source]`, `[test]` |
| R-T14.9 | An explicit `?day=` query remains a strict per-day lookup; carryover applies only to the default (no `day`) lookup. | `current/` branches on `explicit_day` `[source]`; `test_current_explicit_day_stays_a_strict_day_lookup` `[test]` | `[source]`, `[test]` |

**Removed triggers or prompts.** None were deleted: the audits found no
auto-close trigger, timer, or forced-new-session prompt to remove. The change is
additive (carryover behavior and durable guard tests), so there is no removed
configuration or dead setting to document. R-T14.1 is enforced by absence plus
the source guards rather than by deleting a feature.

---

## 2. Out of scope (by design)

- Auto-close configuration: no interval, cutoff time, feature flag, or setting
  is introduced; an unread flag would be dead configuration, and the lifecycle
  tests forbid one.
- Carrying a float value forward into a newly opened shift. Carryover reuses the
  one open `Session` row; `starting_cash` stays the original amount.
- Per-day splits inside a carried shift's Z-report. The carried shift's
  Z-report spans all days it covered; daily dashboard KPIs bucket by sale day.
- A database constraint for create-while-carryover. The `409` is a view
  pre-check, so a narrow concurrent-create window remains; the UI guard resumes
  the existing shift instead of racing it.
- Schema changes or migrations: none were added for this requirement.

## 3. Acceptance evidence (reported by implementation workers)

- `tests.test_auto_close_source_guard`: 7/7; broader session suites 187/187
  (t_3e31d12e).
- `tests.test_session_lifecycle`: 15/15; sessions/sales/summary/cash suites
  92/92, 128/128, 117 (14 skipped); frontend `tsc -b` and `manage.py check`
  clean (t_b7d83944).
- No migrations, no feature flags on either branch.

## 4. Operations and rollback

Day-to-day procedure, troubleshooting, and rollback for this behavior are in
the [session lifecycle runbook](runbooks/session-lifecycle-runbook.md). The
reader-facing explanation is in
[Register session lifecycle: manual close only](register-session-lifecycle.md),
and the wire format is in the [session API reference](api/sessions-api.md).
