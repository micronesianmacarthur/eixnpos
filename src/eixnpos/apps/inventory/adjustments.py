"""The stock-adjustment document: the count sheet, its posting and its variance report.

docs/spec/inventory-adjustments.md §3, §4 and §5 put every rule of the adjustment flow here,
and §6's list read is the `page` function below. Views check the caller's role and shape a
response; they never decide whether a sheet is open, what a line's expected quantity is, or how
a measured difference reaches the ledger. A script and a test call the same functions and
receive the same refusals (AGENTS.md §2).

What this module imports is its declared edge and nothing else (spec §3 last line): this app's
own `models`, `services`, `errors` and `validation`, the shared kernel (`core.auth`,
`core.money`, `core.pagination`, `core.sequences`) and — **function-locally**, so importing this
module loads no other app's modules — the shop timezone from `app_settings.services`.

Two places where the two inventory specs do not reconcile, and the choice this module makes:

- **A loss consumes FIFO, it does not decrement on-hand twice.** inventory-adjustments §4 step 4
  says "guarded on-hand update, then `consume_fifo`", but `inventory.services.consume_fifo`
  already moves `on_hand_qty` itself (inventory.md §3 step 4) and writes one movement per layer.
  Doing both would decrement twice. A loss therefore routes through `consume_fifo` alone: its
  refusal (`insufficient_stock`, 422) is the blocked line, and its per-layer rows are the
  movement shape §4 and decision A4 ask for. The guarded update (A3) is what a **gain** uses:
  `apply_stock_delta` performs the compare-and-set and writes the single movement, and this module
  then creates the layer at the stated cost.
- **Movements carry the line's cause and note.** The spec's §4 is silent, but the PRD's data
  requirements say an adjustment movement carries "the line's cause code and note so the
  product's history explains itself without a second lookup". `inventory.services` therefore
  accepts a `note=` on both writers; this module composes it from the cause code and the line note.

`expected_qty` (decision A2) is captured on the **first** count and kept on every re-save;
`reset` is the only way to clear it. `difference_qty` is stored on the line at that moment, and
posting applies it to whatever on-hand exists at post time (ADR 0018) — never `counted - current`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Case, DecimalField, F, OuterRef, Subquery, Sum, When
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.core import idempotency
from eixnpos.core.auth import require_role
from eixnpos.core.money import quantize_money, quantize_quantity
from eixnpos.core.pagination import DEFAULT_PAGE_SIZE, paginate
from eixnpos.core.sequences import next_number

from . import errors, services, validation
from .models import (
    AdjustmentCause,
    AdjustmentLineState,
    AdjustmentScope,
    AdjustmentState,
    Category,
    FifoLayer,
    Product,
    Source,
    StockAdjustment,
    StockAdjustmentLine,
    StockMovement,
)

#: Starting, cancelling, previewing and posting are manager/admin actions (ADR 0016, spec §7).
#: Counting and resetting a line are open to every active account: the floor's labour is not
#: gated on a manager being present.
ADJUSTMENT_ROLES = ("MANAGER", "ADMIN")

#: Submission scope of a post, `<app>.<operation>` (README §6).
ADJUSTMENT_POST_SCOPE = "inventory.adjustment"

#: The four causes that describe stock leaving, so they cannot explain a gain (PRD §5).
LEAVING_CAUSES = frozenset(
    {
        AdjustmentCause.BROKEN,
        AdjustmentCause.MISSING,
        AdjustmentCause.EXPIRED,
        AdjustmentCause.SAMPLE,
    }
)

#: The variance report's direction filter; a zero difference is not a variance (PRD §13).
DIRECTION_GAIN = "GAIN"
DIRECTION_LOSS = "LOSS"
DIRECTION_FILTERS = (DIRECTION_GAIN, DIRECTION_LOSS)


# ------------------------------------------------------------------------------- read shapes


@dataclass(frozen=True, slots=True)
class AdjustmentSummary:
    """One document as a list or a detail header renders it (spec §2, §6).

    A state-shaped read rather than a role-shaped one: `expected_qty`, `difference_qty` and
    `unit_cost` are absent while the sheet is `OPEN` (ADR 0024) and present afterwards. The
    serializer decides what to omit from this summary; this shape never invents a number.
    """

    id: int
    reference: str | None
    state: str
    started_by_id: int
    started_by_name: str
    started_at: datetime
    scope_kind: str
    scope_category_id: int | None
    default_cause: str
    note: str | None
    posted_by_id: int | None
    posted_by_name: str | None
    posted_at: datetime | None
    cancelled_by_id: int | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    version: int
    lines: int
    counted: int
    not_counted: int


@dataclass(frozen=True, slots=True)
class AdjustmentLineRead:
    """One line as a sheet row: identity, the stored measurement, and nothing inferred (§2).

    `expected_qty`, `difference_qty` and `unit_cost` are populated only when the document is no
    longer `OPEN`; an open sheet's serializer must drop them (ADR 0024 §1).
    """

    id: int
    adjustment_id: int
    product_id: int
    sku: str
    name: str
    category_name: str | None
    is_archived: bool
    state: str
    expected_qty: Decimal | None
    counted_qty: Decimal | None
    difference_qty: Decimal | None
    unit_cost: Decimal | None
    cause_code: str | None
    note: str | None
    touched_by_id: int
    touched_by_name: str
    touched_at: datetime


@dataclass(frozen=True, slots=True)
class AdjustmentPreviewLine:
    """One line of the posting confirmation: the blind sheet, revealed (ADR 0024 §3).

    `unit_cost_hint` is the prefill ADR 0020 §1 names — the newest remaining layer's cost, or
    the product's catalog cost — and it is a hint only: `unit_cost` is what the line carries and
    the layer will be created at.
    """

    line_id: int
    product_id: int
    sku: str
    name: str
    state: str
    expected_qty: Decimal | None
    counted_qty: Decimal | None
    difference_qty: Decimal | None
    unit_cost: Decimal | None
    unit_cost_hint: Decimal | None
    value: Decimal | None
    blockers: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class AdjustmentPreview:
    """What a post would do, computed by the code that would do it (spec §3, §4).

    Read-only: it writes nothing and takes no lock. `blockers` is every reason the post would be
    refused, header-level (`nothing_counted`) and per line, in the same shape the 422 carries.
    """

    id: int
    reference: str | None
    lines: tuple[AdjustmentPreviewLine, ...]
    counted: int
    not_counted: int
    net_qty: Decimal
    net_value: Decimal | None
    blockers: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class AdjustmentReportLine:
    """One variance line of the report, with the layer cost the ledger actually carried (§10 A10).

    `value` is read back from the movements the adjustment wrote — the consumed layers' cost for
    a loss, the stated cost for a gain — never `difference x today's price` (ADR 0018).
    """

    line_id: int
    adjustment_id: int
    reference: str
    posted_at: datetime
    product_id: int
    sku: str
    name: str
    cause_code: str | None
    expected_qty: Decimal
    counted_qty: Decimal
    difference_qty: Decimal
    unit_cost: Decimal | None
    value: Decimal
    operator_id: int
    operator_name: str


@dataclass(frozen=True, slots=True)
class AdjustmentReport:
    """One page of the variance report with its whole-period summary (PRD reporting, spec §6).

    The summary is computed over the **filtered period**, not over the page, so the strip and the
    list below it cannot disagree. `causes` carries every one of the six codes, zero included, so
    the strip is stable between periods.
    """

    summary: dict[str, Any]
    count: int
    page: int
    page_size: int
    pages: int
    results: tuple[AdjustmentReportLine, ...]


# ------------------------------------------------------------------------------------- reads


def reference(number: int | None) -> str | None:
    """`ADJ-` plus a six-digit pad from the stored integer — the reader's job, not the column (§5).

    The pad widens past six digits rather than wrapping, and an unposted or cancelled document
    has no number at all: `None` in, `None` out.
    """
    return None if number is None else f"ADJ-{number:06d}"


def get_adjustment(adjustment_id: int | StockAdjustment) -> StockAdjustment:
    """One document by id, or the API's 404 — the detail screen's header read (spec §6)."""
    adjustment = (
        StockAdjustment.objects.select_related(
            "started_by", "posted_by", "cancelled_by", "scope_category"
        )
        .filter(pk=_pk(adjustment_id))
        .first()
    )
    if adjustment is None:
        raise errors.adjustment_not_found()
    return adjustment


def summary_of(adjustment: StockAdjustment) -> AdjustmentSummary:
    """One document's header with its coverage counts (PRD "count coverage", spec §2).

    `lines`, `counted` and `not_counted` are the coverage figures the list and the detail show;
    they are counts of stored line states, never inferred from a blank quantity (ADR 0023 §3).
    """
    lines = list(adjustment.lines.all())
    counted = sum(1 for line in lines if line.state == AdjustmentLineState.COUNTED)
    return AdjustmentSummary(
        id=adjustment.pk,
        reference=reference(adjustment.number),
        state=adjustment.state,
        started_by_id=adjustment.started_by_id,
        started_by_name=adjustment.started_by.display_name,
        started_at=adjustment.started_at,
        scope_kind=adjustment.scope_kind,
        scope_category_id=adjustment.scope_category_id,
        default_cause=adjustment.default_cause,
        note=adjustment.note,
        posted_by_id=adjustment.posted_by_id,
        posted_by_name=(
            None if adjustment.posted_by is None else adjustment.posted_by.display_name
        ),
        posted_at=adjustment.posted_at,
        cancelled_by_id=adjustment.cancelled_by_id,
        cancelled_at=adjustment.cancelled_at,
        cancel_reason=adjustment.cancel_reason,
        version=adjustment.version,
        lines=len(lines),
        counted=counted,
        not_counted=len(lines) - counted,
    )


def read_lines(adjustment: StockAdjustment) -> list[AdjustmentLineRead]:
    """Every line on the sheet, in product-name order, shaped by the document's state (§2).

    On an `OPEN` sheet the expected quantity, the difference and the cost are **omitted** — this
    read returns them as `None` so a serializer cannot leak them by accident (ADR 0024).
    """
    blind = adjustment.state == AdjustmentState.OPEN
    rows = adjustment.lines.select_related("product__category").order_by(
        "product__name", "product_id"
    )
    return [
        AdjustmentLineRead(
            id=line.pk,
            adjustment_id=line.adjustment_id,
            product_id=line.product_id,
            sku=line.product.sku,
            name=line.product.name,
            category_name=(
                line.product.category.name if line.product.category_id is not None else None
            ),
            is_archived=not line.product.is_active,
            state=line.state,
            expected_qty=None if blind else line.expected_qty,
            counted_qty=line.counted_qty,
            difference_qty=None if blind else line.difference_qty,
            unit_cost=None if blind else line.unit_cost,
            cause_code=line.cause_code,
            note=line.note,
            touched_by_id=line.touched_by_id,
            touched_by_name=line.touched_by.display_name,
            touched_at=line.touched_at,
        )
        for line in rows
    ]


def page(
    *,
    state: Any = None,
    date_from: Any = None,
    date_to: Any = None,
    started_by: Any = None,
    posted_by: Any = None,
    page: Any = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """One page of the adjustment list, open sheet first, newest document next (spec §6).

    The list is the Adjustments tab's own table (PRD UI): the single `OPEN` sheet is pinned at
    the top so **Resume** is the first row, and posted and cancelled documents follow newest
    first. Filters are the ones §6 names: `state`, a half-open shop-day range over when the
    sheet was **started**, and the two operators. A range that fell back to the post time would
    hide a sheet carried across midnight, which the PRD says is legitimate.

    The rows are `AdjustmentSummary` (the same shape the detail header uses), so the coverage
    counts in the list and on the sheet can never disagree.
    """
    rows = StockAdjustment.objects.select_related(
        "started_by", "posted_by", "cancelled_by", "scope_category"
    ).prefetch_related("lines")
    chosen = _clean_state(state)
    if chosen is not None:
        rows = rows.filter(state=chosen)
    start, end = _shop_range(date_from, date_to)
    if start is not None:
        rows = rows.filter(started_at__gte=start)
    if end is not None:
        rows = rows.filter(started_at__lt=end)
    if not _blank(started_by):
        rows = rows.filter(
            started_by_id=_int_id(started_by, "started_by", "Choose an account that exists.")
        )
    if not _blank(posted_by):
        rows = rows.filter(
            posted_by_id=_int_id(posted_by, "posted_by", "Choose an account that exists.")
        )
    ordered = rows.order_by(
        Case(When(state=AdjustmentState.OPEN, then=0), default=1),
        "-started_at",
        "-pk",
    )
    return paginate(
        ordered,
        page=validation.clean_page(page),
        page_size=page_size,
        serialize=summary_of,
    )


# ------------------------------------------------------------------------------------ services


def start(
    actor: Any,
    scope: Any,
    default_cause: Any,
    note: Any = None,
) -> StockAdjustment:
    """Open a count sheet: manager/admin, one open sheet, seeded by scope (spec §3, ADR 0025).

    `scope` is `{kind, category_id?}` — `ALL` seeds every active stocked product, `CATEGORY` one
    category, `NONE` nothing (products are added while counting). Every seeded line starts
    `NOT COUNTED`; seeding never reads an expected quantity, because a figure read at start is
    stale by the time the shelf is walked (PRD §6, ADR 0018).

    The one-open rule is checked **and** enforced by the generated column's unique index: two
    simultaneous starts both pass the read, one insert wins, and the loser re-reads the winner
    and answers the 409 naming it (ADR 0025 §5).
    """
    require_role(actor, *ADJUSTMENT_ROLES)
    kind, category_id = _clean_scope(scope)
    cause = _clean_cause(default_cause, "default_cause", required=True)
    cleaned_note = validation.clean_note(note)

    with transaction.atomic():
        open_sheet = StockAdjustment.objects.filter(state=AdjustmentState.OPEN).first()
        if open_sheet is not None:
            raise errors.open_adjustment_exists(open_sheet)
        try:
            with transaction.atomic():
                adjustment = StockAdjustment.objects.create(
                    started_by=actor,
                    scope_kind=kind,
                    scope_category_id=category_id,
                    default_cause=cause,
                    note=cleaned_note,
                )
        except IntegrityError:
            # Two starts raced past the read; the unique index over `open_guard` is the arbiter.
            raise errors.open_adjustment_exists(_current_open_sheet()) from None

        products = list(_seeded_products(kind, category_id))
        if products:
            StockAdjustmentLine.objects.bulk_create(
                [
                    StockAdjustmentLine(
                        adjustment_id=adjustment.pk,
                        product_id=product.pk,
                        state=AdjustmentLineState.NOT_COUNTED,
                        touched_by=actor,
                        touched_at=adjustment.started_at,
                    )
                    for product in products
                ]
            )
    return adjustment


def count(
    actor: Any,
    adjustment_id: Any,
    product_id: Any,
    counted_qty: Any,
    cause: Any = None,
    note: Any = None,
    *,
    unit_cost: Any = None,
) -> StockAdjustmentLine:
    """Record one product's counted quantity on the open sheet: upsert its single line (§3).

    Any active account may count; the state check is what gates it, not the role (spec §7).
    `expected_qty` is written on the **first** count and kept on every re-save (A2) — refreshing
    it would silently re-absorb later sales into the difference (ADR 0018). `reset` clears it and
    is the only way to re-measure.

    `cause` defaults to the sheet's; it is stored only when the line has a difference, because a
    line with no difference has nothing to explain (ADR 0022 §2). `unit_cost` is the cost the
    manager states for found stock: it is stored on a positive difference and cleared on a loss
    or a zero, where the column's CHECK would refuse it (ADR 0020).

    The document row is locked first, so a count serialises with a concurrent post and a second
    count of the same product (decision A1: last saved change to a line wins, PRD §1.2).
    """
    require_role(actor)
    quantity = validation.clean_quantity(counted_qty, "counted_qty", required=True)
    assert quantity is not None  # required=True: the helper returns a Decimal or raises
    cause_code = _clean_cause(cause, "cause_code", required=False)
    cleaned_note = validation.clean_note(note)
    cost = validation.clean_money(unit_cost, "unit_cost", required=False)
    product_pk = _int_id(product_id, "product", "Select a product that exists.")
    pk = _pk(adjustment_id)

    with transaction.atomic():
        adjustment = _lock_open(pk)
        product = Product.objects.filter(pk=product_pk).first()
        if product is None:
            raise _field_error("product", "Select a product that exists.")
        if product.kind != Product.Kind.STOCKED:
            raise errors.product_not_stocked(product)

        line = (
            StockAdjustmentLine.objects.select_for_update()
            .filter(adjustment_id=pk, product_id=product_pk)
            .first()
        )
        if line is None:
            line = StockAdjustmentLine(adjustment_id=pk, product_id=product_pk)
            measured = product.on_hand_qty
        else:
            measured = (
                line.expected_qty
                if line.state == AdjustmentLineState.COUNTED and line.expected_qty is not None
                else product.on_hand_qty
            )

        difference = quantize_quantity(quantity - measured)
        if difference == 0:
            cause_code = None
            cost = None
        elif cause_code is None:
            cause_code = adjustment.default_cause
        if difference <= 0:
            cost = None

        line.expected_qty = measured
        line.counted_qty = quantity
        line.difference_qty = difference
        line.state = AdjustmentLineState.COUNTED
        line.cause_code = cause_code
        line.unit_cost = cost
        line.note = cleaned_note
        line.touched_by = actor
        line.touched_at = timezone.now()
        line.save()
    return line


def reset(actor: Any, line_id: Any, *, adjustment_id: Any = None) -> StockAdjustmentLine:
    """Return one line to `NOT COUNTED`, clearing the measurement so it can be re-taken (§3).

    Any active account may reset (spec §7). `expected_qty` goes too: this is the **only** way to
    re-measure a line once counted (A2), and the next count captures a fresh figure. The row's
    cause, cost and note go with it, because none of them describes a row nobody has counted.

    `adjustment_id` is the sheet the route named: when it is supplied and the line belongs to a
    different sheet, the line is addressed by a path that does not contain it and the answer is
    the same 404 an unknown line gets. A line is only ever reset through its own document.
    """
    require_role(actor)
    pk = _pk(line_id)
    with transaction.atomic():
        line = StockAdjustmentLine.objects.select_for_update().filter(pk=pk).first()
        if line is None:
            raise errors.adjustment_line_not_found()
        if adjustment_id is not None and line.adjustment_id != _pk(adjustment_id):
            raise errors.adjustment_line_not_found()
        _lock_open(line.adjustment_id)
        line.expected_qty = None
        line.counted_qty = None
        line.difference_qty = None
        line.unit_cost = None
        line.cause_code = None
        line.note = None
        line.state = AdjustmentLineState.NOT_COUNTED
        line.touched_by = actor
        line.touched_at = timezone.now()
        line.save()
    return line


def cancel(actor: Any, adjustment_id: Any, reason: Any = None) -> StockAdjustment:
    """Cancel an open sheet: manager/admin, lines kept, final, never posted (ADR 0025 §3).

    A cancelled sheet consumes no number: the sequence is allocated only inside a successful
    post, so work that was never posted leaves no gap (PRD §9). Cancelling an already-final
    sheet is the `not_open` 409 rather than a silent no-op.
    """
    require_role(actor, *ADJUSTMENT_ROLES)
    cleaned_reason = validation.clean_note(reason)
    pk = _pk(adjustment_id)
    with transaction.atomic():
        adjustment = _lock_open(pk)
        adjustment.state = AdjustmentState.CANCELLED
        adjustment.cancelled_by = actor
        adjustment.cancelled_at = timezone.now()
        adjustment.cancel_reason = cleaned_reason
        adjustment.version += 1
        adjustment.save(
            update_fields=["state", "cancelled_by", "cancelled_at", "cancel_reason", "version"]
        )
    return adjustment


def preview(actor: Any, adjustment_id: Any) -> AdjustmentPreview:
    """The posting confirmation: every line's figures and every blocker, writing nothing (§3).

    Manager/admin only (A8, spec §7) and read-only. The arithmetic is `_plan`, the same function
    `post` validates with, so the numbers the manager approves are the numbers the post applies.
    """
    require_role(actor, *ADJUSTMENT_ROLES)
    adjustment = (
        StockAdjustment.objects.prefetch_related("lines__product__category")
        .filter(pk=_pk(adjustment_id))
        .first()
    )
    if adjustment is None:
        raise errors.adjustment_not_found()
    if adjustment.state != AdjustmentState.OPEN:
        raise errors.not_open(adjustment)
    return _plan(adjustment)


def post(actor: Any, adjustment_id: Any, idempotency_key: str | None = None) -> StockAdjustment:
    """Post the sheet in one transaction, or refuse it in full (spec §4, ADR 0019).

    Manager/admin only. The header is locked, at least one line must be `COUNTED`, and **every**
    blocker is collected before the first write, so a sheet with two bad lines names both. Then,
    per line in `product_id` order: a zero difference writes nothing; a loss consumes FIFO
    oldest-first and writes one movement per layer; a gain applies the guarded on-hand update and
    creates one layer at the line's stated cost. Only then is `next_number('adjustment')`
    drawn, so a refused or cancelled sheet leaves no gap (PRD §9).

    `Idempotency-Key` under `inventory.adjustment` makes a replayed submit return the document
    the first submission posted and write no second movement (PRD §1.3, ADR 0018).
    """
    require_role(actor, *ADJUSTMENT_ROLES)
    pk = _pk(adjustment_id)
    if idempotency_key is None:
        return _post(actor, pk)

    proof = idempotency.fingerprint(actor=actor, payload={"adjustment": pk})
    with idempotency.guard(ADJUSTMENT_POST_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return claim.result(StockAdjustment)
        adjustment = _post(actor, pk)
        claim.complete(adjustment)
    return adjustment


def report(
    date_from: Any = None,
    date_to: Any = None,
    *,
    cause: Any = None,
    product_id: Any = None,
    direction: Any = None,
    page: Any = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> AdjustmentReport:
    """The variance report: `POSTED` documents only, summary by cause plus one page of lines (§3).

    The range is two shop-local days (`from` starts at the first day's local midnight, `to` ends
    at the midnight after the last), so a 23:40 local post lands in that local day rather than in
    tomorrow's UTC bucket (A10, README §4). Rows are non-zero differences — a zero difference is
    a confirmation, not a variance (ADR 0023 §2) — and each row's value is read back from the
    movements the post wrote, so a loss is what its layers cost and a gain is the stated cost.

    The summary is computed over the whole filtered period, not the page, so the strip and the
    list can never disagree; `causes` carries all six codes, zero included.
    """
    start, end = _shop_range(date_from, date_to)
    rows = _report_queryset(start, end, cause=cause, product_id=product_id, direction=direction)
    ordered = list(rows.order_by("adjustment__posted_at", "adjustment_id", "product_id"))
    page_number = validation.clean_page(page)
    offset = (page_number - 1) * page_size
    count = len(ordered)
    return AdjustmentReport(
        summary=_summary_of(ordered),
        count=count,
        page=page_number,
        page_size=page_size,
        pages=-(-count // page_size),
        results=tuple(_report_line(row) for row in ordered[offset : offset + page_size]),
    )


# ------------------------------------------------------------------------------------ internals


def _seeded_products(kind: str, category_id: int | None):
    """The active stocked products a new sheet starts with, by name (PRD §6, decision A7)."""
    if kind == AdjustmentScope.NONE:
        return Product.objects.none()
    rows = Product.objects.filter(kind=Product.Kind.STOCKED, is_active=True)
    if kind == AdjustmentScope.CATEGORY:
        rows = rows.filter(category_id=category_id)
    return rows.order_by("name", "pk").only("pk")


def _lock_open(pk: int) -> StockAdjustment:
    """Lock one document and refuse unless it is `OPEN`; a missing id is the API's 404 (§3)."""
    adjustment = StockAdjustment.objects.select_for_update().filter(pk=pk).first()
    if adjustment is None:
        raise errors.adjustment_not_found()
    if adjustment.state != AdjustmentState.OPEN:
        raise errors.not_open(adjustment)
    return adjustment


