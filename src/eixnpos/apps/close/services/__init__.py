"""The close register's service layer: the attempt's three steps and the commit (spec §2-§4).

`docs/spec/close.md` §2 fixes expected cash as a composition of two owner functions, §3 fixes
the three steps and what each may reveal, and §4 fixes the commit transaction. This module is
where all three live; a view checks the caller is signed in and shapes a response, and never
decides what is blind, how a removal totals, or in which order a close is written. §5's PDF
lives beside it in `report.py`, and reads the close record alone; §6's backup runs, the verified
export and the download live in `backups.py`.

Three rules from the conventions shape the code:

- **The blind count is absolute.** Steps 1 and 2 answer with the attempt's own numbers — counted,
  removed, kept, the float to keep — and never with expected cash, the difference or anything
  that hints at either (PRD §2, §UI "The blind count is absolute"). The expected figure appears
  for the first time in `summary()`, which is step 3 (PRD §4.1).
- **No other app's models are imported, here or after importing this module.** `sales` and
  `customers` are reached only through their named owner functions, imported *inside* the
  functions that call them (README §2.1, close spec §7 "Coupling"). The session arrives as
  `sales.services.SessionDTO` — an id, a reference, an opener, an opening float and a state —
  and nothing here needs more of the row than that.
- **One transaction posts a session.** The lock, the expected recomputation, the immutable
  record and its lines, the post, the `session_posted` event and the deletion of the attempt all
  commit or roll back together (spec §4, decision K2; PRD §Data "the close record and the
  session's posted_at/posted_by must be written in the same transaction").

Expected cash is `opening float + cash tendered - cash refunded + cash payments received`
(PRD §4.1), where the two cash figures are the drawer view `sales` owns — every cash tender in
the session net of its change, and every cash refund it paid out — and the payments figure is
the customers app's aggregate over the session's `[opened_at, now)` window (spec §2). The
takings-by-method table is a different view (`session_totals`) and is informational for every
method except cash (PRD §4.1, §Non-goals).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Max, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from eixnpos.core import idempotency
from eixnpos.core.errors import BusinessRule
from eixnpos.core.events import session_posted
from eixnpos.core.idempotency import guard as idempotency_guard
from eixnpos.core.money import quantize_money, quantize_quantity

from .. import errors
from ..models import (
    CloseAttempt,
    CloseAuditEntry,
    CloseRecord,
    CloseRecordLine,
    CloseStep,
    Denomination,
    Direction,
)
from . import backups, ledger, report, restore

#: The submission scope of a commit, `<app>.<operation>` (README §6).
COMMIT_SCOPE = "close.commit"

#: The App Settings editor's two writes: it relays these functions, so the scopes sit beside the
#: table they change (app-settings spec §5).
DENOMINATION_CREATE_SCOPE = "close.denomination_create"
DENOMINATION_RETIRE_SCOPE = "close.denomination_retire"

#: The JSON key step 2's removal map lives under; the counted map is the payload's own keys
#: (decision K1, `CloseAttempt.payload` help text).
REMOVED_KEY = "removed"

#: An attempt untouched for this long is discarded on the next read (PRD §8, spec §3).
STALE_AFTER = timedelta(hours=24)

#: The method the drawer reconciles; every other method is informational (PRD §4.1, §Non-goals).
#: Spelled as the value of `sales.TenderMethod.CASH`, which is data this DTO talks about, not a
#: sales model close may import (close spec §7 "Coupling").
CASH_METHOD = "CASH"

#: The largest amount `DECIMAL(12,2)` holds; a keep float above it cannot be stored.
MONEY_MAX = Decimal("9999999999.99")

#: Zero at the money boundary, so a sum over no rows is still a 2dp `Decimal`.
ZERO = Decimal("0.00")


# ------------------------------------------------------------------------------------ read shapes


@dataclass(frozen=True, slots=True)
class RemovalProposalLine:
    """One denomination of the largest-first removal proposal (PRD §3).

    The proposal is a suggestion the operator may change line by line; `qty` is what this line
    would remove to help reach the target, never a validation of what was entered.
    """

    denomination_id: int
    label: str
    kind: str
    value: Decimal
    qty: int
    amount: Decimal


@dataclass(frozen=True, slots=True)
class AttemptView:
    """The attempt as steps 1 and 2 render it — blind by construction (PRD §2, §UI).

    There is no expected figure, difference or direction on this shape, and there must never be:
    the fields exist because the screen needs them, and a hint is as forbidden as the figure.
    `started_by`/`started_at` are how a second user is told whose attempt they are looking at
    (PRD §8); `started_by_another_user` saves the client comparing ids only if it wants to.
    `keep_float` is the stored one from step 2, else the session's opening float — the prefill
    PRD §3 asks for — and `proposal` is the largest-first breakdown for it.
    """

    session_id: int
    session_reference: str | None
    step: int
    recounts: int
    started_by_id: int
    started_by: str
    started_at: datetime
    started_by_another_user: bool
    opening_float: Decimal
    counted: dict[int, int]
    counted_total: Decimal
    keep_float: Decimal
    removed: dict[int, int]
    removed_total: Decimal
    kept_total: Decimal
    removal_target: Decimal
    proposal: tuple[RemovalProposalLine, ...]


@dataclass(frozen=True, slots=True)
class ExpectedCash:
    """The cash walk's components and its answer, at one instant (spec §2, PRD §4.1).

    `payments_count` is the number of on-account payments inside the window — the customers
    function reports it beside the total and the summary displays it, so the figure can be
    checked against the ledger. `as_of` is the instant the payments window closed; the summary
    and the commit both display/store it rather than re-deriving "now".
    """

    opening_float: Decimal
    cash_tendered: Decimal
    cash_refunded: Decimal
    payments_received: Decimal
    payments_count: int
    expected: Decimal
    as_of: datetime


@dataclass(frozen=True, slots=True)
class MethodTakingsRow:
    """One method's takings in the summary (PRD §4.1).

    `informational` is true for every method but cash: card, cheque and on-account are shown and
    never compared with the drawer (PRD §Non-goals). The row is the sales app's `session_totals`
    view, which excludes a voided sale and subtracts a return's refund by method.
    """

    method: str
    tendered: Decimal
    refunded: Decimal
    net: Decimal
    count: int
    informational: bool


@dataclass(frozen=True, slots=True)
class DenominationLine:
    """One row of the summary's denomination table: counted, removed and kept (PRD §4.1)."""

    denomination_id: int
    label: str
    kind: str
    value: Decimal
    counted_qty: int
    removed_qty: int
    kept_qty: int
    counted_amount: Decimal
    removed_amount: Decimal
    kept_amount: Decimal


