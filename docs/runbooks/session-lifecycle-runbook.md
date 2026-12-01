# Runbook: register sessions, manual close, and multi-day carryover

For cashiers, managers, and owners working a register. eixnPOS never closes a
session for you. An open shift stays open across every midnight until a person
counts the drawer and closes it. If a shift is left open, the register keeps
using that same shift on later days instead of starting a new one.

Roles, permissions, and the full error list are in
[Register session lifecycle: manual close only](../register-session-lifecycle.md).
The API contract is in [Session API reference](../api/sessions-api.md).

## Before you start

- Sign in with an active `cashier`, `manager`, or `admin` account that has access
  to the register (empty register `cashiers` list = every signed-in user).
- Know whether you are resuming an existing shift or opening a new one. The
  Sales, Sales Manager, and Close screens require an open session; with no open
  session you are prompted to start one.
- If a shift is still open from an earlier day, that shift is the active one. Do
  not open a second shift on the same register.

## Start or resume a shift

1. Open **Sales**. If there is no open session, the **Start your shift** dialog
   asks for starting cash; enter the drawer float and choose **Start shift**. (The
   dashboard's Session card offers the same **Start shift** action when no shift
   is open — it enters this dialog on the Sales screen.)
2. If a shift from an earlier day is still open, no modal appears: you are
   already inside the carried shift. Cash sales from today are recorded against
   it. Nothing was auto-closed overnight, and nothing forced a restart.
3. If a modal appears while you believe a shift is still open, check
   [the troubleshooting table](#if-something-goes-wrong) before starting a new
   shift — starting a duplicate splits one physical drawer across two sessions.

## Close a shift (manual, required)

1. Open **Close** from the sidebar.
2. On **Count cash**, enter each bill and coin count. The screen shows starting
   cash, cash sales, expected total, your count, and the over/short figure.
3. Choose **Continue to Summary** and review sales, revenue, profit/loss,
   payments, and reconciliation. A carried shift's summary includes the sales
   from every day it spanned, counted against the original starting float.
4. Choose **Continue to Close & Backup**. Choose **Backup to USB** first if you
   want a database backup written to the configured path.
5. Choose **Close Session & Print Z-Report**. The close is stamped with
   `closed_at`, an immutable Z-report snapshot is filed in the same transaction,
   and a backup runs when a backup path is configured.
6. If you want to keep selling, enter the new drawer float under **Start the
   next session** and choose **Start Next Session**. A new session can be opened
   once the carried shift is closed.

A PDF or backup failure is logged but does not block the close. A failure to
capture the summary snapshot rolls the close back and the shift stays open.

## When an earlier-day shift is carried over

- The dashboard's **Open shift from an earlier day** section lists still-open
  shifts from previous business days with their day and age. Use its **Close &
  reconcile** link to go straight to `/close?session=<id>` for that shift.
- `GET /api/sessions/current/` (no `day` parameter) returns the carried shift as
  `open: true` with `carriedOver: true` and the `day` it originally started. The
  route guard resumes it; no start-shift modal is shown.
- Passing an explicit `?day=YYYY-MM-DD` stays a strict per-day lookup: it will
  **not** fall back to a carried shift from another day. Use it to inspect a
  specific day, not to find an earlier open shift.
- `POST /api/sessions/` returns `409` with a detail naming the earlier business
  day while a carried shift is still open. Close and reconcile that shift first;
  the `409` is a view pre-check, not a database constraint, so do not rely on it
  as a hard lock under a simultaneous create.

## Operations notes for the owner/operator

- **Nothing to schedule or toggle.** There is no auto-close interval, cutoff
  time, feature flag, setting, cron job, or background worker to enable or
  disable. Closing is always a user action. Do not add a scheduler to "fix"
  overnight shifts — a source guard test fails if another lifecycle writer is
  introduced without updating the guard and ADR-001.
- **Timezone.** `BusinessInfo.timezone` (IANA; UTC if unset) decides which
  calendar date is stored in `business_day` when a shift opens. Set it to the
  store's real timezone before going live. Changing it later affects new
  sessions only; it never closes or re-dates an existing one.
- **Day accounting differs by surface.** A carried shift's Z-report covers all
  days it spanned against one starting float; daily dashboard KPIs bucket by
  sale day. There is no per-day split inside a carried shift.
- **Backups** run at session close when a backup path is configured. A carried
  shift is not backed up at midnight; its backup happens when it is closed.
- **Housekeeping.** Check the dashboard's earlier-day section at opening time
  and close stale shifts the same day. Left open, they keep accumulating sales
  and remain unreconciled against physical cash.

## If something goes wrong

| What you see | Likely cause | What to do |
| --- | --- | --- |
| **Start your shift** dialog although a shift is still open | Looking at a register/day with no matching open session, or an explicit `day` was used | Use the dashboard's **Close & reconcile** link, or query `current/` without `day` to resume the carried shift, before starting a new one |
| `409 ... A shift opened on an earlier business day is still open on this register (business day YYYY-MM-DD)` | A start was attempted while an earlier shift is open | Close and reconcile that shift from its **Close & reconcile** link, then start the new shift |
| `409 A session is already open on this register for this business day` | A start was attempted on a register/day that already has an open session | Close that session first or use a different register |
| `403 You do not have access to this register` | Account is not in the register's `cashiers` list | Ask an admin to add you to that register |
| `400 already closed` | Another user closed the session at the same time | Reload; do not retry the close |
| Summary shows sales from multiple days in one shift | Expected for a carried shift | Confirm the Z-report against the physical drawer for all days it spanned; no per-day split exists |
| Z-report `404` about a shift closed before snapshots existed | Legacy closed shift with no filed snapshot | No report can be re-downloaded; figures are not recomputed from live data |

## Rollback notes

This behavior shipped with no schema change and no migration, so rollback needs
no database step.

- **Reverting multi-day carryover** means reverting the two carryover commits on
  the integration branch (`c856ac3` then `b10bef4` — operator action, not run
  while writing this runbook). After a revert: `current/` no longer surfaces an
  earlier-day shift as open (the start-shift modal returns), `POST /api/sessions/`
  no longer blocks a new shift while an older one is open, and next-day sales
  with only an earlier-day shift open become `session=NULL` again. Those
  unlinked sales are then swept into the prior shift's reconciliation by the
  legacy time-window rule, and the business-day cap on that sweep is removed.
  Already-linked `Sale.session` values are not rewritten by a code revert.
- **Reverting the no-auto-close guard** (`8def1cb`) removes test-only guards; it
  does not change runtime behavior. Any future code that legitimately writes
  session lifecycle fields must extend `CLOSE_WRITER_MODULE` /
  `CLOSE_WRITER_FUNCTION` in `backend/tests/test_auto_close_source_guard.py`
  and update ADR-001 in the same change.
- **Do not "restore" auto-close.** There is no prior auto-close implementation
  to roll forward to on any branch; automated source guards exist specifically
  to keep it that way.

## Related

- [Requirements summary: manual session lifecycle & multi-day carryover](../requirements-summary-session-auto-close-carryover.md)
- [ADR-001 — Register/day-scoped open sessions](../designs/adr-001-register-day-open-sessions.md)
- [Changelog](../../CHANGELOG.md)
