"""FIFO consumption, restore and the guarded delta (spec §3, PRD §3.2-§3.5).

The §9 acceptance rows this file owns are **FIFO order**, **Insufficient stock**, **Restore** and
the guarded half of **Negative stock**. Each test asserts the ledger and the layers *after* the
call, not only the return value: the point of the kernel is that the four places a stock change
touches — `qty_remaining`, `StockMovement`, `on_hand_qty` and the version — agree afterwards.
"""

from datetime import timedelta
from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory import errors, services
from eixnpos.apps.inventory.models import FifoLayer, Product, Source, StockMovement

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)


def make_actor() -> User:
    username = f"stockist{next(_seq)}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
    )


def make_product(on_hand: str = "0") -> Product:
    return Product.objects.create(
        sku=f"gen-{next(_seq):04d}",
        name="GREEN TEA",
        kind=Product.Kind.STOCKED,
        tax_category=TaxCategory.objects.get(name="STANDARD"),
        on_hand_qty=Decimal(on_hand),
    )


def make_layer(product, qty: str, cost: str, *, received_at=None, source_id=None):
    return FifoLayer.objects.create(
        product=product,
        qty_received=Decimal(qty),
        qty_remaining=Decimal(qty),
        unit_cost=Decimal(cost),
        received_at=received_at or timezone.now(),
        source_type=Source.OPENING_STOCK,
        source_id=source_id,
    )


# ---------------------------------------------------------------------------------- FIFO order


def test_consume_takes_the_oldest_layer_first_and_splits_across_layers():
    """§9 "FIFO order": two layers at different costs are consumed oldest-first, split."""
    actor = make_actor()
    product = make_product(on_hand="8")
    now = timezone.now()
    older = make_layer(product, "3", "1.25", received_at=now - timedelta(hours=2))
    newer = make_layer(product, "5", "2.00", received_at=now - timedelta(hours=1))

    consumed = services.consume_fifo(product.pk, "5", (Source.SALE, 77), actor)

    assert [(row.layer_id, row.qty, row.unit_cost) for row in consumed] == [
        (older.pk, Decimal("3.000"), Decimal("1.25")),
        (newer.pk, Decimal("2.000"), Decimal("2.00")),
    ]
    older.refresh_from_db()
    newer.refresh_from_db()
    assert (older.qty_remaining, newer.qty_remaining) == (Decimal("0.000"), Decimal("3.000"))
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("3.000")

    movements = list(StockMovement.objects.filter(product=product).order_by("pk"))
    assert [(m.qty_delta, m.unit_cost, m.on_hand_after) for m in movements] == [
        (Decimal("-3.000"), Decimal("1.25"), Decimal("5.000")),
        (Decimal("-2.000"), Decimal("2.00"), Decimal("3.000")),
    ]
    assert all(m.source_type == Source.SALE and m.source_id == 77 for m in movements)
    assert all(m.operator == actor for m in movements)


def test_consume_orders_layers_by_received_at_then_id():
    """§3 step 1: `ORDER BY received_at, id` — the id breaks a tie deterministically."""
    actor = make_actor()
    product = make_product(on_hand="6")
    same = timezone.now()
    first = make_layer(product, "2", "1.00", received_at=same)
    second = make_layer(product, "2", "2.00", received_at=same)
    third = make_layer(product, "2", "3.00", received_at=same)

    consumed = services.consume_fifo(product.pk, "3", (Source.SALE, 1), actor)

    assert [row.layer_id for row in consumed] == [first.pk, second.pk]
    third.refresh_from_db()
    assert third.qty_remaining == Decimal("2.000")


# ---------------------------------------------------------------------------- insufficient stock


def test_insufficient_stock_is_refused_before_any_row_is_written():
    """§9 "Insufficient stock": larger than on-hand is rejected before any write (§3 step 3)."""
    actor = make_actor()
    product = make_product(on_hand="5")
    layer = make_layer(product, "5", "1.25")

    with pytest.raises(errors.BusinessRule) as info:
        services.consume_fifo(product.pk, "6", (Source.SALE, 9), actor)

    error = info.value
    assert error.code == errors.INSUFFICIENT_STOCK
    assert error.status_code == 422
    assert product.sku in error.message
    assert "1.000" in error.message  # the shortfall, named (the card's words)
    layer.refresh_from_db()
    assert layer.qty_remaining == Decimal("5.000")
    assert StockMovement.objects.filter(product=product).count() == 0
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("5.000")