def _current_open_sheet() -> StockAdjustment:
    """Re-read the winning sheet after a lost insert race, under a locking read (§3, A5).

    A locking read sees the latest committed row even under REPEATABLE READ, which a plain read
    would not once this transaction's snapshot was taken before the winner committed.
    """
    adjustment = (
        StockAdjustment.objects.select_for_update()
        .filter(state=AdjustmentState.OPEN)
        .select_related("started_by")
        .first()
    )
    if adjustment is None:
        raise RuntimeError("the one-open unique index fired but no open sheet is visible")
    return adjustment


def _clean_scope(scope: Any) -> tuple[str, int | None]:
    """`{kind, category_id?}` (or a bare kind) → a validated `(kind, category_id)` pair (§6)."""
    if isinstance(scope, str):
        kind_raw, category_raw = scope, None
    elif isinstance(scope, Mapping):
        unknown = sorted(set(scope) - {"kind", "category_id"})
        if unknown:
            raise _field_error(unknown[0], "This field cannot be set on a scope.")
        kind_raw, category_raw = scope.get("kind"), scope.get("category_id")
    else:
        raise _field_error("scope", "Choose ALL, CATEGORY or NONE.")

    kind = "" if kind_raw is None else str(kind_raw).strip().upper()
    if kind not in AdjustmentScope.values:
        raise _field_error("scope", "Choose ALL, CATEGORY or NONE.")

    if kind != AdjustmentScope.CATEGORY:
        if not _blank(category_raw):
            raise _field_error("scope_category", "Only a CATEGORY scope names a category.")
        return kind, None

    if _blank(category_raw):
        raise _field_error("scope_category", "Choose the category to count.")
    category_pk = _int_id(category_raw, "scope_category", "Choose a category that exists.")
    if not Category.objects.filter(pk=category_pk).exists():
        raise _field_error("scope_category", "Choose a category that exists.")
    return kind, category_pk


