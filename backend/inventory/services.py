"""Core repack service: validates a pair, computes direction/ratio/quantities
server-side, and writes one ``Repack`` + two ``StockMovement`` rows atomically.

Everything a view needs to create a repack lives here so the DRF view stays thin
and the transactional/locking behavior is unit-testable independently of HTTP.

Domain failures are raised as :class:`RepackError` carrying a stable machine ``code``
plus a human ``message``; the view translates them to HTTP 400 with the
``{"detail": ..., "code": ...}`` body the frontend already surfaces. A concurrent
stock conflict surfaces as ``IntegrityError`` and the view translates it to HTTP 409.
"""

import secrets
from decimal import InvalidOperation, ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from rest_framework import serializers

from products.models import Product
from products.pricing import suggested_price_from_cost
from .fifo import FIFOError, add_lot, allocate_fifo, apply_fifo
from .models import REPACK_LOCATION, Repack, StockMovement


class RepackError(Exception):
    """A domain validation failure with a stable machine ``code``.

    ``field`` is optional; when set the message is emitted as a field error dict
    ``{field: [message]}`` (used for ``sku_required`` so the frontend can attach it
    to the right row). Otherwise the response is the shared
    ``{"detail": message, "code": code}`` body.
    """

    def __init__(self, message, code, field=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.field = field


#: Whole-unit quantity/direction bounds (mirrors the adjustment bounds).
REPACK_QTY_MIN = 1
REPACK_QTY_MAX = 1_000_000

#: Largest per-unit amount a repack may carry (the ``DecimalField(12, 2)`` limit).
REPACK_MONEY_MAX = Decimal('9999999999.99')
CENTS = Decimal('0.01')


def _validated_money_input(value, field, label):
    """Normalise an optional operator-supplied per-unit amount, or ``None``.

    ``None``/absent means "derive the default". Anything else must be a finite,
    non-negative decimal with at most two fraction digits that fits the monetary
    column. The serializer enforces the same rules up front; this is the domain
    backstop for callers that reach the service directly, so an invalid amount
    can never be written.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        raise RepackError(
            f'{label} must be a decimal amount.',
            code=f'invalid_{field}', field=field,
        )
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise RepackError(
            f'{label} must be a decimal amount.',
            code=f'invalid_{field}', field=field,
        )
    if not amount.is_finite() or amount < 0 or amount > REPACK_MONEY_MAX:
        raise RepackError(
            f'{label} must be between 0 and {REPACK_MONEY_MAX}.',
            code=f'invalid_{field}', field=field,
        )
    if amount.quantize(CENTS, rounding=ROUND_HALF_UP) != amount:
        raise RepackError(
            f'{label} cannot have more than 2 decimal places.',
            code=f'invalid_{field}', field=field,
        )
    return amount


def generate_reference():
    """Return a unique repack reference: ``RP-`` + 12 uppercase hex chars.

    12 hex chars give a negligible collision chance; the unique DB index on
    ``Repack.reference`` is the last-resort guard and the caller retries on the
    rare collision (see :func:`_insert_with_reference_retry`).
    """
    return 'RP-' + secrets.token_hex(6).upper()


def _resolve_pair(source, target):
    """Derive direction and ratio from the stored pair, never from the client.

    Returns ``(direction, ratio)`` or raises ``RepackError('not_a_repack_pair')``.
    Split is checked first: a both-ways pair (source.unit_product == target and
    target.unit_product == source) is an invalid configuration that only a
    serializer-bypass could produce, and is treated as not a valid direct link
    (OQ-10) rather than somehow being both.
    """
    if source.pk == target.pk:
        raise RepackError(
            'Source and target cannot be the same product.',
            code='same_product',
        )
    if source.unit_product_id == target.id:
        return Repack.Direction.SPLIT, source.units_per_pack
    if target.unit_product_id == source.id:
        return Repack.Direction.MERGE, target.units_per_pack
    raise RepackError(
        'The selected products are not a configured repack pair.',
        code='not_a_repack_pair',
    )


def _validate_products(source, target, direction):
    """Every product-level guard required before stock moves (R4.9, R4.10, R4.22)."""
    for label, product in (('source', source), ('target', target)):
        if product.non_stock:
            raise RepackError(
                f'Non-stock products cannot be repacked ({label} SKU {product.sku or ""}).',
                code='invalid_repack',
            )
        if not product.active:
            raise RepackError(
                f'Inactive products cannot be repacked ({label} SKU {product.sku or ""}).',
                code='invalid_repack',
            )
        if not product.sku or not product.sku.strip():
            raise RepackError(
                f'{label.capitalize()} product must have an SKU to record a repack.',
                code='sku_required',
                field='source_product' if label == 'source' else 'target_product',
            )


def perform_repack(*, source_product, target_product, source_quantity, note, user,
                   child_unit_cost=None, child_selling_price=None):
    """Create one repack atomically.

    ``source_product``/``target_product`` are validated ``Product`` instances and
    ``source_quantity`` an ``int`` already bounded to ``1..1_000_000`` by the
    serializer; this function re-checks the pair invariants against the *locked*
    rows (the source of truth at write time) so a mapping change or a rival repack
    cannot slip through even if the serializer saw a stale value.

    ``child_unit_cost``/``child_selling_price`` are the optional operator
    overrides for the *target* (child) lot's per-unit cost and shelf price.

    * Omitted cost → the consumed FIFO value divided by the produced quantity.
    * Omitted price → the margin-derived shelf price of the effective cost,
      rounded up to the next nickel.
    * A supplied price is stored verbatim (no nickel rounding).

    Returns the created :class:`Repack` (with movements accessible via
    ``source_movement``/``target_movement``).

    Raises:
        RepackError: a domain failure (no rows written).
        IntegrityError: a concurrent stock conflict (checked in the view -> 409).
    """
    with transaction.atomic():
        # Lock both product rows in ascending pk order so a concurrent split/merge
        # on the same pair never deadlocks (R4.16). Unknown ids return 400 as a
        # field error at the serializer; this is a defensive second look.
        ids = sorted({source_product.pk, target_product.pk})
        products = list(
            Product.objects.select_for_update().filter(pk__in=ids).order_by('pk')
        )
        by_id = {p.pk: p for p in products}
        source = by_id.get(source_product.pk)
        target = by_id.get(target_product.pk)
        if source is None or target is None:
            raise serializers.ValidationError(
                'A repack product no longer exists.'
            )

        direction, ratio = _resolve_pair(source, target)
        _validate_products(source, target, direction)

        # Operator-supplied per-unit amounts are validated before any write, so an
        # invalid amount can never leave a partial repack behind (R5.4).
        child_unit_cost = _validated_money_input(
            child_unit_cost, 'child_unit_cost', 'Child unit cost'
        )
        child_selling_price = _validated_money_input(
            child_selling_price, 'child_selling_price', 'Child selling price'
        )

        if ratio is None or not (REPACK_QTY_MIN <= ratio <= REPACK_QTY_MAX):
            raise RepackError(
                'The pack mapping is not properly configured for this pair.',
                code='not_a_repack_pair',
            )

        # Direction-specific arithmetic (R1.3/R1.4), validated before any write.
        if direction == Repack.Direction.SPLIT:
            target_quantity = source_quantity * ratio
            if target_quantity > REPACK_QTY_MAX:
                raise RepackError(
                    f'Computed target quantity {target_quantity} exceeds the '
                    f'allowed maximum of {REPACK_QTY_MAX}.',
                    code='target_quantity_too_large',
                )
        else:  # merge
            remainder = source_quantity % ratio
            if remainder != 0:
                raise RepackError(
                    f'{source_quantity} is not an exact multiple of {ratio} '
                    f'(remainder {remainder}). Select a whole multiple to merge.',
                    code='remainder_not_allowed',
                )
            target_quantity = source_quantity // ratio

        # Stock sufficiency (R4.1) against the locked on-hand; message states the
        # current (never negative) on-hand.
        if source.quantity < source_quantity:
            raise RepackError(
                f'Insufficient stock: only {source.quantity} units of '
                f'{source.sku} are on hand.',
                code='insufficient_stock',
            )

        try:
            reference = _insert_with_reference_retry(
                source, target, direction, source_quantity, target_quantity, ratio,
                note, user,
                child_unit_cost=child_unit_cost,
                child_selling_price=child_selling_price,
            )
        except FIFOError as exc:
            raise RepackError(str(exc), code='stock_changed')
        repack = Repack.objects.get(reference=reference)

        # Report accurate resulting on-hand after the F() updates.
        source.refresh_from_db(fields=['quantity'])
        target.refresh_from_db(fields=['quantity'])
        return repack


def _insert_with_reference_retry(
    source, target, direction, source_quantity, target_quantity, ratio, note, user,
    child_unit_cost=None, child_selling_price=None,
):
    """Create the two movements then the Repack row, retrying a rare reference
    collision.

    The movements are created before the Repack row because ``Repack`` holds
    non-null FKs to both of them (reversing the order would need nullable FKs;
    R3.1). Each attempt runs inside its own nested savepoint, so a uniqueness
    failure rolls back that attempt's partial rows and on-hand updates before the
    next attempt re-reads fresh on-hand (OQ-14). At most 3 retries, then the
    ``IntegrityError`` propagates to the view's 409 handler.

    Retries are confined to the ``Repack.reference`` unique violation (N2). A
    stock CHECK violation (concurrent stock race) or any other integrity error
    is *not* a reference collision, so it is not masked by retrying doomed
    writes — it surfaces immediately as the 409 the view reports.
    """
    for attempt in range(4):
        reference = generate_reference()
        try:
            # A savepoint per attempt: an IntegrityError here rolls back only this
            # attempt's writes while the outer transaction keeps the product locks.
            with transaction.atomic():
                _write_rows(
                    source, target, direction, source_quantity, target_quantity,
                    ratio, note, user, reference,
                    child_unit_cost=child_unit_cost,
                    child_selling_price=child_selling_price,
                )
                return reference
        except IntegrityError as exc:
            if attempt == 3 or not _is_reference_unique_violation(exc):
                raise


def _is_reference_unique_violation(exc):
    """True only when ``exc`` is a unique-constraint failure on Repack.reference.

    ``Repack.reference`` is the sole retryable collision. On PostgreSQL the
    constraint name is exposed via ``exc.__cause__.diag.constraint_name``; on
    SQLite the message names the column. Everything else (e.g. the ``stock``
    quantity CHECK violation) returns False so the caller stops retrying.
    """

    # PostgreSQL: the psycopg error carries the diagnostic constraint name.
    cause = getattr(exc, '__cause__', None)
    diag = getattr(cause, 'diag', None)
    constraint = getattr(diag, 'constraint_name', None)
    if constraint:
        return constraint == 'inventory_repack_reference_key'

    # SQLite backend: integrity messages read ``UNIQUE constraint failed:
    # inventory_repack.reference``.
    message = exc.args[0] if exc.args else ''
    return 'UNIQUE constraint failed: inventory_repack.reference' in message


def _write_rows(
    source, target, direction, source_quantity, target_quantity, ratio, note, user,
    reference, child_unit_cost=None, child_selling_price=None,
):
    """Write the two movements, the target lot and the Repack row.

    The effective per-unit cost is the operator's ``child_unit_cost`` when
    supplied, else the consumed FIFO value spread over the produced units. The
    effective shelf price is the operator's ``child_selling_price`` when
    supplied (verbatim), else the margin-derived price of the effective cost
    rounded up to the next nickel. Both are persisted on the target
    ``CostLayer`` and mirrored onto ``Product.cost``/``Product.price`` so a
    later sale of the produced units prices and costs correctly.
    """
    source_old = source.quantity
    target_old = target.quantity

    repack_out_delta = -source_quantity
    repack_in_delta = target_quantity

    # A repack consumes the source FIFO (oldest batch first) and opens one new
    # target lot worth exactly what the converted units cost. Legacy stock with
    # no lot coverage falls back to the product's last known unit cost, so a
    # repack still values the output rather than failing after an upgrade.
    allocation = allocate_fifo(source, source_quantity, fallback_cost=source.cost)
    default_unit_cost = (
        allocation.total_value / Decimal(target_quantity)
    ).quantize(CENTS, rounding=ROUND_HALF_UP)
    effective_unit_cost = (
        default_unit_cost if child_unit_cost is None else child_unit_cost
    )
    # A supplied price is an operator decision and is stored verbatim; only the
    # derived price is rounded up to the nickel.
    effective_selling_price = (
        suggested_price_from_cost(effective_unit_cost, target.markup_margin)
        if child_selling_price is None
        else child_selling_price
    )

    src_move = StockMovement.objects.create(
        product=source,
        movement_type='repack_out',
        quantity=repack_out_delta,
        cost=allocation.unit_cost,
        reference=reference,
        note=f'Repack {source.sku} x{source_quantity} to {target.sku} x{target_quantity} ({ratio}/pack)',
        adjusted_by=user,
        old_on_hand=source_old,
        new_on_hand=source_old + repack_out_delta,
    )
    apply_fifo(allocation, movement=src_move)
    tgt_move = StockMovement.objects.create(
        product=target,
        movement_type='repack_in',
        quantity=repack_in_delta,
        cost=effective_unit_cost,
        reference=reference,
        note=f'Repack {target.sku} x{target_quantity} from {source.sku} x{source_quantity} ({ratio}/pack)',
        adjusted_by=user,
        old_on_hand=target_old,
        new_on_hand=target_old + repack_in_delta,
    )
    add_lot(
        target, target_quantity, effective_unit_cost,
        reference=reference, received_at=timezone.now(),
        retail_price=effective_selling_price,
    )

    # The target product's last-known values follow the lot it just gained, so a
    # sale of these units costs and prices them correctly instead of leaving the
    # child at its pre-repack (often zero) price. This mirrors the receive path,
    # which updates Product.cost/price from the batch it stored.
    target.cost = effective_unit_cost
    target.price = effective_selling_price
    target.save(update_fields=['cost', 'price'])

    Repack.objects.create(
        reference=reference,
        location=REPACK_LOCATION,
        direction=direction,
        source_product=source,
        source_sku=source.sku,
        source_quantity=source_quantity,
        target_product=target,
        target_sku=target.sku,
        target_quantity=target_quantity,
        units_per_pack=ratio,
        performed_by=user,
        note=note,
        source_movement=src_move,
        target_movement=tgt_move,
    )
