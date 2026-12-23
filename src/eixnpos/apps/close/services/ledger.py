"""The register's read side: the entry payload, one session's close and the close history.

`docs/spec/close.md` §3 names the endpoints and §7 fixes what may be revealed; this module owns
what the register *shows* and nothing about what it writes. A view checks the caller is signed in
and hands a DTO to a serializer, so the sheet's rows, the closed-session list and the history read
the same figures no matter which route asked.

Four reads, and why each lives here rather than in a view:

- **`register()`** — PRD §1's entry state: the open session with its age, float and "sales so far",
  the configured denominations the count sheet is drawn from, and the closed sessions with their
  records, paginated (README §6). One request, because the screen shows all three at once and a
  half-built register is worse than a slow one.
- **`detail()`** — one session: its record once posted, or the flow's state while open. A posted
  session answers with its record and `can_close = False`, which is PRD acceptance 2: there is an
  action for the report and none for a second close.
- **`history()`** — the PRD's "Reporting requirements": open/close times, who closed, counted,
  expected and difference, from the close records alone.
- **`suggested_float()`** — sales' opening-float prefill: the newest close's `kept_float`, or
  0.00 when the shop has never closed a session (PRD §1.2, §Cross-PRD notes).

Two rules from the conventions shape the queries. Close never joins another app's tables
(README §2.1 rule 2): the open session and its takings arrive from `sales.services` as DTOs,
imported inside the functions that call them, while a record's session is read through the
record's own `session` foreign key — a reference, which is data, not a join this app writes. And
money leaves as a 2dp `Decimal`; formatting is the serializer's job.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.utils import timezone

from eixnpos.core.money import quantize_money
from eixnpos.core.pagination import page_params, paginate

from .. import errors
from ..models import CloseAttempt, CloseRecord, CloseReportStatus, Denomination

#: Zero at the money boundary: the prefill of a shop that has never closed a session.
ZERO = Decimal("0.00")

#: The one state a posted session can be in. Spelled as `sales.TradingSession`'s value, which is
#: data this DTO talks about rather than a model close may import (close spec §7 "Coupling").
POSTED = "POSTED"


@dataclass(frozen=True, slots=True)
class SheetRow:
    """One denomination of the count sheet (PRD §2, §18).

    The sheet is built from reference data, so a row carries what the screen draws and nothing
    else: the label, the kind that picks coins-before-bills, the face value and the sort order.
    """

    id: int
    label: str
    kind: str
    value: Decimal
    display_order: int


@dataclass(frozen=True, slots=True)
class SessionRow:
    """A session as the register lists it — open with its takings, or closed from its record.

    `sales_count`/`revenue` are the open session's "sales so far" and are the sales app's
    aggregates, never a query of this app's. A posted row has neither: the closed state shows the
    record's counted and expected figures, and asking live sales for a posted session's totals
    would be a second, later answer to a question the record already answered (decision K3).
    `age_minutes` is null for the same reason — a closed session's age is its `closed_at`.
    """

    id: int
    reference: str
    state: str
    opened_by_id: int
    opened_by: str
    opened_at: datetime
    age_minutes: int | None
    opening_float: Decimal
    sales_count: int | None
    revenue: Decimal | None


@dataclass(frozen=True, slots=True)
class AttemptStatus:
    """Where an in-progress close stands — one session's draft, without creating one (PRD §8).

    This is the session detail's view of an attempt: the furthest step, how many recounts, and
    who started it and when so a second user is told whose work they are looking at. The
    quantities themselves belong to `GET …/attempt`, which is the resume route.
    """

    step: int
    recounts: int
    started_by_id: int
    started_by: str
    started_at: datetime


@dataclass(frozen=True, slots=True)
class RecordRow:
    """One close record as the closed-session list, the history and the detail render it.

    Everything is the record's own snapshot (PRD §5): the times and names, the floats, the
    counted and expected figures and the signed difference with its direction. `report_filename`
    is `close-S-000012.pdf` — the name the PDF route serves and PRD §6 fixes for it.
    `report_file_error` is the *other* document's fate: the sentence the accountant's JSON write
    recorded when it failed, and `null` when the file was written or never attempted — the screen
    says nothing unless there is something to say (spec §5.2, frontend §7).
    """

    id: int
    session_id: int
    reference: str
    opened_at: datetime
    opened_by_id: int
    opened_by: str
    closed_at: datetime
    closed_by_id: int
    closed_by: str
    opening_float: Decimal
    counted_total: Decimal
    kept_float: Decimal
    expected_cash: Decimal
    difference: Decimal
    direction: str
    reason: str | None
    recounts: int
    report_filename: str
    report_file_error: str | None


@dataclass(frozen=True, slots=True)
class SessionDetail:
    """One session's close detail: its state now, its record once posted, and what it offers.

    `can_close` is the one fact PRD acceptance 2 needs the client to read rather than infer: an
    open session may be closed, a posted one may not. `record` is present exactly when the session
    is posted, which is also when `report_filename` is reachable.
    """

    session: SessionRow
    record: RecordRow | None
    attempt: AttemptStatus | None
    can_close: bool


@dataclass(frozen=True, slots=True)
class PostedSession:
    """The little a posted session must tell `services.commit()` so a replay can answer.

    A retried `POST …/commit` carrying its original `Idempotency-Key` must return the record the
    first submission wrote (README §6), so the service is called rather than refused at the door.
    The service's own lock is what refuses a *different* submission on the same session, and it
    needs only the id, the reference and the snapshot the record already holds.
    """

    id: int
    reference: str
    opened_at: datetime
    opened_by_id: int


# ----------------------------------------------------------------------------------- the sheet


def sheet() -> tuple[SheetRow, ...]:
    """The configured denominations a new count is drawn from, coins first (PRD §2, §18).

    Active rows only: a row deactivated while a draft counts it stays on that draft (§3 of the
    services module), but a sheet nobody has started yet must not offer it.
    """
    rows = Denomination.objects.filter(is_active=True).order_by("display_order", "pk")
    return tuple(
        SheetRow(
            id=row.pk,
            label=row.label,
            kind=row.kind,
            value=row.value,
            display_order=row.display_order,
        )
        for row in rows
    )


# --------------------------------------------------------------------------------- the entry


def register(raw_page: Any = None, raw_page_size: Any = None) -> dict[str, Any]:
    """PRD §1's entry payload: the open session, the sheet's rows and the closed sessions.

    `open` is null when no session is open — the screen's blocking state, not a 404 (PRD §1). The
    closed page is `§6`'s shared shape, newest close first, so the list and its pager are one
    statement over one filter.
    """
    return {
        "open": open_session_row(),
        "denominations": sheet(),
        "closed": history(raw_page, raw_page_size),
    }


def open_session_row() -> SessionRow | None:
    """The store's open session with its takings, or `None` when the shop is not trading.

    The session itself, its age and its float come from `sales.services.current_session()`; the
    "sales so far" figures are `session_totals()`, the revenue view net of voids and returns. Both
    are the sales app's numbers delivered as DTOs (README §2.1 rule 2).
    """
    from eixnpos.apps.sales import services as sales_services

    current = sales_services.current_session()
    return None if current is None else _open_row(current)


def history(raw_page: Any = None, raw_page_size: Any = None) -> dict[str, Any]:
    """One page of close records, newest first — the close history and the closed-session list.

    Pagination is the shared `§6` body (`count`, `page`, `page_size`, `pages`, `results`), read by
    `core.pagination`, so the history and every other list in the product answer the same shape.
    """
    page, page_size = page_params(raw_page, raw_page_size)
    return paginate(
        _records(),
        page=page,
        page_size=page_size,
        serialize=_record_row,
    )


# ------------------------------------------------------------------------------- one session


def detail(session_id: int) -> SessionDetail:
    """One session's close detail, posted or open; anything else is the API's 404.

    A posted session is answered from its record — the immutable snapshot — and offers its report
    with no Close action (PRD acceptance 2). An open session answers its live row plus the draft's
    step if one exists; a stale draft is not shown, because it is discarded on the next read
    (PRD §8) and a screen must not offer to resume work the service has already let go.
    """
    from . import STALE_AFTER

    record = _record_for(session_id)
    if record is not None:
        return SessionDetail(
            session=_posted_row(record),
            record=_record_row(record),
            attempt=None,
            can_close=False,
        )
    current = _open_session(session_id)
    if current is None:
        raise errors.session_not_found()
    attempt = (
        CloseAttempt.objects.select_related("started_by")
        .filter(
            session_id=session_id,
            updated_at__gt=timezone.now() - STALE_AFTER,
        )
        .first()
    )
    return SessionDetail(
        session=_open_row(current),
        record=None,
        attempt=None if attempt is None else _attempt_status(attempt),
        can_close=True,
    )


def open_attempt_session(session_id: int) -> Any:
    """The `SessionDTO` the attempt routes act on — the open session, or the documented refusal.

    The register's steps operate on the session that is open now. A posted session is
    `409 session_posted` (there is nothing left to count), and an id that is neither open nor
    posted is the 404. Returning the DTO rather than a row keeps `sales`' model out of this app
    while giving the services the reference, float and opener they shape responses from.
    """
    record = _record_for(session_id)
    if record is not None:
        raise errors.session_posted(record.session)
    current = _open_session(session_id)
    if current is None:
        raise errors.session_not_found()
    return current


def commit_session(session_id: int) -> Any:
    """What `services.commit()` acts on for this id: the open session, or a posted stub.

    A posted session is deliberately *not* refused here. `commit()` owns the idempotency claim,
    so a retried submission with its original key must reach it and receive the first record back
    (README §6); a new key on the same session is then refused by the service's own lock with
    `409 session_posted`. The stub carries only the snapshot facts the record already holds.
    """
    record = _record_for(session_id)
    if record is not None:
        return PostedSession(
            id=record.session_id,
            reference=errors.session_reference(record.session),
            opened_at=record.opened_at,
            opened_by_id=record.opened_by_id,
        )
    current = _open_session(session_id)
    if current is None:
        raise errors.session_not_found()
    return current


def record_row(record: CloseRecord) -> RecordRow:
    """One record in the shape the closed list, the history and the commit response share."""
    return _record_row(record)


def report_record(session_id: int) -> CloseRecord:
    """The record a report is rendered from, or the 404 of a session that is still open (§5)."""
    record = _record_for(session_id)
    if record is None:
        raise errors.report_not_found()
    return record


def report_filename(record: CloseRecord) -> str:
    """`close-S-000012.pdf` — the name PRD §6 fixes and the PDF route serves (§5)."""
    return f"close-{errors.session_reference(record.session)}.pdf"


# -------------------------------------------------------------------------------- the prefill


def suggested_float() -> Decimal:
    """The opening float sales prefills with: the newest close's kept float, else 0.00.

    PRD §1.2 makes the previous close's kept float tomorrow's opening float, and the newest
    record is the newest close by `closed_at` — the order the record list already uses. Before
    the shop's first close there is nothing to carry forward, so the suggestion is zero, which is
    a valid declared float rather than a missing one.
    """
    record = (
        CloseRecord.objects.order_by("-closed_at", "-pk")
        .values_list("kept_float", flat=True)
        .first()
    )
    return ZERO if record is None else quantize_money(record)


# ----------------------------------------------------------------------------------- plumbing


def _records() -> Any:
    """The close records with the names and the session reference every row prints."""
    return CloseRecord.objects.select_related("session", "opened_by", "closed_by", "report_file")


def _record_for(session_id: int) -> CloseRecord | None:
    """The session's close record, shared by every route that can only answer once posted."""
    return _records().filter(session_id=session_id).first()


