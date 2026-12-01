# Session state and prompt copy — canonical spec (Dashboard, Sales, Close)

**Status:** proposed acceptance spec for the T20 session-card fix (audit task
`t_8f0a9a0d`). It describes the copy the fix must use; except where a row says
"current", **none of the proposed copy is shipped yet**. The implementer of
`t_d9f599ca` can use §2 directly as the acceptance table.

**Reader:** the implementer and reviewer of the dashboard Session-card fix. You
need no prior context beyond the repo.

**Authority:** §2 is the single source of truth for session state naming and
prompt wording. If code, tests, or other docs disagree with it, they are wrong
(or this doc is stale) — resolve the conflict in the same change, do not pick
one locally.

Copy inside `“...”` is literal UI text. `<angle-bracketed>` parts are values the
UI substitutes. `&` in JSX (`&amp;`) renders as `&`; the ellipsis is `…`.

---

## How to read the state table

The table uses one derived value per screen at a time. Inputs:

- `today` — number of **unclosed** (`status='open'`) sessions whose
  `business_day` equals the payload's `business_day`. This is
  `GET /api/dashboard/` → `session.sessions` / `session.count` / `session.open`.
- `earlier` — number of **unclosed** sessions whose `business_day` is before
  the payload's `business_day`. This is `session.previous_day_sessions` /
  `previous_day_count`. On Sales and Close, `GET /api/sessions/current/`
  reports the equivalent single carried shift as `open: true, carriedOver: true`.
- `focus` — the status of the session the Close screen resolved: `none`,
  `open`, or `closed` (from `?session=<id>` or `/sessions/current/`).
- `phase` — screen-local phase: `loading`, `error`, `idle`, `count`, `summary`,
  `pending-close`, `just-closed`, `next-started`.

**Evaluate rows top to bottom; the first matching row wins.** Each row's
condition therefore excludes every row above it. That is what makes the rows
mutually exclusive: no two rows can be true at once for one screen. The
`phase` qualifier in rows 6–9 deliberately excludes the Close screen's
`pending-close`, `just-closed` and `next-started` phases, which have their own
rows.

The underlying defect this spec exists to fix: `SessionSummaryCard` computes
`hasOpen = session.open && sessions.length > 0` (line 141), and `session.open`
from `/api/dashboard/` is `bool(sessions)` where `sessions` contains **today's**
shifts only (`backend/dashboard/services.py:512`). An unclosed earlier-day
shift is therefore counted in `earlier` but not in `today`, so the card renders
the row-6 label “No open shift” while the same card renders a row-7
“Close & reconcile” link. Sales and Close use `/sessions/current/`, which
returns `open: true` for that same shift with `carriedOver: true`, so they
never show the start prompt. Row 7 removes the contradiction by treating an
unclosed shift as open regardless of its business day.

---

## 1. Inventory of current user-facing strings

Every user-facing session-state string at HEAD, with its exact current copy.