def _clean_cause(value: Any, field: str, *, required: bool) -> str | None:
    """One of the six cause codes, case- and separator-insensitively (`count_error` works)."""
    if _blank(value):
        if required:
            raise _field_error(field, "Choose a cause code.")
        return None
    text = " ".join(str(value).strip().upper().replace("_", " ").split())
    if text not in AdjustmentCause.values:
        raise _field_error(
            field,
            "Choose one of BROKEN, MISSING, EXPIRED, SAMPLE, COUNT ERROR or OTHER.",
        )
    return text


def _clean_direction(value: Any) -> str | None:
    """The report's `GAIN`/`LOSS` filter, or `None` for both (PRD §13)."""
    if _blank(value):
        return None
    chosen = str(value).strip().upper()
    if chosen not in DIRECTION_FILTERS:
        raise _field_error("direction", "Choose GAIN or LOSS.")
    return chosen


def _clean_state(value: Any) -> str | None:
    """The list's `state` filter: `OPEN`, `POSTED` or `CANCELLED`, or `None` for all (§6)."""
    if _blank(value):
        return None
    chosen = str(value).strip().upper()
    if chosen not in AdjustmentState.values:
        raise _field_error("state", "Choose OPEN, POSTED or CANCELLED.")
    return chosen


def _shop_range(date_from: Any, date_to: Any) -> tuple[datetime | None, datetime | None]:
    """Two shop-local days as one half-open UTC range (README §4, ADR 0025 A10)."""
    from eixnpos.apps.app_settings.services import shop_day_bounds

    start = None if _blank(date_from) else shop_day_bounds(_as_day(date_from, "from"))[0]
    end = None if _blank(date_to) else shop_day_bounds(_as_day(date_to, "to"))[1]
    return start, end