@dataclass(frozen=True, slots=True)
class SummaryView:
    """Step 3: the cash walk, takings by method and the denomination table (PRD §4.1).

    The expected figure appears here for the first time; the counted total is carried through
    unadjusted, and `difference` is `counted - expected` with its direction restated, so a client
    that only renders one of them cannot show the other's opposite (PRD §10).
    """

    session_id: int
    session_reference: str | None
    opened_at: datetime
    opened_by: str
    step: int
    recounts: int
    opening_float: Decimal
    cash_tendered: Decimal
    cash_refunded: Decimal
    payments_received: Decimal
    payments_count: int
    expected_cash: Decimal
    counted_total: Decimal
    difference: Decimal
    direction: str
    takings: tuple[MethodTakingsRow, ...]
    denominations: tuple[DenominationLine, ...]
    as_of: datetime


# ---------------------------------------------------------------------------- the denomination set


def denomination_set() -> list[dict[str, Any]]:
    """Every denomination row the App Settings editor renders (PRD §7, spec §5).

    The read half of the editor that App Settings hosts: this app owns the table, so the relay
    `app_settings.denominations` makes cannot disagree with the sheet the count screen draws.
    Active rows come first, each kind in sheet order, and a retired row stays listed so history
    keeps resolving. `value` is a `Decimal` at the money boundary; the serializer emits the 2dp
    string (spec/README §3).
    """
    return [
        _denomination_row(row)
        for row in Denomination.objects.order_by("-is_active", "display_order", "pk")
    ]


def _denomination_row(row: Denomination) -> dict[str, Any]:
    """One row as the editor and the count sheet read it, money quantized at the boundary."""
    return {
        "id": row.pk,
        "value": quantize_money(row.value),
        "label": row.label,
        "kind": row.kind,
        "display_order": row.display_order,
        "is_active": row.is_active,
        "version": row.version,
    }


@dataclass(frozen=True, slots=True)
class DenominationWrite:
    """What one editor write produced, and whether it did anything (app-settings spec §5).

    `row` is the API payload. `replayed` says the idempotency key already produced this row, so
    the caller must not audit it a second time; `changed` is false when a retire found the row
    already retired. Both are the relay's signals, not fields of the denomination.
    """

    row: dict[str, Any]
    replayed: bool = False
    changed: bool = True