| Screen | File:line | Exact current copy | Current trigger | State it actually means |
| --- | --- | --- | --- | --- |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:115` | “Could not load the current session.” | `error && !session` | LOAD_ERROR |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:117` | “Retry” | same | LOAD_ERROR CTA |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:43` | “Open since {opened_at_local}” | single session in `sessions` | OPEN_CURRENT |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:45-52` | “Register {name} · Opener {username} · Cashiers {names} · Starting cash {money}” | same | OPEN_CURRENT detail |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:60` | “Close & reconcile” | `session.can_close` | close CTA |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:146` | `aria-label` “Open shifts” / “Register sessions” | `hasOpen` | a11y label (follows the defect) |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:159` | “{N} open shifts” | `sessions.length > 1` | OPEN_CURRENT |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:162` | “Across {N} registers” | same | OPEN_CURRENT detail |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:181` | “No open shift” | `!hasOpen` (today only) | **NO_SESSION or CARRYOVER_ONLY — ambiguous** |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:184` | “Today's register is closed, but an earlier shift is still open. Close and reconcile it below.” | `!hasOpen && previous_day_sessions.length > 0` | CARRYOVER_ONLY (contradicts the heading) |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:185` | “Open a register to start selling.” | `!hasOpen && previous_day_sessions.length === 0` | NO_SESSION (prose, not a CTA) |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:193-196` | “Unclosed shift from an earlier day” / “{N} unclosed shifts from earlier days” | `previous_day_sessions.length > 0` | CARRYOVER list heading |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:198-201` | “Shifts stay open until a cashier, manager, or admin closes and reconciles them — they never close automatically at midnight.” | same | manual-close reminder |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:77-86` | “Register {name}” / “Business day {day} · opened {time}[ · {N} days ago][ · Opener {username}]” | each earlier-day row | CARRYOVER detail |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:92` | “Close & reconcile” | each earlier-day row | close CTA |
| Dashboard | `frontend/src/SessionSummaryCard.tsx:211-214` | “Close and reconcile the drawer when the shift ends. A shift stays open — even overnight — until someone closes it manually.” | `hasOpen` | manual-close reminder (duplicated) |
| Dashboard | `frontend/src/DashboardPage.tsx:142` | “No completed sales today — start a sale or check open shifts.” | `today.sales_count === 0` | unrelated to session state; misleading when no session |
| Sales (guard) | `frontend/src/RequireOpenSession.tsx:244` | “Checking for an open session…” | `phase === 'loading'` | LOADING |
| Sales (guard) | `frontend/src/RequireOpenSession.tsx:124` | “Could not check for an open session. Sales will load anyway.” | check failed (fail-open banner) | LOAD_ERROR |
| Sales (guard) | `frontend/src/RequireOpenSession.tsx:270` | “Start your shift” | `phase === 'needs-session'` | NO_SESSION dialog title |
| Sales (guard) | `frontend/src/RequireOpenSession.tsx:288-292` | “There is no open session for today. Enter the cash you are placing in the drawer to begin the shift. A shift stays open — even overnight — until a cashier, manager, or admin closes it; if an earlier shift is still open, close and reconcile it from the dashboard first.” | same | NO_SESSION dialog body |
| Sales (guard) | `frontend/src/RequireOpenSession.tsx:321` | “Starting…” / “Start shift” | same | start CTA (shipped) |
| Sales (guard) | `frontend/src/RequireOpenSession.tsx:72-77` | “Enter a starting cash amount.” / “Starting cash must be a number.” / “Starting cash cannot be negative.” / “Starting cash cannot exceed $1,000.00.” | invalid input | form validation, not session state |
| Unused component | `frontend/src/StartSessionModal.tsx:138,152,199` | “Start session” / “No session is open. Enter the starting cash for the drawer to begin a shift.” / “Start Session” | never rendered — **no imports in `frontend/src`** | dead copy; do not treat as canonical |
| Close | `frontend/src/ClosePage.tsx:321-326` | “Close” / “Count the drawer, review the shift, and close the session with a Z-report. Closing is always manual — nothing closes a shift automatically.” | always | page header |
| Close | `frontend/src/ClosePage.tsx:330` | “Loading session…” | `loading` | LOADING |
| Close | `frontend/src/ClosePage.tsx:334` | “Could not load the session” | `error` | LOAD_ERROR |
| Close | `frontend/src/ClosePage.tsx:201` | “That close link is not valid. Open Close from the dashboard.” | invalid `?session=<id>` | LOAD_ERROR (invalid target) |
| Close | `frontend/src/ClosePage.tsx:344-348` | “No session to close” / “There is no open session for today. If a shift from an earlier day is still open, the dashboard lists it under “Unclosed shift from an earlier day” with a Close & reconcile link.” | `!session && !error` | NO_SESSION |
| Close | `frontend/src/ClosePage.tsx:358-362` | “This session is already closed” / “It was closed[ on {closed_at}]. No further action is needed.” | `session.status !== 'open'` | CLOSED_TARGET |
| Close | `frontend/src/ClosePage.tsx:383-388` | “This shift belongs to business day {day}. Sessions stay open across days until someone closes and reconciles them here.” | `session.business_day` | CARRYOVER notice |
| Close | `frontend/src/ClosePage.tsx:391` | “Count cash” / “Summary” / “Close & backup” | flow steps | Close sub-phases |
| Close | `frontend/src/ClosePage.tsx:566-568` | “Close & backup” / “Back up the database, then close the session and print the Z-report.” | `step === 2` | PENDING_CLOSE |
| Close | `frontend/src/ClosePage.tsx:578` | “Backup to USB” | `step === 2` | PENDING_CLOSE action |
| Close | `frontend/src/ClosePage.tsx:594` | “Session closed. The Z-report was saved and a backup was triggered.” | `closed === true` | JUST_CLOSED |
| Close | `frontend/src/ClosePage.tsx:608-609` | “Next session started with {money} in starting cash.” | `nextSession !== null` | NEXT_STARTED |
| Close | `frontend/src/ClosePage.tsx:617-645` | “Start the next session” / “Starting cash” / “Starting…” / “Start Next Session” | `closed && !nextSession` | JUST_CLOSED CTA |
| Close | `frontend/src/ClosePage.tsx:660` | “Closing…” / “Close Session & Print Z-Report” | `step === 2`, before POST | PENDING_CLOSE CTA |
| Close | `frontend/src/ClosePage.tsx:372,602` | “Print Z-report (PDF)” | closed session | CLOSED_TARGET / JUST_CLOSED CTA |
| Close | `frontend/src/ClosePage.tsx:337,375` | “Back to dashboard” | empty/closed/error states | recovery CTA |
| Close | `frontend/src/ClosePage.tsx:674,678` | “Back” / “Continue to Summary” / “Continue to Close & Backup” | flow navigation | Close sub-phase nav |