def test_insufficient_stock_counts_every_layer_before_refusing():
    """The total across layers is what decides; two short layers do not each fail halfway."""
    actor = make_actor()
    product = make_product(on_hand="4")
    make_layer(product, "2", "1.00")
    make_layer(product, "2", "2.00")

    with pytest.raises(errors.BusinessRule):
        services.consume_fifo(product.pk, "5", (Source.SALE, 9), actor)

    assert StockMovement.objects.filter(product=product).count() == 0
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("4.000")


def test_assert_stockable_checks_the_batch_without_writing_anything():
    """§3 step 3 as Sales calls it: a covered batch passes, and the ledger is untouched."""
    product = make_product(on_hand="5")
    layer = make_layer(product, "5", "1.25")

    services.assert_stockable([(product.pk, "2"), (product.pk, "3")])

    layer.refresh_from_db()
    assert layer.qty_remaining == Decimal("5.000")
    assert StockMovement.objects.filter(product=product).count() == 0
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("5.000")


def test_assert_stockable_refuses_a_shortfall_naming_the_product_and_the_gap():
    """The refusal is the one a refused consumption gives: product, shortfall and figures."""
    product = make_product(on_hand="3")
    make_layer(product, "3", "1.25")

    with pytest.raises(errors.BusinessRule) as info:
        services.assert_stockable([(product.pk, "5")])

    error = info.value
    assert error.code == errors.INSUFFICIENT_STOCK
    assert error.fields["product_id"] == product.pk
    assert error.fields["shortfall"] == "2.000"
    assert product.sku in error.message


def test_assert_stockable_is_one_claim_per_product_across_the_batch():
    """Two lines of one product are one claim: 2 + 2 against 3 is short, though each line is not."""
    product = make_product(on_hand="3")
    make_layer(product, "3", "1.00")

    with pytest.raises(errors.BusinessRule) as info:
        services.assert_stockable([(product.pk, "2"), (product.pk, "2")])

    assert info.value.fields["qty"] == "4.000"
    assert info.value.fields["shortfall"] == "1.000"


def test_assert_stockable_refuses_an_unknown_product_as_the_models_own_missing_lookup():
    """A product that is gone is a 404, not a stock refusal (README §6)."""
    with pytest.raises(Product.DoesNotExist):
        services.assert_stockable([(999_999, "1")])


def test_assert_stockable_accepts_an_empty_batch():
    """A cart of nothing is Sales' refusal to make, not this check's (§3 step 2)."""
    services.assert_stockable([])


def test_a_quantity_that_is_not_positive_is_a_field_error_not_a_stock_refusal():
    """§3: only a positive quantity consumes; zero or negative is bad input (400)."""
    actor = make_actor()
    product = make_product()

    for qty in ("0", "-1"):
        with pytest.raises(ValidationError):
            services.consume_fifo(product.pk, qty, (Source.SALE, 1), actor)


# -------------------------------------------------------------------------------------- restore


def test_restore_creates_a_new_layer_at_the_captured_cost_and_leaves_the_old_one():
    """§9 "Restore": a void creates a new layer at the captured cost; old layers untouched."""
    actor = make_actor()
    product = make_product(on_hand="5")
    original = make_layer(product, "5", "1.25")
    services.consume_fifo(product.pk, "2", (Source.SALE, 40), actor)

    restored = services.restore_stock(product.pk, "2", "1.25", (Source.SALE_VOID, 41), actor)

    original.refresh_from_db()
    assert original.qty_remaining == Decimal("3.000")
    assert restored.pk != original.pk
    assert (restored.qty_received, restored.qty_remaining) == (
        Decimal("2.000"),
        Decimal("2.000"),
    )
    assert restored.unit_cost == Decimal("1.25")
    assert restored.source_type == Source.SALE_VOID and restored.source_id == 41

    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("5.000")
    (movement,) = StockMovement.objects.filter(product=product, source_type=Source.SALE_VOID)
    assert (movement.qty_delta, movement.on_hand_after) == (
        Decimal("2.000"),
        Decimal("5.000"),
    )


