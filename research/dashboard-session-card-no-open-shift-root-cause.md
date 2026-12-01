# Root cause — Dashboard Session card: "No open shift" vs "Close & reconcile" contradiction

Status: research / root-cause analysis (no production code changed)
Date: 2026-12-02
Scope: `t_a4be2890`

## 1. Decision served by this report

Why, when only a **carried-over** open session exists (opened on an earlier
business day, never auto-closed), the dashboard Session card renders the status
text **"No open shift"** at the exact same time as the **"Close & reconcile"**
call-to-action — while the Sales and Close screens both correctly treat that
same session as open (they never show the "Start your shift" prompt).

## 2. Bottom line (one paragraph)

The contradiction is **not** a stale fetch, a race, or a truthiness bug. It is
the collision of **two independent, never-reconciled derivations of "open"**
that come from **two different whose-day filters**:

- The Sales/Close gate (`RequireOpenSession.tsx`, `ClosePage.tsx`) consumes
  `GET /api/sessions/current/`, whose `current` view **falls back to the most
  recent open session from an earlier business day** (`carriedOver: true`).
  So a carried-over session is reported `open: true`, and the guarded screens
  render without the start-shift modal.
- The dashboard Session card consumes the **composite dashboard payload**
  (`/api/dashboard/` → `current_session_payload`), which only counts open
  sessions with `business_day == today` as `open`/`sessions`. A session opened
  on an *earlier* day goes into a **separate** array
  `previous_day_sessions` and leaves `open = false`.

The card component then computes `hasOpen = !!session.open && sessions.length > 0`
— which is `false` in the carryover-only case — and renders the literal heading
"No open shift" while, in the same card, rendering every `previous_day_sessions`
row with a "Close & reconcile" link. Two code paths (today-derived `open`
+ carryover-derived CTA list) are rendered side by side without any
reconciliation, so the card claims "no open shift" and offers to close an open
shift at once. The same underlying Session row is, in fact, open — which is
exactly why Sales and Close agree it is open and the dashboard disagrees.

## 3. Offending code paths (exact lines at HEAD)

### 3a. Backend — the two divergent "open" definitions

| Surface | File / lines | Behavior |
|---|---|---|
| Sales / Close gate | `backend/sessions/views.py:142-207` (`SessionViewSet.current`) | Lines **190-193**: if no open session with `business_day == today`, fall back to the newest open session with `business_day < today`; returns `open: true, carriedOver: true`. |
| Dashboard card | `backend/dashboard/services.py:463-520` (`current_session_payload`) | Line **503**: `sessions` = open sessions filtered to `business_day == day` (today only). Line **508**: `previous_day_sessions` = open sessions with `business_day__lt=day`. Line **512**: `'open': bool(sessions)` — **today-only truthiness**. |

The dashboard endpoint deliberately buckets a carried-over shift out of
`sessions` and into `previous_day_sessions` (contract §4.5), but **`open` is
derived only from the today-bucket**. When the only open shift is a carryover:
`open=false`, `sessions=[], previous_day_sessions=[carryover]`.

### 3b. Frontend — the card renders both derivations without reconciling them

File: `frontend/src/SessionSummaryCard.tsx`

- Line **138-141**:
  ```ts
  const sessions = session?.sessions ?? [];
  const previousDaySessions = session?.previous_day_sessions ?? [];
  const today = session?.business_day ?? '';
  const hasOpen = !!session?.open && sessions.length > 0;
  ```
  `hasOpen` is `false` whenever there is no **today-opened** session, even if a
  carryover exists.