def _as_day(value: Any, field: str) -> date:
    """A `date` or `YYYY-MM-DD` string as a day; a datetime is reduced to its shop day."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return validation.clean_day(value, field)


def _report_queryset(
    start: datetime | None,
    end: datetime | None,
    *,
    cause: Any,
    product_id: Any,
    direction: Any,
):
    """The report's rows: posted variance lines with their movement-read value (§3, A10)."""
    rows = StockAdjustmentLine.objects.filter(adjustment__state=AdjustmentState.POSTED)
    rows = rows.exclude(difference_qty__isnull=True).exclude(difference_qty=0)
    rows = rows.select_related("adjustment__posted_by", "product")
    if start is not None:
        rows = rows.filter(adjustment__posted_at__gte=start)
    if end is not None:
        rows = rows.filter(adjustment__posted_at__lt=end)
    if not _blank(cause):
        rows = rows.filter(cause_code=_clean_cause(cause, "cause", required=True))
    if not _blank(product_id):
        rows = rows.filter(product_id=_int_id(product_id, "product", "Choose a product."))
    chosen = _clean_direction(direction)
    if chosen == DIRECTION_GAIN:
        rows = rows.filter(difference_qty__gt=0)
    elif chosen == DIRECTION_LOSS:
        rows = rows.filter(difference_qty__lt=0)

    movement_value = (
        StockMovement.objects.filter(
            source_type=Source.ADJUSTMENT,
            source_id=OuterRef("adjustment_id"),
            product_id=OuterRef("product_id"),
        )
        .values("product_id")
        .annotate(
            total=Sum(
                F("qty_delta") * F("unit_cost"),
                output_field=DecimalField(max_digits=20, decimal_places=6),
            )
        )
        .values("total")
    )
    return rows.annotate(
        value=Coalesce(
            Subquery(movement_value, output_field=DecimalField(max_digits=20, decimal_places=6)),
            Decimal("0"),
        )
    )