def create_denomination(
    value: Decimal,
    label: str,
    kind: str,
    *,
    actor: Any = None,
    reason: str | None = None,
    idempotency_key: str | None = None,
) -> DenominationWrite:
    """Insert one row after the last of its kind (PRD §7; app-settings spec §5).

    The editor's write half: App Settings validates the payload and writes the audit row, this
    function owns the table. `display_order` follows the last row of the same kind, so a new coin
    stays among the coins — the seed's 60/110 gap is the room the migration left for exactly
    that. `(value, kind)` is the table's identity, so a pair that already exists, active or
    retired, is refused with the field error the form renders.

    `reason` is not stored here — the caller's audit row carries it — but it is part of the
    submission's identity, so a key reused with a different reason is the 409 the caller expects
    (README §6).
    """
    if idempotency_key is None:
        return DenominationWrite(row=_denomination_row(_create_denomination(value, label, kind)))

    proof = idempotency.fingerprint(
        actor=actor,
        payload={"value": str(value), "label": label, "kind": kind, "reason": reason},
    )
    with idempotency_guard(DENOMINATION_CREATE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return DenominationWrite(
                row=_denomination_row(claim.result(Denomination)), replayed=True
            )
        row = _create_denomination(value, label, kind)
        claim.complete(row)
    return DenominationWrite(row=_denomination_row(row))


def retire_denomination(
    denomination_id: int,
    *,
    actor: Any = None,
    reason: str | None = None,
    idempotency_key: str | None = None,
) -> DenominationWrite:
    """Deactivate one row; never delete it (PRD §7, criterion 15).

    A retired row is not offered on a new count (`ledger.sheet` filters `is_active`) but stays
    readable, so every historical close keeps resolving. Retiring an already-retired row is a
    no-op, not an error: the state the caller asked for is the state that holds.

    As with an add, `reason` is the caller's audit text and part of the submission identity, not
    a column here.
    """
    if idempotency_key is None:
        row, changed = _retire_denomination(denomination_id)
        return DenominationWrite(row=_denomination_row(row), changed=changed)

    proof = idempotency.fingerprint(actor=actor, payload={"id": denomination_id, "reason": reason})
    with idempotency_guard(DENOMINATION_RETIRE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return DenominationWrite(
                row=_denomination_row(claim.result(Denomination)), replayed=True, changed=False
            )
        row, changed = _retire_denomination(denomination_id)
        claim.complete(row)
    return DenominationWrite(row=_denomination_row(row), changed=changed)


def _create_denomination(value: Decimal, label: str, kind: str) -> Denomination:
    """Insert the row under a lock on its kind, so two adds cannot take one display slot."""
    with transaction.atomic():
        orders = list(
            Denomination.objects.select_for_update()
            .filter(kind=kind)
            .values_list("display_order", flat=True)
        )
        display_order = (max(orders) if orders else 0) + 1
        try:
            with transaction.atomic():
                return Denomination.objects.create(
                    value=value,
                    label=label,
                    kind=kind,
                    display_order=display_order,
                )
        except IntegrityError:
            raise ValidationError(
                {"value": ["A denomination with this value and kind already exists."]}
            ) from None


def _retire_denomination(denomination_id: int) -> tuple[Denomination, bool]:
    """Flip `is_active` under the row lock; `(row, changed)` so the caller audits once."""
    with transaction.atomic():
        row = Denomination.objects.select_for_update().filter(pk=denomination_id).first()
        if row is None:
            raise NotFound("That denomination does not exist.")
        if not row.is_active:
            return row, False
        row.is_active = False
        row.save(update_fields=["is_active"])
        return row, True


# -------------------------------------------------------------------------------------- attempt


def start_or_resume(session: Any, actor: Any) -> AttemptView:
    """Open the register's attempt for a session, or resume the one already saved (PRD §8).

    One attempt exists per session. A row untouched for 24 hours is discarded here — lazily, on
    the next read, because nothing schedules work for a draft (PRD §8, spec §3) — and a fresh one
    starts under the caller's name. The session row is locked through Sales' owner function, so
    the attempt cannot be started on a session a concurrent commit is posting, and the refusal is
    the documented `409 session_posted` for either case.

    The audit row for "close started" is written when the attempt is created, not when it is
    resumed: resuming is a read and must not keep inventing history.
    """
    now = timezone.now()
    with transaction.atomic():
        _lock_open_session(session)
        attempt = _attempt_for_update(session, actor, now=now)
    return _attempt_view(attempt, session, actor)


def save_count(session: Any, actor: Any, counted: Any) -> AttemptView:
    """Step 1: persist the counted quantities and answer the counted total — and nothing else.

    Quantities are whole numbers `>= 0`; a blank field is zero and a zero total is a valid,
    checkable fact (PRD §2). The response is blind: it carries the attempt's own numbers, never
    expected cash or a difference (PRD §2, §UI). The step stays 1 — moving forward is step 2's
    job, and a count saved on top of a saved removal would leave a breakdown that no longer adds
    up, so that is physically refused with `409 recount_required` (PRD §4.3).

    The denominations are validated against the configured set, not against `is_active`: a stale
    tab may still hold a row that was deactivated while the drawer is being counted, and losing
    its cash silently would be worse than accepting a row the sheet no longer offers (PRD §7).
    """
    quantities = _clean_quantities(counted, "counted")
    now = timezone.now()
    with transaction.atomic():
        _lock_open_session(session)
        attempt = _attempt_for_update(session, actor, now=now)
        if attempt.step > CloseStep.COUNT:
            raise errors.recount_required()
        _assert_denominations_exist(quantities, "counted")
        payload = _payload(quantities, _stored_removed(attempt.payload))
        attempt.payload = payload
        attempt.save(update_fields=["payload", "updated_at"])
    return _attempt_view(attempt, session, actor)


def save_removal(
    session: Any,
    actor: Any,
    keep_float: Any,
    removed: Any,
) -> AttemptView:
    """Step 2: persist the float to keep and the breakdown leaving the drawer (PRD §3, spec §3).

    `keep_float` is prefilled from the opening float and editable; the removal must total
    `counted - keep_float`, no line may remove more than was counted, and the kept float may not
    exceed the drawer. Each refusal is PRD §3's own sentence with a stable code (close/errors).
    The step moves forward to 2 (or stays at 3 if the operator came back to adjust the
    breakdown); it never moves back — Recount is the documented way to step 1 (PRD §4.3).
    """
    cleaned_keep = _clean_money(keep_float, "keep_float", "Enter the amount of cash to keep.")
    quantities = _clean_quantities(removed, "removed")
    now = timezone.now()
    with transaction.atomic():
        _lock_open_session(session)
        attempt = _attempt_for_update(session, actor, now=now)
        counted = _stored_counts(attempt.payload)
        _assert_denominations_exist(quantities, "removed")
        rows = _rows(counted.keys() | quantities.keys())
        counted_total = _total(counted, rows)
        if cleaned_keep > counted_total:
            raise errors.keep_exceeds_count(counted_total, cleaned_keep)
        for denomination_id, quantity in quantities.items():
            if quantity > counted.get(denomination_id, 0):
                raise errors.removal_exceeds_count(
                    rows[denomination_id], counted.get(denomination_id, 0), quantity
                )
        target = quantize_money(counted_total - cleaned_keep)
        removed_total = _total(quantities, rows)
        if removed_total != target:
            raise errors.removal_mismatch(target, quantize_money(target - removed_total))
        attempt.payload = _payload(counted, quantities)
        attempt.keep_float = cleaned_keep
        attempt.step = max(attempt.step, CloseStep.REMOVE)
        attempt.save(update_fields=["payload", "keep_float", "step", "updated_at"])
    return _attempt_view(attempt, session, actor)


def recount(session: Any, actor: Any) -> AttemptView:
    """Return the attempt to step 1, preserving every quantity, and count the recount (PRD §4.3).

    This is the only step that moves backwards, and it changes exactly two things: `step` becomes
    1 and `recounts` increments. The counted quantities stay so the operator starts from what was
    entered; the stored removal stays in the payload untouched but is not shown until step 2 is
    saved again, because it was measured against the previous count. The recount count lands on
    the record and the report (PRD §5).
    """
    now = timezone.now()
    with transaction.atomic():
        _lock_open_session(session)
        attempt = _attempt_for_update(session, actor, now=now)
        attempt.step = CloseStep.COUNT
        attempt.recounts += 1
        attempt.save(update_fields=["step", "recounts", "updated_at"])
    return _attempt_view(attempt, session, actor)


def discard(session: Any, actor: Any) -> None:
    """Delete the attempt — the explicit discard of PRD §8; the session stays `OPEN` and sellable.

    A session with no attempt has nothing to discard, so that is a `404`, not a silent success:
    the confirmation the client showed said an attempt existed. The deletion is audited because
    the PRD's data requirements make close discarded audited, and the audit row names who let go
    of the work.
    """
    now = timezone.now()
    with transaction.atomic():
        _lock_open_session(session)
        attempt = _locked_attempt(session, actor, now=now)
        if attempt is None:
            raise errors.attempt_not_found()
        attempt.delete()
        _write_audit(actor, "discarded", _session_id(session))


def proposal_for(session: Any, keep_float: Any = None) -> tuple[RemovalProposalLine, ...]:
    """The largest-denomination-first breakdown reaching `counted - keep_float` (PRD §3).

    Read-only, so the step-2 screen can re-propose while the operator edits the kept float
    without writing a draft it may abandon. `keep_float` defaults to the attempt's stored float,
    then to the session's opening float — the same prefill the attempt view shows.
    """
    attempt = _attempt(session)
    counted = _stored_counts(attempt.payload)
    rows = _rows(counted.keys())
    keep = (
        _clean_money(keep_float, "keep_float", "Enter the amount of cash to keep.")
        if keep_float is not None
        else _effective_keep(attempt, session)
    )
    return _proposal(counted, rows, keep)


# ------------------------------------------------------------------------------------- summary


def expected_cash(session: Any, now: Any = None) -> ExpectedCash:
    """What the drawer should hold, composed from the owner functions and nothing else (spec §2).

    `opening float + cash tendered - cash refunded + cash payments received`, each 2dp. Tendered
    and refunded are the drawer view Sales owns (`cash_flow_in_session`): every cash tender in
    the session net of its change, every cash refund a void or return paid out, so a void nets to
    zero instead of reading short by its own value. Payments are the customers app's aggregate
    over `[opened_at, now)` — half-open, so two adjacent sessions cannot both claim the closing
    instant (README §4). Called inside the commit transaction so a sale completing mid-count is
    either included or waits (decision K2).
    """
    from eixnpos.apps.customers import services as customers_services
    from eixnpos.apps.sales import services as sales_services

    as_of = now or timezone.now()
    flow = sales_services.reporting.cash_flow_in_session(_session_id(session))
    payments = customers_services.cash_payments_in_session(session.opened_at, as_of)
    opening = quantize_money(session.opening_float)
    expected = quantize_money(opening + flow["tendered"] - flow["refunded"] + payments.total)
    return ExpectedCash(
        opening_float=opening,
        cash_tendered=quantize_money(flow["tendered"]),
        cash_refunded=quantize_money(flow["refunded"]),
        payments_received=quantize_money(payments.total),
        payments_count=payments.count,
        expected=expected,
        as_of=as_of,
    )


def summary(session: Any, now: Any = None) -> SummaryView:
    """Step 3: the reconciliation summary — the first place expected cash appears (PRD §4.1).

    One request computes each live figure exactly once: expected cash (the two owner functions)
    and the takings view (`session_totals`) are read here and nowhere again on the way out. The
    summary needs step 2 saved, because until then there is no kept float and no removal to show;
    asking earlier is `409 step_not_reached`, not a summary with invented zeros (PRD §UI "no
    skipping").

    The counted total is carried through unadjusted and the difference is `counted - expected`;
    the direction is stored on the record and shown here with the amount (PRD §4.1, §10).
    """
    from eixnpos.apps.sales import services as sales_services

    attempt = _attempt(session)
    if attempt.step < CloseStep.REMOVE:
        raise errors.step_not_reached()
    counted = _stored_counts(attempt.payload)
    removed = _stored_removed(attempt.payload)
    rows = _rows(counted.keys() | removed.keys())
    counted_total = _total(counted, rows)
    parts = expected_cash(session, now)
    difference = quantize_money(counted_total - parts.expected)
    totals = sales_services.reporting.session_totals(_session_id(session))
    return SummaryView(
        session_id=_session_id(session),
        session_reference=errors.session_reference(session),
        opened_at=session.opened_at,
        opened_by=session.opened_by,
        step=attempt.step,
        recounts=attempt.recounts,
        opening_float=parts.opening_float,
        cash_tendered=parts.cash_tendered,
        cash_refunded=parts.cash_refunded,
        payments_received=parts.payments_received,
        payments_count=parts.payments_count,
        expected_cash=parts.expected,
        counted_total=counted_total,
        difference=difference,
        direction=_direction(difference),
        takings=tuple(
            MethodTakingsRow(
                method=method,
                tendered=row.tendered,
                refunded=row.refunded,
                net=row.net,
                count=row.count,
                informational=method != CASH_METHOD,
            )
            for method, row in totals.takings.items()
        ),
        denominations=tuple(
            DenominationLine(
                denomination_id=row.pk,
                label=row.label,
                kind=row.kind,
                value=row.value,
                counted_qty=counted.get(row.pk, 0),
                removed_qty=removed.get(row.pk, 0),
                kept_qty=counted.get(row.pk, 0) - removed.get(row.pk, 0),
                counted_amount=quantize_money(row.value * counted.get(row.pk, 0)),
                removed_amount=quantize_money(row.value * removed.get(row.pk, 0)),
                kept_amount=quantize_money(
                    row.value * (counted.get(row.pk, 0) - removed.get(row.pk, 0))
                ),
            )
            for row in rows.values()
        ),
        as_of=parts.as_of,
    )


# -------------------------------------------------------------------------------------- commit


def commit(
    session: Any,
    actor: Any,
    reason: Any = None,
    idempotency_key: str | None = None,
) -> CloseRecord:
    """Post the session: the close record, the post, the freeze hook and the attempt, one commit.

    Spec §4's order is the whole function: lock the session through Sales' owner function; reload
    the attempt under its own lock and recompute its totals from the stored quantities; recompute
    expected cash **here**, inside the transaction (decision K2); derive the signed difference
    and its direction; require a reason for a non-zero difference; insert the immutable record
    and its denomination lines (labels, values and the set's maximum version snapshotted); move
    the session to `POSTED`; emit `core.events.session_posted` with the posted row so
    `app_settings` freezes localisation in this same transaction; delete the attempt; audit the
    commit and return the record. The takings-by-method table is snapshotted with the rest —
    the report prints it from the record and never re-runs the aggregate (PRD §5, decision K3) —
    and so is the session's cost of goods sold and its ADR 0037 block: `session_cogs` answers
    the record's `cogs` (the sum of the rounded category figures, decision K13) and
    `session_breakdown` answers the activity counts, the sales tax included, the discounts
    extended and the per-category rows, frozen as money-2dp and units-3dp strings in the read's
    order (spec §4 step 5), so the report's activity strip, costs section and category page all
    come from the record alone.

    Anything raising after the record insert rolls the whole thing back — the session stays
    `OPEN`, no record exists and the attempt is intact — because every write shares one
    transaction. The counted total is never adjusted towards the expected figure (PRD §10); a
    difference is accepted with a reason, recorded, and reported.

    `idempotency_key` claims the `close.commit` scope: a replay returns the record the first
    submission wrote rather than refusing the session it already posted, and a key reused with a
    different body is the kernel's `409` (README §6).
    """
    cleaned_reason = _normalise_reason(reason)
    if idempotency_key is None:
        return _commit(session, actor, cleaned_reason)

    proof = idempotency.fingerprint(
        actor=actor,
        payload={"session": _session_id(session), "reason": cleaned_reason},
    )
    with idempotency_guard(COMMIT_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return claim.result(CloseRecord)
        record = _commit(session, actor, cleaned_reason)
        claim.complete(record)
    return record


def _commit(session: Any, actor: Any, reason: str | None) -> CloseRecord:
    """The commit transaction itself; `commit()` has normalised the reason and owns replay."""
    from eixnpos.apps.sales import services as sales_services

    with transaction.atomic():
        _lock_open_session(session)
        attempt = (
            CloseAttempt.objects.select_for_update().filter(session_id=_session_id(session)).first()
        )
        if attempt is None:
            raise errors.attempt_not_found()
        if attempt.step < CloseStep.REMOVE:
            raise errors.step_not_reached()

        now = timezone.now()
        counted = _stored_counts(attempt.payload)
        removed = _stored_removed(attempt.payload)
        rows = _rows(counted.keys() | removed.keys())
        counted_total = _total(counted, rows)
        for denomination_id, quantity in removed.items():
            if quantity > counted.get(denomination_id, 0):
                raise errors.removal_exceeds_count(
                    rows[denomination_id], counted.get(denomination_id, 0), quantity
                )
        removed_total = _total(removed, rows)
        kept_float = quantize_money(counted_total - removed_total)

        parts = expected_cash(session, now)
        totals = sales_services.reporting.session_totals(_session_id(session))
        # Spec §4 step 5: the costs and the ADR 0037 block are read inside this transaction and
        # frozen with the record, so the report prints what the session did rather than what a
        # later read would say (decision K3). `session_cogs` is the sum of the rounded category
        # figures, so the printed category rows add up to the printed total (decision K13).
        breakdown = sales_services.reporting.session_breakdown(_session_id(session))
        cogs = sales_services.reporting.session_cogs(_session_id(session))
        difference = quantize_money(counted_total - parts.expected)
        direction = _direction(difference)
        if difference != 0:
            if reason is None:
                raise errors.reason_required(difference)
            if len(reason) > errors.REASON_MAX_LENGTH:
                raise errors.reason_too_long()
        else:
            reason = None

        version = Denomination.objects.aggregate(version=Max("version"))["version"] or 0
        record = CloseRecord(
            session_id=_session_id(session),
            opened_at=session.opened_at,
            opened_by_id=session.opened_by_id,
            closed_by=actor,
            closed_at=now,
            opening_float=parts.opening_float,
            counted_total=counted_total,
            kept_float=kept_float,
            cash_tendered=parts.cash_tendered,
            cash_refunded=parts.cash_refunded,
            payments_received=parts.payments_received,
            expected_cash=parts.expected,
            difference=difference,
            direction=direction,
            reason=reason,
            recounts=attempt.recounts,
            takings=_takings_snapshot(totals),
            denomination_set_version=version,
            cogs=cogs,
            sales_count=breakdown.sales_count,
            void_count=breakdown.void_count,
            return_count=breakdown.return_count,
            tax_included=breakdown.tax_included,
            discount_total=breakdown.discount_total,
            categories=_category_snapshot(breakdown),
        )
        record.save()
        CloseRecordLine.objects.bulk_create(
            [
                CloseRecordLine(
                    record_id=record.pk,
                    kind=row.kind,
                    label=row.label,
                    value=row.value,
                    counted_qty=counted.get(row.pk, 0),
                    removed_qty=removed.get(row.pk, 0),
                    kept_qty=counted.get(row.pk, 0) - removed.get(row.pk, 0),
                )
                for row in rows.values()
            ]
        )

        posted = sales_services.mark_session_posted(_session_id(session), actor, now)
        # After `posted_by`/`posted_at` are set, inside this transaction: the app_settings
        # receiver freezes localisation and commits or rolls back with the post (spec §4 step 7).
        session_posted.send(sender=posted, session=posted)

        attempt.delete()
        _write_audit(
            actor,
            "committed",
            _session_id(session),
            changes={
                "counted_total": (None, counted_total),
                "expected_cash": (None, parts.expected),
                "difference": (None, difference),
                "direction": (None, direction),
            },
            reason=reason,
        )
        # Spec §4 step 9: the accountant's file is written only once this transaction has
        # committed — `on_commit` runs after the outermost atomic block exits — so a write that
        # fails neither rolls the close back nor makes a posted session look unposted. The write
        # records its own outcome on `CloseReportFile` (decision K8, ADR 0035 §6).
        transaction.on_commit(lambda: report.write(record))
    return record


# ------------------------------------------------------------------------------------ attempt IO


def _locked_attempt(session: Any, actor: Any, *, now: datetime) -> CloseAttempt | None:
    """The session's attempt under a row lock, expiring a stale one on the way (PRD §8).

    Staleness is read off `updated_at`, which every step writes, so nothing has to keep a second
    clock true (the §1 table's note). An expired attempt is discarded with an audit row whose
    reason says why — a draft that quietly vanished would be indistinguishable from one thrown
    away.
    """
    attempt = (
        CloseAttempt.objects.select_for_update()
        .select_related("started_by")
        .filter(session_id=_session_id(session))
        .first()
    )
    if attempt is None or attempt.updated_at > now - STALE_AFTER:
        return attempt
    attempt.delete()
    _write_audit(
        actor,
        "discarded",
        _session_id(session),
        reason="Expired after 24 hours of inactivity.",
    )
    return None


def _attempt_for_update(session: Any, actor: Any, *, now: datetime) -> CloseAttempt:
    """The attempt, created with its "started" audit row when the session has none (PRD §8).

    Creation races are arbitrated by the one-to-one session column: the loser waits on the
    insert and then re-reads the winner, so both callers end up on the same attempt.
    """
    attempt = _locked_attempt(session, actor, now=now)
    if attempt is not None:
        return attempt
    try:
        with transaction.atomic():
            attempt = CloseAttempt.objects.create(
                session_id=_session_id(session),
                started_by=actor,
                step=CloseStep.COUNT,
                payload={},
            )
    except IntegrityError:
        # A concurrent start won the one-to-one column; its row is the attempt now.
        attempt = (
            CloseAttempt.objects.select_for_update()
            .select_related("started_by")
            .get(session_id=_session_id(session))
        )
    else:
        _write_audit(actor, "started", _session_id(session))
    return attempt


def _attempt(session: Any, *, lock: bool = False) -> CloseAttempt:
    """The session's attempt, or `404 attempt_not_found` — the read the summary and proposal use."""
    queryset = CloseAttempt.objects.select_related("started_by")
    if lock:
        queryset = queryset.select_for_update()
    attempt = queryset.filter(session_id=_session_id(session)).first()
    if attempt is None:
        raise errors.attempt_not_found()
    return attempt


def _attempt_view(attempt: CloseAttempt, session: Any, actor: Any) -> AttemptView:
    """Shape the step 1/2 response from the stored attempt — deliberately blind."""
    counted = _stored_counts(attempt.payload)
    removed = _stored_removed(attempt.payload) if attempt.step >= CloseStep.REMOVE else {}
    rows = _rows(counted.keys() | removed.keys())
    counted_total = _total(counted, rows)
    removed_total = _total(removed, rows)
    keep = _effective_keep(attempt, session)
    return AttemptView(
        session_id=_session_id(session),
        session_reference=errors.session_reference(session),
        step=attempt.step,
        recounts=attempt.recounts,
        started_by_id=attempt.started_by_id,
        started_by=attempt.started_by.display_name,
        started_at=attempt.updated_at,
        started_by_another_user=attempt.started_by_id != getattr(actor, "pk", actor),
        opening_float=quantize_money(session.opening_float),
        counted=counted,
        counted_total=counted_total,
        keep_float=keep,
        removed=removed,
        removed_total=removed_total,
        kept_total=quantize_money(counted_total - removed_total),
        removal_target=quantize_money(counted_total - keep),
        proposal=_proposal(counted, rows, keep),
    )


def _effective_keep(attempt: CloseAttempt, session: Any) -> Decimal:
    """The float to keep: the saved one, else the session's opening float (PRD §3 prefill)."""
    if attempt.keep_float is not None:
        return quantize_money(attempt.keep_float)
    return quantize_money(session.opening_float)


def _proposal(
    counted: Mapping[int, int],
    rows: Mapping[int, Denomination],
    keep_float: Decimal,
) -> tuple[RemovalProposalLine, ...]:
    """Largest-denomination-first breakdown reaching `counted - keep_float` (PRD §3).

    Walking the set from the largest value down and taking as many as the count allows is the
    proposal the PRD describes; the operator may change any line, and the save validates the
    arithmetic, not this suggestion. Amounts the set cannot make are left unaccounted for the
    operator to fix — the proposal never invents a denomination that was not counted.
    """
    total = _total(counted, rows)
    remaining = quantize_money(total - keep_float)
    if remaining <= 0:
        return ()
    lines: list[RemovalProposalLine] = []
    for row in sorted(rows.values(), key=lambda item: (-item.value, -item.display_order, -item.pk)):
        available = counted.get(row.pk, 0)
        if available <= 0 or remaining <= 0:
            continue
        quantity = min(available, int(remaining // row.value))
        if quantity <= 0:
            continue
        amount = quantize_money(row.value * quantity)
        lines.append(
            RemovalProposalLine(
                denomination_id=row.pk,
                label=row.label,
                kind=row.kind,
                value=row.value,
                qty=quantity,
                amount=amount,
            )
        )
        remaining = quantize_money(remaining - amount)
        if remaining <= 0:
            break
    return tuple(lines)


# ------------------------------------------------------------------------------------ plumbing


def _lock_open_session(session: Any) -> Any:
    """Assert the session is open, through Sales' named lock — never a local `FOR UPDATE`.

    `close` may not issue `SELECT … FOR UPDATE` against a sales table (README §2.1 rule 2); the
    lock lives in `sales.services.lock_session_for_post`, which also refuses a session a
    concurrent transaction already posted. Its sentence is the till's, so the state conflict is
    re-raised with the register's own wording and the same stable code.
    """
    from eixnpos.apps.sales import services as sales_services

    try:
        return sales_services.lock_session_for_post(_session_id(session))
    except BusinessRule as exc:
        if exc.code == errors.SESSION_POSTED:
            raise errors.session_posted(session) from None
        raise


def _session_id(session: Any) -> int:
    """The session's id from a `SessionDTO`-shaped object or a bare int; anything else is a bug."""
    if isinstance(session, bool):
        raise TypeError(f"expected a session or its id, got {type(session).__name__}")
    if isinstance(session, int):
        return session
    for attribute in ("id", "pk"):
        value = getattr(session, attribute, None)
        if value is not None:
            return int(value)
    raise TypeError(f"expected a session or its id, got {type(session).__name__}")


def _rows(denomination_ids: Iterable[int]) -> dict[int, Denomination]:
    """The configured rows on this sheet — active ones plus any the attempt already counts.

    A deactivated row that the payload still counts stays on the sheet so its money is neither
    hidden nor dropped; a row that no longer exists is caught by `_total`, which refuses to lose
    a counted quantity.
    """
    ids = set(denomination_ids)
    queryset = Denomination.objects.filter(Q(is_active=True) | Q(pk__in=ids)).order_by(
        "display_order", "pk"
    )
    return {row.pk: row for row in queryset}


def _total(quantities: Mapping[int, int], rows: Mapping[int, Denomination]) -> Decimal:
    """The money these quantities are worth, 2dp; a quantity with no row is refused, not dropped."""
    total = ZERO
    for denomination_id, quantity in quantities.items():
        row = rows.get(denomination_id)
        if row is None:
            if quantity:
                raise RuntimeError(
                    f"the attempt counts denomination {denomination_id}, which no longer exists"
                )
            continue
        total += row.value * quantity
    return quantize_money(total)


def _payload(counted: Mapping[int, int], removed: Mapping[int, int]) -> dict[str, Any]:
    """The attempt's stored JSON: counted by denomination id plus the `removed` map (K1)."""
    payload: dict[str, Any] = {str(key): quantity for key, quantity in counted.items() if quantity}
    payload[REMOVED_KEY] = {str(key): quantity for key, quantity in removed.items() if quantity}
    return payload


def _stored_counts(payload: Any) -> dict[int, int]:
    """The counted map back from JSON — the payload's own keys, minus step 2's nested map."""
    counts: dict[int, int] = {}
    if not isinstance(payload, Mapping):
        return counts
    for key, quantity in payload.items():
        if key == REMOVED_KEY:
            continue
        denomination_id = _int_or_none(key)
        number = _int_or_none(quantity)
        if denomination_id is None or number is None or number <= 0:
            continue
        counts[denomination_id] = number
    return counts


def _stored_removed(payload: Any) -> dict[int, int]:
    """The removal map back from JSON; absent, empty or malformed reads as no removal."""
    if not isinstance(payload, Mapping):
        return {}
    raw = payload.get(REMOVED_KEY)
    if not isinstance(raw, Mapping):
        return {}
    removed: dict[int, int] = {}
    for key, quantity in raw.items():
        denomination_id = _int_or_none(key)
        number = _int_or_none(quantity)
        if denomination_id is None or number is None or number <= 0:
            continue
        removed[denomination_id] = number
    return removed


def _int_or_none(value: Any) -> int | None:
    """A whole number from JSON (int or numeric string); a bool or a fraction is not one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("+-").isdigit():
            return int(text)
    return None


def _clean_quantities(raw: Any, field: str) -> dict[int, int]:
    """Validate `{denomination_id: qty}`: integer ids, whole quantities, blank as zero (PRD §2).

    A blank field is zero, not a missing value; a negative or fractional entry is a field error
    because nothing about the world is in the way — the sheet's input is simply not a count.
    """
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise _field_error(field, "Send a quantity for each denomination.")
    quantities: dict[int, int] = {}
    for key, value in raw.items():
        denomination_id = _int_or_none(key)
        if denomination_id is None:
            raise _field_error(field, f"{key!r} is not a denomination id.")
        if value is None or (isinstance(value, str) and not value.strip()):
            quantity = 0
        else:
            parsed = _int_or_none(value)
            if parsed is None:
                raise _field_error(field, "Quantities must be whole numbers.")
            quantity = parsed
        if quantity < 0:
            raise _field_error(field, "Quantities cannot be negative.")
        quantities[denomination_id] = quantity
    return quantities


def _assert_denominations_exist(quantities: Mapping[int, int], field: str) -> None:
    """Every id the caller sent must be a configured row; an invented one is a field error."""
    ids = {denomination_id for denomination_id, quantity in quantities.items() if quantity}
    if not ids:
        return
    known = set(Denomination.objects.filter(pk__in=ids).values_list("pk", flat=True))
    missing = sorted(ids - known)
    if missing:
        raise _field_error(field, f"Denomination {missing[0]} is not in the configured set.")


def _clean_money(value: Any, field: str, message: str) -> Decimal:
    """A required 2dp amount from the request: not negative, not a float, stored as money."""
    if value is None or (isinstance(value, str) and not value.strip()):
        raise _field_error(field, message)
    if isinstance(value, bool) or isinstance(value, float):
        raise _field_error(field, "Enter the amount in decimal notation, not as a float.")
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation, ValueError:
        raise _field_error(field, "Enter a valid amount.") from None
    if not amount.is_finite():
        raise _field_error(field, "Enter a valid amount.")
    if amount < 0:
        raise _field_error(field, "The amount cannot be negative.")
    if amount > MONEY_MAX:
        raise _field_error(field, "The amount is too large.")
    return quantize_money(amount)


def _normalise_reason(reason: Any) -> str | None:
    """The reason as stored: trimmed text, or `None` when nothing was written (PRD §4.3)."""
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise _field_error("reason", "Enter the reason as text.")
    text = reason.strip()
    return text or None


def _category_snapshot(breakdown: Any) -> list[dict[str, str]]:
    """The category summary frozen onto the record at posting (ADR 0037 §2, close §1).

    `session_breakdown` is the sales app's read and is taken here for the last time: the report
    later prints these rows and never queries a sale (decision K3). The order is the read's own —
    net sales descending, then name — and the names are the categories in force at this moment, so
    a later rename cannot reach the record. Money is stored as its 2dp string and units as a 3dp
    string, so JSON cannot turn an exact amount into a float.
    """
    return [
        {
            "name": row.name,
            "units": str(quantize_quantity(row.units)),
            "net_sales": str(quantize_money(row.net_sales)),
            "cogs": str(quantize_money(row.cogs)),
            "gross_profit": str(quantize_money(row.gross_profit)),
        }
        for row in breakdown.categories
    ]


def _takings_snapshot(totals: Any) -> list[dict[str, Any]]:
    """The takings-by-method table frozen onto the record at posting (PRD §5, decision K3).

    `session_totals` is the sales app's revenue view and is read here, inside the commit
    transaction, for the last time: the report later prints these rows and never queries a
    sale. Money is stored as its 2dp string so JSON cannot turn an exact amount into a float.
    """
    return [
        {
            "method": method,
            "tendered": str(row.tendered),
            "refunded": str(row.refunded),
            "net": str(row.net),
            "count": row.count,
        }
        for method, row in totals.takings.items()
    ]


def _direction(difference: Decimal) -> str:
    """`counted - expected` restated as the word the screen and the report print (PRD §4.1)."""
    if difference > 0:
        return Direction.OVER
    if difference < 0:
        return Direction.SHORT
    return Direction.BALANCED


def _write_audit(
    actor: Any,
    action: str,
    session_id: int,
    *,
    changes: Mapping[str, tuple[Any, Any]] | None = None,
    reason: str | None = None,
) -> None:
    """Append this register's history for one action, one row per field (README §7).

    Written with `subject_id` rather than an instance because the caller may hold the session as
    a DTO: the audit row needs the id, and fetching the sales row to satisfy a descriptor would
    be a cross-app model read this app may not make (close spec §7).
    """
    if changes:
        entries = [
            CloseAuditEntry(
                actor=actor,
                action=action,
                subject_id=session_id,
                field=field,
                old_value=None if old is None else str(old),
                new_value=None if new is None else str(new),
                reason=reason,
            )
            for field, (old, new) in changes.items()
        ]
    else:
        entries = [
            CloseAuditEntry(
                actor=actor,
                action=action,
                subject_id=session_id,
                reason=reason,
            )
        ]
    for entry in entries:
        entry.save()


def _field_error(field: str, message: str) -> ValidationError:
    """A 400 field error in the shape the envelope renders as `error.fields` (README §6)."""
    return ValidationError({field: [message]})


__all__ = [
    "COMMIT_SCOPE",
    "STALE_AFTER",
    "AttemptView",
    "DenominationLine",
    "DenominationWrite",
    "ExpectedCash",
    "MethodTakingsRow",
    "RemovalProposalLine",
    "SummaryView",
    "backups",
    "commit",
    "create_denomination",
    "denomination_set",
    "discard",
    "expected_cash",
    "ledger",
    "proposal_for",
    "recount",
    "report",
    "restore",
    "retire_denomination",
    "save_count",
    "save_removal",
    "start_or_resume",
    "summary",
]
