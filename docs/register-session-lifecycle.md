# Register session lifecycle: manual close only

This guide answers two questions for anyone who runs a register: what happens to
an open shift at midnight, and how you close it. Short answer: nothing happens
at midnight. The shift stays open until a cashier, manager, or admin closes it.

## Does my session close at midnight?

No. eixnPOS does not close register sessions at day-end, at midnight, or on any
schedule. There is no cron job, scheduled task, rollover check, or timer that
changes a session to `closed`. A session changes status only when someone
explicitly closes it — either with **Close Session & Print Z-Report** on the
Close screen or with `POST /api/sessions/{id}/close/`.

A session you open before midnight is therefore still open the next morning,
and the morning after that. Its cash has not been counted, its Z-report has not
been filed, and it has not been reconciled until someone performs the close.

There is no configuration flag, feature toggle, or admin setting that turns
auto-close on or off. This behavior is not configurable in v1; do not go
looking for a switch. The store timezone on `BusinessInfo` affects which
calendar date a shift is recorded under (see below), not whether it closes.

## Close a session manually

1. Sign in and open **Close** from the sidebar. The item is shown to cashiers,
   managers, and admins.
2. On **Count cash**, enter the quantity of each bill and coin currently in the
   drawer. The screen shows starting cash, cash sales, the expected total, your
   counted total, and the over/short figure.
3. Choose **Continue to Summary** and review the shift's sales, revenue,
   profit/loss, payments, and cash reconciliation.
4. Choose **Continue to Close & Backup**. If you want a database backup written
   to the configured backup path, choose **Backup to USB** first.
5. Choose **Close Session & Print Z-Report**. The close is stamped with a
   `closed_at` time, an immutable Z-report snapshot of the figures is filed in
   the same transaction, and a backup is triggered when a backup path is set.
6. Use **Print Z-report (PDF)** to open the filed report. To continue selling,
   enter the new drawer float under **Start the next session** and choose
   **Start Next Session**.

If the Z-report cannot be generated, the close itself still completes and the
failure is logged. If the summary snapshot cannot be captured, the close rolls
back and the shift stays open rather than filing a report with no figures.

## A session opened on an earlier day

The business day is the store's local calendar date, captured once when the
session opens and never rewritten. A shift opened at 23:50 on Monday stays a
Monday session after midnight; it does not become Tuesday's session and it is
not closed by the day change.

An open Monday session is not replaced by a fresh Tuesday session. The same
`Session` row stays active across midnight and keeps owning the register's
drawer: Tuesday's and Wednesday's sales are linked to it, and its `business_day`,
starting cash, and opener stay as they were on Monday. Nothing closes it or
forces a restart. This is **multi-day carryover**, and it continues for as long
as the shift stays unclosed and unreconciled.

Because the shift is still open, the app's "current session" lookup returns it
on Tuesday with `carriedOver: true`, so the Sales / Sales Manager / Close screens
resume it and **no "Start a New Session" modal appears**. The dashboard also
lists still-open older shifts under **Unclosed shift from an earlier day** with
their business day and age, plus a **Close & reconcile** link that takes you
straight to `/close?session=<id>` to count and close that shift. The Close screen
states that closing is always manual — nothing closes a shift automatically.

You cannot start a second shift on that register while the carried shift is
open: `POST /api/sessions/` returns `409` naming the earlier business day. Close
and reconcile the carried shift first. On the API, ask for the current shift with
no `day` parameter, then close it by ID:

```text
GET /api/sessions/current/?register=<register-id>
POST /api/sessions/{id}/close/
```

Passing `?day=YYYY-MM-DD` is a strict lookup of that one day: it does **not**
fall back to a carried shift from an earlier day. API callers inspecting a
specific day should use it; callers resuming work should not.

If the Close screen says **No session to close** while you know a shift is still
open, use the dashboard's **Close & reconcile** link. Do not assume the system
closed it for you.

## Who can close a session

- Any signed-in user with access to the register may close its open session:
  a **Cashier**, **Manager**, or **Admin** can do it. You do not have to be the
  person who opened the shift.
- Access is configured on the register's `cashiers` list. When that list is
  empty — the v1 default — every signed-in user has access. If you are not in
  the list, you get `403 You do not have access to this register` and you
  cannot see or close that register's sessions.
- Managers and admins can see open shifts across all registers on the
  dashboard, but the close endpoint still checks register access.
- The session's `cashier` field records who opened it for audit; it does not
  grant or restrict the right to close.

## For administrators

- **Nothing to configure:** there is no auto-close interval, cutoff time, or
  feature flag to set. The only way to close a session is an explicit close
  request, and no background job needs to be enabled or disabled.
- **Business day:** `BusinessInfo.timezone` is the IANA timezone used to decide
  which date is stored in `business_day` when a session opens (UTC if unset).
  Changing it changes day assignment for new sessions; it never closes an
  existing session or rewrites one's day.
- **Cross-day shifts:** a session left open across a day boundary keeps
  accumulating its own figures and can be closed at any later time. Sales made
  on later days link to that same carried shift, so its Z-report spans all the
  days it covered against the original starting float. Its `business_day` is
  not rewritten. Daily dashboard KPIs still bucket by the day each sale was
  made; there is no per-day split inside the carried shift's Z-report.
- **Backups:** a configured backup path causes a backup at session close. A
  failure to write the PDF or run the backup is logged and does not block the
  close.

## If something goes wrong

| What you see | Likely cause | What to do |
|---|---|---|
| **No session to close** on the Close screen | No open session on that register, or an explicit `day` was supplied that has none | On the dashboard, check **Unclosed shift from an earlier day** and use its **Close & reconcile** link; API callers can query `/api/sessions/current/?register=<id>` with no `day` to resume a carried shift and close it by ID |
| `409 ... A shift opened on an earlier business day is still open on this register (business day YYYY-MM-DD)` | A start was attempted on a register whose previous shift was carried over and is still open | Close and reconcile that shift from its **Close & reconcile** link, then start a new session |
| `409 A session is already open on this register for this business day` | A start was attempted on a register/day that already has an open session | Close that session first, or start on a different register |
| `403 You do not have access to this register` | Your account is not in the register's `cashiers` list | Ask an admin to add you to that register |
| `400 already closed` | Another user closed the session at the same time | Reload; do not retry the close |
| Z-report `404` about a shift closed before snapshots existed | Legacy closed shift with no filed snapshot | No filed report can be re-downloaded; figures are not recomputed from live data |

## Related

- [Session API reference](api/sessions-api.md) — request/response details and
  error semantics.
- [Runbook: register sessions, manual close, and multi-day carryover](runbooks/session-lifecycle-runbook.md)
  — step-by-step operations, troubleshooting, and rollback notes.
- [Requirements summary: manual session lifecycle & multi-day carryover](requirements-summary-session-auto-close-carryover.md)
  — what the requirement is and where each point is satisfied.
- [Changelog](../CHANGELOG.md) — release notes for this behavior.