def _summary_of(rows: list[StockAdjustmentLine]) -> dict[str, Any]:
    """Lost, found, net and one row per cause over the filtered period (PRD §13, A10)."""
    lost_qty = sum((-row.difference_qty for row in rows if row.difference_qty < 0), Decimal("0"))
    found_qty = sum((row.difference_qty for row in rows if row.difference_qty > 0), Decimal("0"))
    lost_value = sum((-row.value for row in rows if row.difference_qty < 0), Decimal("0"))
    found_value = sum((row.value for row in rows if row.difference_qty > 0), Decimal("0"))

    causes: list[dict[str, str | None]] = []
    for cause in AdjustmentCause.values:
        matching = [row for row in rows if row.cause_code == cause]
        causes.append(
            {
                "cause_code": cause,
                "qty": str(
                    quantize_quantity(sum((row.difference_qty for row in matching), Decimal("0")))
                ),
                "value": str(quantize_money(sum((row.value for row in matching), Decimal("0")))),
            }
        )
    return {
        "lost": {
            "qty": str(quantize_quantity(lost_qty)),
            "value": str(quantize_money(lost_value)),
        },
        "found": {
            "qty": str(quantize_quantity(found_qty)),
            "value": str(quantize_money(found_value)),
        },
        "net": {
            "qty": str(quantize_quantity(found_qty - lost_qty)),
            "value": str(quantize_money(found_value - lost_value)),
        },
        "causes": causes,
    }


