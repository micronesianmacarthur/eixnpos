"""FIFO cost-lot consumption and valuation.

``CostLayer`` rows are receiving lots: each records the quantity received, the
unit cost paid, and how much of the batch is still on hand (``remaining``).
Stock issues consume lots first-in-first-out: the oldest lot (by
``received_at``, ties broken by insertion id) is drained before a younger one,
and a single issue may split across several lots.

The weighted unit cost of the consumed units is what the issue is booked at:
it becomes ``SaleLine.unit_cost`` (which ``sales/summary.py`` reads for COGS)
and the ``StockMovement.cost`` of the ledger row. Each lot's contribution is
persisted as a :class:`~inventory.models.CostConsumption` row, so the COGS can
be traced back to the exact batches that funded it.

Only stock products have lots; non-stock products never reach this module.
Products whose on-hand predates lot tracking (or was changed before lots
existed) have no lot to fund part of an issue. Those uncovered units are
valued at the fallback unit cost (the sale line's own cost snapshot, else the
product's last known ``Product.cost``) rather than failing the issue: the
per-product on-hand check remains the oversell guard, and lots never go
negative. That keeps an upgrade from blocking checkout while every unit that
*does* have a lot is still costed oldest-first.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import F
from django.utils import timezone

from .models import CostConsumption, CostLayer

CENTS = Decimal('0.01')


class FIFOError(Exception):
    """A FIFO consumption failure (invalid input or a lot bookkeeping race)."""


@dataclass(frozen=True)
class LotTake:
    """The part of one lot a single issue consumes."""

    layer: CostLayer
    quantity: int
    unit_cost: Decimal

    @property
    def value(self) -> Decimal:
        return self.unit_cost * self.quantity


@dataclass(frozen=True)
class FIFOAllocation:
    """How one issue splits across lots, and what it costs.

    ``takes`` is empty when no lot could fund any unit (legacy stock).
    ``uncovered_quantity`` counts units valued at ``fallback_unit_cost``
    because no lot remained; it is zero for a fully lot-funded issue.
    """

    product: object
    quantity: int
    takes: tuple[LotTake, ...]
    unit_cost: Decimal
    total_value: Decimal
    uncovered_quantity: int = 0
    fallback_unit_cost: Decimal = Decimal('0.00')

    @property
    def used_fallback(self) -> bool:
        """True when at least part of the issue had no lot to draw on."""
        return self.uncovered_quantity > 0


def _cents(value) -> Decimal:
    # ``Product.cost`` is nullable (a non-stock product's unit cost is
    # optional), and every caller passes it through here. Treat a missing cost
    # as zero — the same reading ``price_from_cost`` gives it — so a stock
    # product whose cost was never recorded cannot crash an allocation.
    if value is None:
        return Decimal('0.00')
    return Decimal(value).quantize(CENTS, rounding=ROUND_HALF_UP)


def plan_from_layers(product, quantity, layers, *, fallback_cost=None) -> FIFOAllocation:
    """Allocate ``quantity`` units across ``layers`` (already FIFO-ordered).

    Pure: no database writes, so it is the unit-testable core of the
    algorithm. ``layers`` may be any objects exposing ``remaining`` and
    ``unit_cost``.
    """
    quantity = int(quantity)
    if quantity < 0:
        raise FIFOError('Cannot consume a negative quantity from cost lots.')
    if quantity == 0:
        return FIFOAllocation(product, 0, (), Decimal('0.00'), Decimal('0.00'))

    fallback = _cents(product.cost if fallback_cost is None else fallback_cost)

    takes: list[LotTake] = []
    total_value = Decimal('0.00')
    needed = quantity
    for layer in layers:
        if needed <= 0:
            break
        available = int(layer.remaining)
        if available <= 0:
            continue
        take = min(needed, available)
        takes.append(LotTake(layer=layer, quantity=take, unit_cost=layer.unit_cost))
        total_value += layer.unit_cost * take
        needed -= take

    uncovered = needed
    if uncovered:
        total_value += fallback * uncovered

    total_value = _cents(total_value)
    unit_cost = _cents(total_value / Decimal(quantity))
    return FIFOAllocation(
        product=product,
        quantity=quantity,
        takes=tuple(takes),
        unit_cost=unit_cost,
        total_value=total_value,
        uncovered_quantity=uncovered,
        fallback_unit_cost=fallback,
    )


def allocate_fifo(product, quantity, *, fallback_cost=None, lock=True) -> FIFOAllocation:
    """Read the product's un-consumed lots in FIFO order and plan an issue.

    ``lock=True`` row-locks the lots for the caller's transaction (all callers
    already hold the product row lock), so two concurrent issues cannot both
    spend the same remaining units. No writes happen here; call
    :func:`apply_fifo` once the stock movement row exists.
    """
    lots = CostLayer.objects.filter(product=product, remaining__gt=0)
    if lock:
        lots = lots.select_for_update()
    # Explicit ordering (not just Meta.ordering) keeps the FIFO tiebreak
    # deterministic even if the model ordering is ever changed.
    layers = list(lots.order_by('received_at', 'id'))
    return plan_from_layers(product, quantity, layers, fallback_cost=fallback_cost)


def apply_fifo(allocation: FIFOAllocation, *, sale_line=None, movement=None) -> None:
    """Decrement the allocated lots and record their consumption rows.

    Must run inside the same transaction as the stock movement and the
    caller's product lock. A conditional UPDATE (``remaining__gte=take``)
    refuses to overdraw a lot even if a rival writer slipped past the locks;
    the database CHECK on ``remaining`` is the final guard.
    """
    for take in allocation.takes:
        updated = CostLayer.objects.filter(
            pk=take.layer.pk, remaining__gte=take.quantity
        ).update(remaining=F('remaining') - take.quantity)
        if not updated:
            raise FIFOError(
                'A cost lot changed concurrently; please retry.'
            )
        # Keep the caller's in-memory lot in step with the database so tests
        # and follow-on logic don't read a stale remaining.
        take.layer.remaining = int(take.layer.remaining) - take.quantity
        CostConsumption.objects.create(
            layer=take.layer,
            sale_line=sale_line,
            movement=movement,
            quantity=take.quantity,
            unit_cost=take.unit_cost,
        )


def consume_fifo(product, quantity, *, fallback_cost=None, sale_line=None,
                 movement=None, lock=True) -> FIFOAllocation:
    """Allocate and immediately apply a FIFO issue (convenience wrapper)."""
    allocation = allocate_fifo(
        product, quantity, fallback_cost=fallback_cost, lock=lock
    )
    apply_fifo(allocation, sale_line=sale_line, movement=movement)
    return allocation


def add_lot(product, quantity, unit_cost, *, reference='', received_at=None,
            receipt_line=None, retail_price=None) -> CostLayer:
    """Create a new batch of ``quantity`` units at ``unit_cost``.

    Used by every path that puts stock back into lot-tracked inventory without
    a receiving document: a positive count adjustment, the target of a repack,
    and the restock on a refund/void reversal. ``retail_price`` records the
    price the batch was valued at when the caller knows one (a repack's
    effective child selling price); it stays null for paths that only know a
    cost.
    """
    quantity = int(quantity)
    if quantity <= 0:
        raise FIFOError('A cost lot must contain at least one unit.')
    return CostLayer.objects.create(
        product=product,
        quantity=quantity,
        remaining=quantity,
        unit_cost=_cents(unit_cost),
        retail_price=None if retail_price is None else _cents(retail_price),
        received_at=received_at or timezone.now(),
        source_reference=reference or '',
        receipt_line=receipt_line,
    )


def inventory_value(product) -> Decimal:
    """Current valuation of ``product``'s on-hand, from its remaining lots."""
    total = Decimal('0.00')
    for remaining, unit_cost in CostLayer.objects.filter(
        product=product
    ).values_list('remaining', 'unit_cost'):
        total += unit_cost * remaining
    return _cents(total)