def test_restore_never_reincrements_an_old_layer_even_when_it_is_empty():
    """Decision I3: the layer may be consumed downstream; growing it would invent stock."""
    actor = make_actor()
    product = make_product(on_hand="2")
    original = make_layer(product, "2", "1.00")
    services.consume_fifo(product.pk, "2", (Source.SALE, 1), actor)

    services.restore_stock(product.pk, "2", "1.00", (Source.SALE_VOID, 2), actor)

    original.refresh_from_db()
    assert original.qty_remaining == Decimal("0.000")
    assert product.fifo_layers.count() == 2


def test_restore_requires_a_non_negative_cost_and_a_positive_quantity():
    """A layer is a quantity at a cost; neither can be absent or negative (§3)."""
    actor = make_actor()
    product = make_product()

    with pytest.raises(ValidationError):
        services.restore_stock(product.pk, "1", "-0.01", (Source.RETURN, 1), actor)
    with pytest.raises(ValidationError):
        services.restore_stock(product.pk, "0", "1.00", (Source.RETURN, 1), actor)


# ------------------------------------------------------------------------------ guarded delta


def test_a_gain_moves_on_hand_and_writes_one_movement_at_the_stated_cost():
    """A3's compare-and-set: a gain needs no floor, and the ledger records it once."""
    actor = make_actor()
    product = make_product(on_hand="2")

    changed = services.apply_stock_delta(
        product.pk, "3", (Source.ADJUSTMENT, 8), "1.50", operator=actor
    )

    assert changed.on_hand_qty == Decimal("5.000")
    assert changed.version == 2  # A3 bumps the version with the quantity
    (movement,) = StockMovement.objects.filter(product=product)
    assert (movement.qty_delta, movement.unit_cost, movement.on_hand_after) == (
        Decimal("3.000"),
        Decimal("1.50"),
        Decimal("5.000"),
    )


def test_a_loss_moves_on_hand_without_writing_a_second_movement():
    """A3 for a loss: the update moves the figure; `consume_fifo` owns the per-layer movements."""
    actor = make_actor()
    product = make_product(on_hand="5")

    changed = services.apply_stock_delta(product.pk, "-2", (Source.ADJUSTMENT, 8), operator=actor)

    assert changed.on_hand_qty == Decimal("3.000")
    assert StockMovement.objects.filter(product=product).count() == 0


def test_a_zero_delta_is_a_no_op_without_a_version_bump():
    """The adjustment skips a zero line; a no-op must not make an open form stale."""
    actor = make_actor()
    product = make_product(on_hand="5")

    changed = services.apply_stock_delta(product.pk, "0", (Source.ADJUSTMENT, 8), operator=actor)

    assert changed.on_hand_qty == Decimal("5.000")
    assert changed.version == 1
    assert StockMovement.objects.filter(product=product).count() == 0


def test_the_guarded_update_refuses_a_decrement_below_zero_and_changes_nothing():
    """§9 "Negative stock", the service half: the zero-row update is the stock business error."""
    actor = make_actor()
    product = make_product(on_hand="2")

    with pytest.raises(errors.StockBelowZero) as info:
        services.apply_stock_delta(product.pk, "-3", (Source.ADJUSTMENT, 8), operator=actor)

    error = info.value
    assert error.code == errors.INSUFFICIENT_STOCK
    assert error.status_code == 422
    assert (error.product_id, error.on_hand_qty, error.delta) == (
        product.pk,
        Decimal("2.000"),
        Decimal("-3.000"),
    )
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("2.000")
    assert StockMovement.objects.filter(product=product).count() == 0


def test_the_source_pair_is_required_and_shaped_like_a_document():
    """§3: a movement is attributable; a bare string or a three-tuple is a programming error."""
    actor = make_actor()
    product = make_product()

    with pytest.raises(TypeError):
        services.consume_fifo(product.pk, "1", "SALE", actor)
    with pytest.raises(TypeError):
        services.restore_stock(product.pk, "1", "1.00", (Source.RETURN, 1, 2), actor)