def _report_line(row: StockAdjustmentLine) -> AdjustmentReportLine:
    """One variance row: the document, the product, the measurement and its ledger value."""
    adjustment = row.adjustment
    assert adjustment.number is not None  # POSTED documents always carry one
    return AdjustmentReportLine(
        line_id=row.pk,
        adjustment_id=adjustment.pk,
        reference=reference(adjustment.number) or "",
        posted_at=adjustment.posted_at,
        product_id=row.product_id,
        sku=row.product.sku,
        name=row.product.name,
        cause_code=row.cause_code,
        expected_qty=row.expected_qty,
        counted_qty=row.counted_qty,
        difference_qty=row.difference_qty,
        unit_cost=row.unit_cost,
        value=quantize_money(row.value),
        operator_id=adjustment.posted_by_id,
        operator_name=adjustment.posted_by.display_name,
    )


# ----------------------------------------------------------------------- preview and posting


def _plan(adjustment: StockAdjustment) -> AdjustmentPreview:
    """Every line's revealed figures and every blocker, in the shape the 422 carries (§4)."""
    lines = sorted(adjustment.lines.all(), key=lambda line: (line.product.name, line.product_id))
    previews: list[AdjustmentPreviewLine] = []
    blockers: list[dict[str, Any]] = []
    counted = 0
    net_qty = Decimal("0")
    net_value: Decimal | None = Decimal("0")

    for line in lines:
        on_hand = line.product.on_hand_qty
        line_blockers: list[dict[str, Any]] = []
        if line.state == AdjustmentLineState.COUNTED:
            counted += 1
            net_qty += line.difference_qty or Decimal("0")
            line_blockers = _line_blockers(line, on_hand)
            value = _line_value(line)
            if value is None:
                net_value = None
            elif net_value is not None:
                net_value += value
        else:
            value = None
        blockers.extend(line_blockers)
        previews.append(
            AdjustmentPreviewLine(
                line_id=line.pk,
                product_id=line.product_id,
                sku=line.product.sku,
                name=line.product.name,
                state=line.state,
                expected_qty=line.expected_qty,
                counted_qty=line.counted_qty,
                difference_qty=line.difference_qty,
                unit_cost=line.unit_cost,
                unit_cost_hint=_prefill_cost(line.product),
                value=value,
                blockers=tuple(line_blockers),
            )
        )

    if not counted:
        header = errors.nothing_counted()
        blockers.insert(0, {"code": header.code, "message": header.message, "line_id": None})

    return AdjustmentPreview(
        id=adjustment.pk,
        reference=reference(adjustment.number),
        lines=tuple(previews),
        counted=counted,
        not_counted=len(previews) - counted,
        net_qty=quantize_quantity(net_qty),
        net_value=None if net_value is None else quantize_money(net_value),
        blockers=tuple(blockers),
    )


