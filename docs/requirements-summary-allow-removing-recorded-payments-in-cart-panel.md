# Requirements Summary — Allow Removing Recorded Payments in Cart Panel

**Decision (one line).** Each row of **Recorded payments** in the cart panel gains a one-click remove control (×): Cashier, Manager, and Admin can click it on any open sale to remove a recorded payment; the backend soft-voids the row (audit preserved), recalculates remaining balance and change from live tenders, and refuses removal after the sale is completed. No whole-sale void/rebuild is needed for an accidentally recorded or wrong payment method.

**Task:** t_3a875674 — T22: Requirements Summary: Allow Removing Recorded Payments in Cart Panel (parent of t_7724719a, t_ee3662d1, t_8ab2e003, t_3d30e87f).

**Status:** implemented on sibling branches (`wt/t_7724719a` @ e6af283; remediation on `wt/t_90410a00` @ 84e377b), QE seam tests on `wt/t_ee3662d1` @ f371b8e, round-2 re-review **APPROVED** on `wt/t_90410a00` @ 84e377b, store-staff runbook + Unreleased CHANGELOG entry + README link on `wt/t_3d30e87f` @ 5f13ce9. **No production code was changed by this summarising task.**

**Baseline:** `integration/pos-v1` (`aaf8a689ff211ea61275ecb57b2ac20991f743c3`) + the implementation, remediation, QE-tests, and docs branches, all pushed.

**Grades.** `[sourced]` = observed in the repo at the baseline; `[inferred]` = reasoned consequence of the code; `[assumed]` = a decision this summary makes for the owner.

---

## 1. Grounding facts (verified against baseline)

- **The control.** The remove button is the × glyph inside a `.recorded-payment-remove` button with `aria-label="Remove <method> payment of <amount>"` and `title="Remove payment"`; each row shows the method (Cash/Card/Invoice), the amount, and (cash) the tendered/change; the control is disabled while the sale is not open or a removal is in flight (`disabled={busy || paySaving || removingPaymentId !== null}`). `[sourced]` (frontend/src/SalesPage.tsx)
- **The API.** `DELETE /api/sales/<id>/payments/<payment_id>/` on `SalesViewSet`. The row is soft-voided (reusing `voided`/`voided_at`), the cleared invoice receivable is reversed through `LedgerService` as a correction debit and refused with no write when it would go negative, a completed sale is refused (400, row unchanged), and the refreshed sale is returned so the cart recomputes recorded total, remaining balance and change. `[sourced]` (backend/sales/views.py, services.py, cash.py, summary.py, receipt.py)
- **Change consistency.** `recompute_change_due(sale)` (added in the remediation) re-derives every live cash row's stored `change_due` from live tenders (cash = total − live non-cash, recording order; voided rows ignored) and is called after single/split tender recording, inside void_payment, and in the backcompat complete path; the receipt prints the corrected `$0.00` lines. `[sourced]` (backend/sales/services.py, views.py)
- **Idempotent retry.** set_payment dedupe ignores voided rows; a retry under a removed row's idempotency key retires that key to `voided-<id>-<uuid>` inside the atomic, records a fresh tender under the original key (201), and a further retry replays the fresh row (200). Cross-sale reuse of a voided key still 409s. `[sourced]`
- **Roles.** Cashier, Manager, Admin remove (200). Non-POS authenticated users → 403; anonymous → 401/403. `[sourced]` (backend tests + round-1 review probes)
- **Exclusions.** Removed tenders are excluded from completion coverage, change due, receipts, cash-up, and method summaries; change due is derived from live tenders, so it cannot go stale. `[sourced]`
- **Tests.** Backend `manage.py test sales` 118 OK (impl + QE); frontend `npx vitest run` 403 passed / 31 files; `tsc` clean. `[sourced]`
- **Docs.** Runbook `docs/runbooks/remove-recorded-payment-runbook.md`, Unreleased CHANGELOG entry, README link. `[sourced]`

## 2. Implementation track (delivered by the child tasks)

**Backend — implementation (t_7724719a @ e6af283).**
- Soft-void (reusing voided/voided_at) rather than delete, preserving the audit trail.
- Invoice receivable reversal goes through `LedgerService` as a correction debit and is refused rather than auto-approved when it would go negative.
- Completion change due recomputed from live tenders instead of stale per-payment snapshots.
- No confirm dialog; one-click removal with in-flight disable state and an accessible label.

**Backend — remediation (t_90410a00 @ 84e377b, coder).**
- `recompute_change_due(sale)`: re-derives every live cash row's persisted `change_due` from live tenders (cash = total − live non-cash, recording order; voided rows ignored); called after single/split tender creation, inside `void_payment`, and in the backcompat complete path.
- `set_payment` dedupe ignores voided rows; the voided key is retired to `voided-<id>-<uuid>` inside the atomic so a retry records a fresh tender under the original key (201) and replays it (200).
- Receipt text corrected: after remove-then-re-tender two `Change: $0.00` lines; after remove-all-then-complete one `Change: $0.00` line. Round-1 blockers re-verified by execution on 84e377b: stored change 0.00 on both live rows, receipt `$0.00` everywhere, response `change_due: 0`.

**Frontend — implementation (t_7724719a @ e6af283).**
- × control on every recorded-payment row; row removed from the DOM on success; remaining balance and change recompute from `livePayments(sale)`; `canRemovePayments` gates on `sale.status === 'open'`; the control is only offered to the three POS roles at the backend (403 for non-POS).