def _open_session(session_id: int) -> Any:
    """The `SessionDTO` of the session if it is the one open now, else `None`."""
    from eixnpos.apps.sales import services as sales_services

    current = sales_services.current_session()
    if current is not None and current.id == session_id:
        return current
    return None


def _open_row(dto: Any) -> SessionRow:
    """An open session's row, with the sales app's takings read once."""
    from eixnpos.apps.sales import services as sales_services

    totals = sales_services.reporting.session_totals(dto.id)
    return SessionRow(
        id=dto.id,
        reference=dto.reference,
        state=dto.state,
        opened_by_id=dto.opened_by_id,
        opened_by=dto.opened_by,
        opened_at=dto.opened_at,
        age_minutes=dto.age_minutes,
        opening_float=quantize_money(dto.opening_float),
        sales_count=totals.sales_count,
        revenue=totals.revenue,
    )


def _posted_row(record: CloseRecord) -> SessionRow:
    """A posted session's row from the record's own snapshot — no live sales read (K3)."""
    return SessionRow(
        id=record.session_id,
        reference=errors.session_reference(record.session),
        state=POSTED,
        opened_by_id=record.opened_by_id,
        opened_by=record.opened_by.display_name,
        opened_at=record.opened_at,
        age_minutes=None,
        opening_float=quantize_money(record.opening_float),
        sales_count=None,
        revenue=None,
    )