def _line_value(line: StockAdjustmentLine) -> Decimal | None:
    """One counted line's ledger value: stated cost on a gain, consumed-layer cost on a loss."""
    delta = line.difference_qty or Decimal("0")
    if delta == 0:
        return Decimal("0")
    if delta > 0:
        return None if line.unit_cost is None else quantize_money(delta * line.unit_cost)
    return -_loss_cost(line.product_id, -delta)


def _loss_cost(product_id: int, qty: Decimal) -> Decimal:
    """What consuming ``qty`` would take from the layers, oldest first (§3, A4).

    The same order `consume_fifo` takes; the preview reads it without locking, which is safe
    because it writes nothing — the post re-plans under the transaction's locks.
    """
    layers = FifoLayer.objects.filter(product_id=product_id, qty_remaining__gt=0).order_by(
        "received_at", "pk"
    )
    total = Decimal("0")
    remaining = qty
    for layer in layers:
        if remaining <= 0:
            break
        take = min(layer.qty_remaining, remaining)
        total += take * layer.unit_cost
        remaining -= take
    return quantize_money(total)


def _prefill_cost(product: Product) -> Decimal | None:
    """The cost hint of ADR 0020 §1: newest remaining layer, else the catalog cost."""
    layer = (
        FifoLayer.objects.filter(product_id=product.pk, qty_remaining__gt=0)
        .order_by("-received_at", "-pk")
        .first()
    )
    return layer.unit_cost if layer is not None else product.cost_price


def _line_blockers(line: StockAdjustmentLine, on_hand: Decimal) -> list[dict[str, Any]]:
    """Every reason this counted line cannot post, as the 422's `details.lines[]` rows (§4)."""
    delta = line.difference_qty or Decimal("0")
    if delta == 0:
        return []

    blocks: list[dict[str, Any]] = []
    if not line.cause_code:
        blocks.append(_blocker(errors.cause_required(line.product), line, on_hand))
    elif delta > 0 and line.cause_code in LEAVING_CAUSES:
        blocks.append(
            _blocker(errors.cause_direction(line.product, line.cause_code), line, on_hand)
        )

    if delta > 0:
        if line.unit_cost is None:
            blocks.append(_blocker(errors.cost_required(line.product), line, on_hand))
        if not FifoLayer.objects.filter(product_id=line.product_id).exists():
            blocks.append(_blocker(errors.opening_stock_required(line.product), line, on_hand))
    elif on_hand + delta < 0:
        shortfall = errors.insufficient_stock(line.product, -delta, on_hand)
        blocks.append(_blocker(shortfall, line, on_hand))
    return blocks