Docs that quote the old copy and must be synced when the copy changes:
`docs/register-session-lifecycle.md:62-65,123`,
`docs/runbooks/session-lifecycle-runbook.md:25,55,93-94`,
`docs/session-guard-manual-checklist.md:20,29,47`,
`research/dashboard-metrics-and-data-contract.md:339,345`.

---

## 2. Canonical state → label → CTA → screens

| State | Condition (first match wins) | Label — exact copy | CTA — exact copy | Screens affected |
| --- | --- | --- | --- | --- |
| `LOADING` | `phase=loading`, no usable session data | Dashboard: no text (skeleton). Sales: “Checking for an open session…”. Close: “Loading session…”. | none | Dashboard, Sales, Close |
| `LOAD_ERROR` | `phase=error`, no usable session data; invalid target is a sub-case | Dashboard: “Could not load the current session.” Sales: API message or “Could not check for an open session. Sales will load anyway.” Close: “Could not load the session” + message; invalid target: “That close link is not valid. Open Close from the dashboard.” | Dashboard: “Retry”. Close: “Back to dashboard”. Sales: none — fail open and render the guarded screen. | Dashboard, Sales, Close |
| `JUST_CLOSED` | `phase=just-closed && !next-started` | “Session closed. The Z-report was saved and a backup was triggered.” | “Print Z-report (PDF)”; form “Start the next session” → “Start Next Session” | Close |
| `NEXT_STARTED` | `phase=just-closed && next-started` | “Next session started with {money} in starting cash.” | “Print Z-report (PDF)” | Close |
| `CLOSED_TARGET` | `phase=idle && focus=closed` | “This session is already closed” + “It was closed[ on {closed_at}]. No further action is needed.” | “Print Z-report (PDF)”; “Back to dashboard” | Close |
| `PENDING_CLOSE` | `phase=pending-close` (Close step 2, close POST not yet sent) | “Close & backup” + “Back up the database, then close the session and print the Z-report.” | “Backup to USB”; “Close Session & Print Z-Report” | Close |
| `NO_SESSION` | `phase∈{idle,count,summary} && focus≠closed && today=0 && earlier=0` | “No open shift” | Dashboard: “Start shift” (**proposed new CTA**; current prose “Open a register to start selling.” is not a CTA). Sales: dialog “Start your shift” → “Start shift”. Close: “No session to close” + “Back to dashboard”. | Dashboard, Sales, Close |
| `CARRYOVER_ONLY` | `phase∈{idle,count,summary} && focus≠closed && today=0 && earlier>0` | “Open shift from an earlier day” (1) / “{N} open shifts from earlier days” (**proposed**; replaces “No open shift” in this state) | “Close & reconcile” on each row. Sales: **no** start dialog. Close: “Close & reconcile” when targeted by `?session=<id>`, otherwise the carryover notice and the close flow. | Dashboard (primary), Sales and Close must agree |
| `OPEN_CURRENT` | `phase∈{idle,count,summary} && focus≠closed && today>0 && earlier=0` | “Open since {opened_at_local}” (1) / “{N} open shifts” (>1) | “Close & reconcile” on each closable row | Dashboard, Sales, Close |
| `OPEN_CURRENT_WITH_CARRYOVER` | `phase∈{idle,count,summary} && focus≠closed && today>0 && earlier>0` | “{N} open shifts” plus the earlier-day list headed “{N} open shifts from earlier days” | “Close & reconcile” on both lists | Dashboard (primary); Sales/Close act on the current session |

**Closability rule (a qualifier, not a state).** `can_close` gates the CTA only,
never the label. A session that exists but that the caller may not close still
renders with its open/carryover label and **no** “Close & reconcile” link. The
dashboard's `previous_day_sessions` is already restricted to registers the
caller may operate, so every earlier-day row it lists has a working close link;
do not widen that list when fixing the derivation.

**Close screen step copy** (sub-phases of the open states above, mutually
exclusive by `step`): `step=0` “Count cash” / “Enter the bills and coins
currently in the drawer.”; `step=1` “Session summary”; `step=2` PENDING_CLOSE.
Navigation: “Continue to Summary” then “Continue to Close & Backup”, with
“Back” on steps 1–2.

---

## 3. Contradictions and wording drift

1. **The reported contradiction (row 6 vs row 7).** With `today=0, earlier>0`,
   `SessionSummaryCard.tsx:141` sets `hasOpen=false`, so line 181 renders
   “No open shift”; lines 183-184 and 191-208 still render an open earlier-day
   shift with “Close & reconcile”. The card says the drawer is closed and open
   in the same view. Reproduction: payload
   `{open:false, sessions:[], previous_day_sessions:[<open session with business_day < today>]}`.
   `frontend/tests/unit/sessionSummaryCard.test.tsx:105-132` currently asserts
   this contradictory render, so the test pins the bug.