**Tests — QE seam (t_ee3662d1 @ f371b8e).**
- Backend 5 tests (split-component removal with coverage recheck, receipt omits removed tender, session method summary excludes it, zero-live-tender completion takes backcompat full cash, cross-cashier removal pin) + frontend 2 tests (removal disabled in flight; no control on a non-open sale).
- Red at base `aaf8a68` (backend 3 failures + 2 errors; frontend 1 failed), green on the tip: sales 115 OK (union 118), vitest 403/31 files, tsc clean.

**Review — t_8ab2e003.**
- Round 1: two money-blocking defects (stale stored change/receipt; backcompat complete) + one idempotency defect — all reproduced by execution, all remediated.
- Round 2: APPROVED on `wt/t_90410a00 @ 84e377b`; prior findings re-verified by execution; union suites green. Live browser DELETE round-trip (CSRF/session) and Playwright rerun out of scope.

**Docs — t_3d30e87f @ 5f13ce9.**
- Store-staff runbook + Unreleased CHANGELOG entry + README link; committed and pushed; links resolve on disk.

## 3. Consolidated outcome

**R1 — Cashier, Manager, and Admin can remove any recorded payment on an open sale.** One-click × on every recorded-payment row; the row is soft-voided and the refresh returns 200 with the updated sale.

**R2 — Removal is only valid before completion.** Removal of a completed sale returns 400 with the row unchanged; the UI gates the control on `sale.status === 'open'`.

**R3 — Totals never go stale or negative.** Remaining balance and change are re-derived from live tenders immediately after each removal; change due is computed from live tenders, so a removed payment cannot leave an over/under-stated change.

**R4 — Audit preserved.** The row is soft-voided (voided/voided_at); no data is deleted; invoice receivable reversal is a refused correction debit when it would go negative.

**R5 — Downstream artefacts follow the removal.** Completion coverage, receipts, cash-up, and method summaries exclude removed tenders; receipts print the corrected $0.00 change lines.

**R6 — Retry is safe.** A retry under a removed row's idempotency key records a fresh tender (201) then replays it (200); cross-sale key reuse still 409s.

**R7 — Docs published.** Runbook, CHANGELOG entry, README link.

## 4. Acceptance criteria

- **AC-1.** Cashier/Manager/Admin see and can use the × on every recorded-payment row of an open sale (200 on the DELETE, row soft-voided).
- **AC-2.** After a removal, recorded total, remaining balance, and change due are recomputed from the live tenders (verified: $20 → remove $10 → tender $5 → stored change_due 0.00, receipt prints two `Change: $0.00`, response `change_due: 0`).
- **AC-3.** Removal of a completed sale is refused with 400 and the row is unchanged.
- **AC-4.** Non-POS authenticated users receive 403; anonymous users 401/403 (backend).
- **AC-5.** An invoice receivable reversal that would go negative is refused with no write.
- **AC-6.** Retry under a removed row's idempotency key records a fresh tender (201) then replays it (200); cross-sale reuse of a voided key returns 409.
- **AC-7.** Union suites green on the tip (backend `manage.py test sales` 118 OK; frontend vitest 403/31 files; tsc clean); the new tests fail at base `aaf8a68`.
- **AC-8.** Runbook, CHANGELOG entry, and README link are published and resolve.

## 5. Files referenced

- `backend/sales/views.py` — `SalesViewSet` (`remove_payment`, `recompute_change_due`), `_record_complete_cash_payment`, set_payment dedupe.
- `backend/sales/services.py` — `recompute_change_due`, `LedgerService` invoice reversal.
- `backend/sales/cash.py`, `backend/sales/summary.py`, `backend/sales/receipt.py` — derived totals, coverage, receipt text.
- `frontend/src/SalesPage.tsx` / `frontend/src/SalesPage.css` — × control, row rendering, in-flight disable, aria-label.
- `backend/sales/test_payment_removal.py` — implementation tests (13 at e6af283, +3 in the remediation).
- `backend/sales/test_payment_removal_qe.py` — QE seam tests (5).
- `frontend/tests/unit/salesPageRemovePayment.test.tsx` + `frontend/tests/unit/salesPageRemovePaymentQe.test.tsx` — UI tests.
- `docs/runbooks/remove-recorded-payment-runbook.md`, `CHANGELOG.md`, `README.md`.

## 6. Outstanding decisions for the owner (non-blocking, documented per review #309)

1. **Cross-cashier removal scope.** The shipped policy lets any cashier remove payments on any open/pending sale (the viewset queryset admits all open sales to every cashier). Confirm whether removal should be scoped to the sale's owner; current behaviour is pinned in QE tests. `[assumed]`
2. **Remove-all-then-Complete auto-cash.** Completing with zero live tenders takes the pre-existing backcompat path and records the full total as one cash payment, now reachable from the cart. Consider an explicit re-tender/confirmation guard. `[assumed]`
3. **UI role gating.** `canRemovePayments` gates only on open status; `/sales` has no role guard, so non-POS authenticated users see the button and get a backend 403. Backend authorization is correct; align UI gating for UX. `[assumed]`
4. **`Payment.voided_by` audit field.** Absent (operator recorded only on the ledger reversal). Follow-up, not in this task. `[assumed]`

## 7. Scope (explicitly NOT built)

- Live Django DELETE round-trip (CSRF/session) — out of scope for every child.
- Playwright rerun after remediation (no frontend code changed).
- Pre-existing `pytest tests/sales` red at base and tip (identical failures — not a regression).
- Any change to the completed sale's payments after completion (locked).