- Lines **175-189**: when `!hasOpen`, the card renders `<h2 ...>No open shift</h2>`
  (line **181**). The subtitle (lines 183-185) *does* acknowledge the carryover
  ("Today's register is closed, but an earlier shift is still open. Close and
  reconcile it below."), but the **heading still literally says "No open shift"**.
- Lines **191-208**: independently, when `previousDaySessions.length > 0`, the
  card renders the "Unclosed shift from an earlier day" block and calls
  `previousDaySessionRow(...)` for each entry.
- Lines **88-93** (`previousDaySessionRow`): each carryover row renders a
  "Close & reconcile" `<a href={/close?session=...}>`. **This is the CTA that
  coexists with the "No open shift" heading** in the carryover-only state.

Net render condition for the contradiction:

```
session.open === false                    // backend: no session opened TODAY
  && session.sessions.length === 0        // backend: today bucket empty
  && session.previous_day_sessions.length > 0   // backend: a carryover IS open
Active assignment:
  → hasOpen = false  → heading "No open shift"        (SessionSummaryCard.tsx:181)
  → previousDaySessions.length > 0 → "Close & reconcile" link per row (line 92, ref 88-93)
```

## 4. Exact contradiction vs a correct ("open") render

| Piece of evidence | Value |
|---|---|
| The carried-over Session row | One `Session(status='open')` with `business_day = today - 1`, `register` = caller's accessible register. |
| `GET /api/sessions/current/` (Sales/Close) | `{open: true, sessionId:…, day: '…-1', carriedOver: true}` (sessions/views.py:190-206). |
| `GET /api/dashboard/` (dashboard card) | `{open: false, count: 0, sessions: [], session: {open: false}, previous_day_sessions: [carryover], previous_day_count: 1}` (services.py:501-519). |
| Card output | `<h2>No open shift</h2>` AND `Unclosed shift from an earlier day` block, each row a `Close & reconcile` `<a href="/close?session=<id>">`. |

The REST `current` endpoint's fallback makes Sales/Close treat the carryover as
open; the dashboard's `open` flag does not. That asymmetry is the whole story.

## 5. Minimal reproduction

Data state:
1. A `Register` with an empty `cashiers` M2M (v1 default, everyone-access) or
   listing the logged-in cashier.
2. One `Session(status=Session.STATUS_OPEN, cashier=<cashier>,
   register=<that register>, business_day=<today> - 1 day, starting_cash=<n>)`.
3. **No** open `Session` whose `business_day == today` on that register.

Steps:
1. Load `/` (Dashboard).   → Session card shows **"No open shift"** heading.
2. Navigate to `/sales`.   → Sales loads directly (no "Start your shift" modal);
   `RequireOpenSession` gets `open: true, carriedOver: true` and sets phase `ready`.
3. From the dashboard card, click the carryover row's **"Close & reconcile"**
   link → goes to `/close?session=<id>` and ClosePage resolves the carried-over
   session (explicit-session branch, ClosePage.tsx:198-207) and shows counts to close.
4. Observe the dashboard heading and the close CTA on the **same card** naming
   the **same session** — one says no shift, the other offers to close it.

Cheapest automated proof (no prod change needed):
- `backend/dashboard/tests.py` already asserts the carryover-only payload is
  `open:false` / `previous_day_sessions:[…]` (`test_previous_day_open_session_is_reported_separately`,
  lines 476-500) — this is the backend half of the contradiction, intentionally pinned.
- `frontend/tests/unit/sessionSummaryCard.test.tsx:105-131` already asserts that
  a payload with only `previous_day_sessions` renders **both** `No open shift`
  and a `Close & reconcile` link (`href=/close?session=11`). That test pins the
  contradictory render as the current behavior.

So the defect is **`[sourced]` by two existing tests that each pin one half of
the contradiction**. It is not "a thing that should never happen" sneaking past
tests — it is the current, asserted contract colliding with the Sales/Close
"carryover is open" contract.

## 6. Defect class

Per the task's checklist: **"two independent flags that are never reconciled"**,
compounded by **"a wrong filter"** (the dashboard's state derivation filters the
`open`/`sessions` truth on `business_day == today`, while the rest of the app's
session resolution includes carried-over sessions as open). Not stale/duplicate
fetch (DashboardPage fetches `/api/dashboard/` once + every 30s; Sales/Close
fetch `/api/sessions/current/` independently) and not a race (both requests are
single-shot and consistent within their own payloads).

## 7. Recommended fix

Align the card's concept of "open" with the Sales/Close concept (an open session
is open regardless of which business day it started), **or** stop claiming
"No open shift" when a closable open session exists. Two concrete options:

**Option A — frontend-only (smallest, directly removes the contradiction):**
In `SessionSummaryCard.tsx`, widen the "open" truth used for the heading so the
card never prints "No open shift" while it is about to render close CTAs. For
example replace line 141 with something like:
```ts
const hasOpen =
  (!!session?.open && sessions.length > 0) || previousDaySessions.length > 0;
```
and change the not-open branch (lines 175-189) so that when
`previousDaySessions.length > 0` the heading reads e.g. "Shift open from an
earlier day" (with the existing subtitle) instead of "No open shift". When there
is genuinely no open session at all (today or earlier), keep "No open shift —
open a register to start selling." Update
`frontend/tests/unit/sessionSummaryCard.test.tsx:105-131` accordingly.

**Option B — backend+frontend (most semantically consistent):** In
`backend/dashboard/services.py:current_session_payload`, treat carried-over open
sessions as "open" for the summary flag too, e.g. set
`'open': bool(sessions) or bool(previous_day_sessions)` (and keep `count`
today-only, or add a separate count so KPI meaning stays clear). Then make the
card's `hasOpen` honour `session.open` and render the carryover rows as an open
shift summary with its close link —  matching what `/api/sessions/current/`
already reports. This makes the dashboard and the Sales/Close gate agree at the
data layer.

**Prefer Option A** unless the team wants the dashboard data layer to formally
adopt the carryover-is-open semantics; Option A removes the visible flaw with no
API/contract change and can be released immediately.

## 8. Secondary copy inconsistencies (task item 4)

- Dashboard card heading "No open shift" (hardcoded, `SessionSummaryCard.tsx:181`)
  vs its own subtitle acknowledging an earlier shift — internally contradictory copy.
- `RequireOpenSession.tsx:287-292` modal copy: "There is no open session for
  today. … if an earlier shift is still open, close and reconcile it from the
  dashboard first." This invites the user to go to the dashboard, which then
  labels the situation "No open shift" — the modal and the card disagree about
  whether an open shift exists.
- `ClosePage.tsx:344-348` empty state: "There is no open session for today. If a
  shift from an earlier day is still open, the dashboard lists it under 'Unclosed
  shift from an earlier day'…" — accurate, but only reachable when Close has no
  resolved session.

All three share the "for today" qualifier; the dashboard heading is the only one
that drops the qualifier and reads as absolute.

## 9. Evidence grading

- `[sourced]` — dashboard backend split + `open = bool(sessions)`
  `backend/dashboard/services.py:501-519`; test pinning the carryover-only payload
  `backend/dashboard/tests.py:476-500`.
- `[sourced]` — `current` view carryover fallback `backend/sessions/views.py:190-206`;
  Sales/Close consumption `frontend/src/session.ts:36-38`, `RequireOpenSession.tsx:111-127`,
  `ClosePage.tsx:195-224`.
- `[sourced]` — card render logic `frontend/src/SessionSummaryCard.tsx:138-208`;
  test pinning the dual render `frontend/tests/unit/sessionSummaryCard.test.tsx:105-131`.
- `[sourced]` — DashboardPage single composite fetch `frontend/src/DashboardPage.tsx:51-80`
  (rules out stale/duplicate-fetch and race classes).