2. **Three screens, two sources of truth.** `/api/dashboard/` `session.open`
   is `bool(today's sessions)` (`backend/dashboard/services.py:512`);
   `/api/sessions/current/` returns `open:true, carriedOver:true` for the same
   earlier-day shift (`backend/sessions/views.py:187-206`). Sales and Close
   agree with each other; the dashboard disagrees with both.
3. **Start-CTA copy drift.** Shipped Sales guard: “Start your shift” /
   “Start shift”. Dead `StartSessionModal.tsx`: “Start session” /
   “Start Session” with a “Cancel” button. Stale Playwright
   `frontend/tests/session-guard.spec.ts:158,172,195,233` asserts the dead copy
   and a Cancel button that no shipped modal has; the passing navigation tests
   (`sales-navigation.spec.ts`, `sales.spec.ts`, `session-start.spec.ts`) assert
   “Start shift”. Docs (`session-guard-manual-checklist.md:20,29`,
   `runbooks/session-lifecycle-runbook.md:25`) also say “Start Session”.
4. **Close-CTA shorthand vs literal copy.** T20 and the ticket shorthand say
   “Close & Recon”. No such string exists. The shipped navigation link is
   “Close & reconcile”; the Close screen's committing action is
   “Close Session & Print Z-Report”. They are different actions and should stay
   differently worded.
5. **Duplicate manual-close reminders.** `SessionSummaryCard.tsx:198-201` and
   `211-214` both explain that shifts never auto-close; only the second is
   gated on `hasOpen`. One sentence should carry the fact.
6. **Dashboard banner suggests an impossible action.** `DashboardPage.tsx:142`
   “start a sale or check open shifts” appears when `sales_count === 0`. With
   no session, “start a sale” sends the cashier into the start-shift dialog;
   “check open shifts” is unlinked and vague. Point at the Session card
   instead.
7. **aria-label follows the defect.** `SessionSummaryCard.tsx:146` announces
   “Register sessions” when `hasOpen` is false even if a carryover shift is
   open. Fix it from the same state value as the heading.

---

## 4. Required copy/behavior changes

1. Derive one `sessionState` from `today`, `earlier`, `focus`, and `phase`, and
   drive both the status label and the CTA from it. Make an unclosed shift open
   regardless of its `business_day` (rows 7–9).
2. Replace “No open shift” with “Open shift from an earlier day” /
   “{N} open shifts from earlier days” when `earlier>0 && today=0`; use it as
   the card's main label, not a nested heading. Keep “Open since …” /
   “{N} open shifts” for today's shifts.
3. Add a “Start shift” CTA to the dashboard's `NO_SESSION` state. It must open
   the same starting-cash flow as the Sales guard. (The coder card calls this
   the “Start Session CTA”; the canonical *literal button text* is “Start
   shift” — it is the copy that ships and that the passing tests assert.)
4. Keep “Close & reconcile” for links to `/close?session=<id>` and
   “Close Session & Print Z-Report” for the Close screen's final POST. Do not
   introduce “Close & Recon”.
5. Remove or align `StartSessionModal.tsx` (unused) and update
   `session-guard.spec.ts` to the shipped copy so the suite stops asserting a
   modal that cannot render.
6. Remove the duplicated manual-close reminder (§3 item 5) and rewrite the
   Dashboard empty-sales banner (§3 item 6).
7. Update the tests that pin the contradiction:
   `frontend/tests/unit/sessionSummaryCard.test.tsx:105-132` (carryover case),
   `frontend/tests/unit/dashboardPage.test.tsx:225-248`, and
   `frontend/tests/session-manual-close.spec.ts:278`. Add a case asserting that
   “No open shift” and “Close & reconcile” never appear together.
8. Sync the docs listed at the end of §1 in the same change as the copy.

---

## 5. Terminology decisions

- **“Shift” is the user-facing status noun** (“No open shift”, “Open since …”,
  “Open shift from an earlier day”). **“Session” is the record/API noun** and
  is used in button text where the action creates or files a session
  (“Start Next Session”, “Close Session & Print Z-Report”). This matches the
  shipped UI and the API; do not invent a third word.
- **“Start shift” is the canonical start button** because it is the only
  start button that currently renders and the only one the passing tests
  assert. “Start Session” in the ticket and docs refers to the same concept.
- **“Close & reconcile” is the canonical navigation link**; the committing
  action keeps its longer, explicit label.
- “Carryover” is a condition, not a status label. The label says what is true
  for the operator (“Open shift from an earlier day”); the business day and age
  are shown as detail.