def _blocker(rule: errors.BusinessRule, line: StockAdjustmentLine, on_hand: Decimal) -> dict:
    """One blocker in the §4 shape: product, counted quantity, current on-hand and the delta."""
    return {
        "code": rule.code,
        "message": rule.message,
        "line_id": line.pk,
        "product_id": line.product_id,
        "product": f"{line.product.sku} {line.product.name}",
        "counted_qty": None if line.counted_qty is None else str(line.counted_qty),
        "on_hand_qty": str(on_hand),
        "delta": None if line.difference_qty is None else str(line.difference_qty),
    }


def _post(actor: Any, pk: int) -> StockAdjustment:
    """The posting transaction itself; callers have checked the role and own any idempotency."""
    with transaction.atomic():
        adjustment = StockAdjustment.objects.select_for_update().filter(pk=pk).first()
        if adjustment is None:
            raise errors.adjustment_not_found()
        if adjustment.state != AdjustmentState.OPEN:
            raise errors.not_open(adjustment)

        lines = list(
            StockAdjustmentLine.objects.select_related("product")
            .filter(adjustment_id=pk, state=AdjustmentLineState.COUNTED)
            .order_by("product_id")
        )
        if not lines:
            raise errors.nothing_counted()

        blockers: list[dict[str, Any]] = []
        for line in lines:
            blockers.extend(_line_blockers(line, line.product.on_hand_qty))
        if blockers:
            raise errors.adjustment_blocked(blockers)

        posted_at = timezone.now()
        for line in lines:
            delta = line.difference_qty or Decimal("0")
            if delta == 0:
                continue
            note = _movement_note(line)
            source = (Source.ADJUSTMENT, adjustment.pk)
            if delta < 0:
                services.consume_fifo(
                    line.product_id, -delta, source, actor, at=posted_at, note=note
                )
            else:
                assert line.unit_cost is not None  # `_line_blockers` refused a costless gain
                services.apply_stock_delta(
                    line.product_id,
                    delta,
                    source,
                    line.unit_cost,
                    operator=actor,
                    note=note,
                )
                FifoLayer.objects.create(
                    product_id=line.product_id,
                    qty_received=delta,
                    qty_remaining=delta,
                    unit_cost=line.unit_cost,
                    received_at=posted_at,
                    source_type=Source.ADJUSTMENT,
                    source_id=adjustment.pk,
                )

        adjustment.number = next_number("adjustment")
        adjustment.state = AdjustmentState.POSTED
        adjustment.posted_by = actor
        adjustment.posted_at = posted_at
        adjustment.version += 1
        adjustment.save(update_fields=["number", "state", "posted_by", "posted_at", "version"])
    return adjustment


def _movement_note(line: StockAdjustmentLine) -> str | None:
    """The ledger row's explanation: the line's cause code, then its note (PRD data rules).

    `COUNT ERROR` plus `case crushed` reads as ``COUNT ERROR — CASE CRUSHED``; the column is 500
    characters, so an over-long note is cut rather than refused at post time.
    """
    parts: list[str] = []
    if line.cause_code:
        parts.append(line.cause_code)
    if line.note:
        parts.append(line.note)
    return " — ".join(parts)[:500] or None


# ------------------------------------------------------------------------------------ plumbing


def _pk(target: Any) -> int:
    """The id of a model instance or an int; a missing one is a 404."""
    if isinstance(target, StockAdjustment) or isinstance(target, StockAdjustmentLine):
        return target.pk
    if isinstance(target, int) and not isinstance(target, bool):
        return target
    raw = getattr(target, "pk", None)
    if raw is None:
        raw = getattr(target, "id", None)
    try:
        return int(raw)
    except TypeError, ValueError:
        raise errors.adjustment_not_found() from None


def _int_id(value: Any, field: str, message: str) -> int:
    """An id from a payload, accepting a model instance; anything else is a field error."""
    raw = getattr(value, "pk", None)
    if raw is None:
        raw = getattr(value, "id", value)
    if isinstance(raw, bool):
        raise _field_error(field, message)
    try:
        return int(raw)
    except TypeError, ValueError:
        raise _field_error(field, message) from None


def _field_error(field: str, message: str) -> ValidationError:
    """A one-field DRF refusal in the shape the envelope renders as ``error.fields``."""
    return ValidationError({field: [message]})


def _blank(value: Any) -> bool:
    """True when a payload value means "not supplied": `None` or a whitespace-only string."""
    return value is None or (isinstance(value, str) and not value.strip())


__all__ = [
    "ADJUSTMENT_POST_SCOPE",
    "ADJUSTMENT_ROLES",
    "DIRECTION_FILTERS",
    "DIRECTION_GAIN",
    "DIRECTION_LOSS",
    "LEAVING_CAUSES",
    "AdjustmentLineRead",
    "AdjustmentPreview",
    "AdjustmentPreviewLine",
    "AdjustmentReport",
    "AdjustmentReportLine",
    "AdjustmentSummary",
    "cancel",
    "count",
    "get_adjustment",
    "page",
    "post",
    "preview",
    "read_lines",
    "reference",
    "report",
    "reset",
    "start",
    "summary_of",
]
