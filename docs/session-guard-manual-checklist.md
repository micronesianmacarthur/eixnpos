# Manual test checklist — session guard & Start shift dialog

Automated coverage: `frontend/tests/session-guard.spec.ts` (7 tests).
Run against a clean backend (`GET /api/sessions/` empty unless noted).

## 1. No open session → dialog, no navigation
- [ ] Log in with no open session. Click **Sales**: the "Start your shift" dialog appears; the Sales screen never opens.
- [ ] Click **Sales Manager**: dialog appears, Sales Manager screen does not open.
- [ ] Click **Close**: dialog appears, Close screen does not open.
- [ ] While the dialog is open, the URL is the gated route but the underlying transaction screen is not rendered (no way to add products / record sales).
- [ ] On the Dashboard with no session, the Session card reads **No open shift** and offers **Start shift**; clicking it lands on Sales with the same dialog and no **Close & reconcile** link is shown.

## 2. Dismissing leaves the user blocked
- [ ] Open the dialog via Sales, press **Escape**: dialog closes, you return to the previous screen (Dashboard if direct), no session is created.
- [ ] Open the dialog via Sales, click the backdrop outside the dialog: same result, no session created.
- [ ] Open the dialog via Sales, click the **×** header button: same result.
- [ ] After any dismissal, clicking Sales again re-opens the dialog (still blocked) until a session starts.

## 3. Starting a session continues to the intended menu
- [ ] Click Sales, enter a valid amount (e.g. `25.00`), click **Start shift**: dialog closes and the Sales screen opens.
- [ ] Verify POST `/api/sessions/` body is `{"starting_cash": "25.00"}` (one request only).
- [ ] From the dashboard, click **Sales Manager** (no session), start a session: you land on Sales Manager, not Sales.
- [ ] Same for **Close**.

## 4. Already-open session navigates directly
- [ ] With a session open (or after starting one), click Sales / Sales Manager / Close: each opens immediately, no dialog, no extra POST to `/api/sessions/`.

## 5. Starting-cash validation
- [ ] Empty input: submitting shows "Enter a starting cash amount." and sends no request.
- [ ] Negative value (e.g. `-5`): submitting shows "Starting cash cannot be negative." and sends no request.
- [ ] Correct the value to a valid one and submit: the session starts.
- [ ] A value over $1,000.00 is rejected with "Starting cash cannot exceed $1,000.00." and sends no request.

## 6. Legacy alert removed
- [ ] With no open session, there is no path that shows the old browser alert (product click / "start new shift"); the transaction screens are simply unreachable.

## 7. Multi-day carryover (resume, no modal)

These are manual checks. Automated coverage for the carried-over case is not
yet in `session-guard.spec.ts`; do not treat section 1 as covering it.

- [ ] With a shift still open from an earlier business day, `GET /api/sessions/current/` (no `day`) returns `open: true`, `carriedOver: true`, and the day the shift started.
- [ ] Opening Sales / Sales Manager / Close resumes that shift directly: no **Start your shift** dialog and no POST to `/api/sessions/`.
- [ ] A sale made on the later day is linked to the carried shift (check the sale's `session`), not left as `session=NULL`.
- [ ] `POST /api/sessions/` while the carried shift is open returns `409` naming the earlier business day; no second session is created.
- [ ] After the carried shift is closed, a new session starts normally with the current business day.
- [ ] With an explicit `?day=<today>` while only an earlier-day shift is open, `current/` returns `open: false` (strict day lookup, no carryover).
- [ ] The dashboard's **Open shift from an earlier day** notice is read-only: viewing it leaves `status`, `closed_at`, and `closed_by` unchanged.
- [ ] With only a carried-over shift open, the dashboard Session card reads **Open shift from an earlier day** and shows **Close & reconcile** — it never reads **No open shift**, and no **Start shift** action is offered.

## Notes
- Backend remains authoritative: even if the guard fails open (API error), mutating endpoints must still reject sales without an open session.
- If `GET /api/sessions/` errors, the guard fails open (modal not forced) — verify sales still work and note it.