def _record_row(record: CloseRecord) -> RecordRow:
    """One record's row: the snapshot, the report's name and the accountant's file's fate."""
    return RecordRow(
        id=record.pk,
        session_id=record.session_id,
        reference=errors.session_reference(record.session),
        opened_at=record.opened_at,
        opened_by_id=record.opened_by_id,
        opened_by=record.opened_by.display_name,
        closed_at=record.closed_at,
        closed_by_id=record.closed_by_id,
        closed_by=record.closed_by.display_name,
        opening_float=quantize_money(record.opening_float),
        counted_total=quantize_money(record.counted_total),
        kept_float=quantize_money(record.kept_float),
        expected_cash=quantize_money(record.expected_cash),
        difference=quantize_money(record.difference),
        direction=str(record.direction),
        reason=record.reason,
        recounts=record.recounts,
        report_filename=report_filename(record),
        report_file_error=_report_file_error(record),
    )


def _report_file_error(record: CloseRecord) -> str | None:
    """Why the accountant's file is not there, or `None` — a written file says nothing (§5.2).

    The outcome lives on the record's `CloseReportFile` row (decision K8), not on the record, so
    this reads the reverse one-to-one and answers `None` for a record with no row yet: a close
    whose write ran before this table existed, or one whose outcome could not be recorded, is not a
    failure the shop can see — only a row that says `FAILED` is.
    """
    row = getattr(record, "report_file", None)
    if row is None or row.status != CloseReportStatus.FAILED:
        return None
    return row.error


def _attempt_status(attempt: CloseAttempt) -> AttemptStatus:
    """Where the draft stands, as the session detail reports it (PRD §8)."""
    return AttemptStatus(
        step=attempt.step,
        recounts=attempt.recounts,
        started_by_id=attempt.started_by_id,
        started_by=attempt.started_by.display_name,
        started_at=attempt.updated_at,
    )


__all__ = [
    "POSTED",
    "ZERO",
    "AttemptStatus",
    "PostedSession",
    "RecordRow",
    "SessionDetail",
    "SessionRow",
    "SheetRow",
    "commit_session",
    "detail",
    "history",
    "open_attempt_session",
    "open_session_row",
    "record_row",
    "register",
    "report_filename",
    "report_record",
    "sheet",
    "suggested_float",
]
