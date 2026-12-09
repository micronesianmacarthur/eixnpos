"""Repack: §5's mappings, the server-computed preview and the one-transaction execution.

Every acceptance row the card names for repack is exercised through `inventory.services` — the
same door a view or a script uses — so a passing test is a statement about the contract. The §9
row this file owns is **Repack** (cost remainder recorded, child cost rounds half-up, mapping
cycle rejected) together with the card's extra rows: the second parent is refused, a reverse
repack consumes the child and creates the parent layer, and insufficient stock is refused before
any write. §9's **Repack preview** row is here too: the preview is server-computed, read-only,
and the numbers it shows are the numbers the execution writes.
"""

from datetime import timedelta
from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory import errors, services
from eixnpos.apps.inventory.models import (
    Category,
    Direction,
    FifoLayer,
    Product,
    RepackMapping,
    Source,
    StockMovement,
)
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)


def make_actor(role: str = "CASHIER") -> User:
    username = f"packer{next(_seq)}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_manager() -> User:
    return make_actor("MANAGER")


def make_product(name: str, *, on_hand: str = "0", **overrides) -> Product:
    values = {
        "sku": f"gen-{next(_seq):04d}",
        "name": name,
        "kind": Product.Kind.STOCKED,
        "tax_category": TaxCategory.objects.get(name="STANDARD"),
        "cost_price": Decimal("1.00"),
        "retail_price": Decimal("2.00"),
        "on_hand_qty": Decimal(on_hand),
    }
    values.update(overrides)
    return Product.objects.create(**values)


def stocked(name: str, layers: list[tuple[str, str]], **overrides) -> Product:
    """A product whose on-hand equals its layers, each older than the next (FIFO order)."""
    total = sum((Decimal(qty) for qty, _ in layers), Decimal("0"))
    product = make_product(name, on_hand=str(total), **overrides)
    base = timezone.now() - timedelta(hours=len(layers))
    for index, (qty, cost) in enumerate(layers):
        FifoLayer.objects.create(
            product=product,
            qty_received=Decimal(qty),
            qty_remaining=Decimal(qty),
            unit_cost=Decimal(cost),
            received_at=base + timedelta(minutes=index),
            source_type=Source.OPENING_STOCK,
            source_id=None,
        )
    return product


def mapping_for(manager: User, parent: Product, child: Product, ratio: str = "20") -> RepackMapping:
    return services.create_mapping(manager, parent.pk, ratio, child_id=child.pk)


def refused(call) -> BusinessRule:
    with pytest.raises(BusinessRule) as info:
        call()
    return info.value


# ------------------------------------------------------------------------------------- mapping


def test_linking_an_existing_child_changes_none_of_its_stock_cost_or_history():
    """PRD §4.2: linking is non-destructive — one mapping row, the child untouched."""
    manager = make_manager()
    parent = stocked("PACK", [("10", "2.00")])
    child = stocked("PIECE", [("40", "0.10")])
    before = (child.on_hand_qty, child.cost_price, child.retail_price, child.version)

    mapping = mapping_for(manager, parent, child, "20")

    assert (mapping.parent_id, mapping.child_id, mapping.ratio) == (
        parent.pk,
        child.pk,
        Decimal("20.000"),
    )
    child.refresh_from_db()
    assert (child.on_hand_qty, child.cost_price, child.retail_price, child.version) == before
    assert FifoLayer.objects.filter(product=child).count() == 1
    assert StockMovement.objects.filter(product=child).count() == 0


def test_a_mapping_can_create_its_child_product_inline():
    """PRD §4.2: 'Create new child' writes a stocked catalogue row and the mapping together."""
    manager = make_manager()
    parent = stocked("PACK", [("10", "2.00")])
    category = Category.objects.create(name="BEVERAGES")

    mapping = services.create_mapping(
        manager,
        parent.pk,
        "12",
        child={
            "name": "CAN",
            "category": category.pk,
            "cost_price": "0.25",
            "retail_price": "0.50",
            "min_stock_level": "6",
        },
    )

    child = mapping.child
    assert child.kind == Product.Kind.STOCKED
    assert child.is_active is True
    assert child.name == "CAN"
    assert child.category_id == category.pk
    assert child.sku == f"bvr-{child.pk:04d}"
    assert (child.cost_price, child.retail_price) == (Decimal("0.25"), Decimal("0.50"))
    assert child.min_stock_level == Decimal("6.000")
    assert mapping.ratio == Decimal("12.000")


def test_defining_a_mapping_is_manager_or_admin_only():
    """PRD §4.5: mapping definition is manager/admin; a cashier is refused with a 403."""
    cashier = make_actor()
    parent = stocked("PACK", [("1", "1.00")])
    child = stocked("PIECE", [])

    with pytest.raises(PermissionDenied):
        services.create_mapping(cashier, parent.pk, "10", child_id=child.pk)
    assert RepackMapping.objects.count() == 0


def test_a_child_cannot_have_a_second_parent():
    """PRD §4.2: v1 allows exactly one parent per child, checked under the child's row lock."""
    manager = make_manager()
    first_parent = stocked("PACK A", [("1", "1.00")])
    second_parent = stocked("PACK B", [("1", "1.00")])
    child = stocked("PIECE", [])
    mapping_for(manager, first_parent, child)

    error = refused(
        lambda: services.create_mapping(manager, second_parent.pk, "10", child_id=child.pk)
    )

    assert error.code == errors.REPACK_CHILD_ALREADY_MAPPED
    assert error.fields == {"child_id": child.pk, "parent_id": first_parent.pk}
    assert RepackMapping.objects.count() == 1


def test_a_mapping_cycle_is_refused_but_a_chain_is_allowed():
    """PRD §4.2: chains are fine, loops are not; a product cannot map to itself either."""
    manager = make_manager()
    a = stocked("BULK A", [("1", "1.00")])
    b = stocked("BULK B", [])
    c = stocked("BULK C", [])

    mapping_for(manager, a, b)
    mapping_for(manager, b, c)

    assert refused(lambda: services.create_mapping(manager, c.pk, "10", child_id=a.pk)).code == (
        errors.REPACK_CYCLE
    )
    assert refused(lambda: services.create_mapping(manager, a.pk, "10", child_id=a.pk)).code == (
        errors.REPACK_CYCLE
    )
    assert RepackMapping.objects.count() == 2


def test_the_same_parent_child_pair_is_refused_as_a_conflict():
    """§1's UNIQUE(parent, child): a second row for the pair is a 409, not a duplicate."""
    manager = make_manager()
    parent = stocked("PACK", [("1", "1.00")])
    child = stocked("PIECE", [])
    mapping_for(manager, parent, child)

    error = refused(lambda: services.create_mapping(manager, parent.pk, "24", child_id=child.pk))

    assert error.code == errors.REPACK_MAPPING_EXISTS
    assert error.status_code == 409


def test_mapping_targets_must_exist_be_stocked_and_be_active():
    """PRD §4.2: the child shall be active; a non-stock product has no stock to convert."""
    manager = make_manager()
    parent = stocked("PACK", [("1", "1.00")])
    non_stock = make_product("SERVICE", kind=Product.Kind.NON_STOCK)
    archived = stocked("OLD PIECE", [])
    services.archive_product(manager, archived, "Discontinued")

    assert refused(
        lambda: services.create_mapping(manager, non_stock.pk, "10", child_id=parent.pk)
    ).code == (errors.PRODUCT_NOT_STOCKED)
    assert refused(
        lambda: services.create_mapping(manager, parent.pk, "10", child_id=non_stock.pk)
    ).code == (errors.PRODUCT_NOT_STOCKED)
    assert refused(
        lambda: services.create_mapping(manager, parent.pk, "10", child_id=archived.pk)
    ).code == (errors.PRODUCT_ARCHIVED)
    with pytest.raises(ValidationError) as missing:
        services.create_mapping(manager, 999999, "10", child_id=parent.pk)
    assert "parent" in missing.value.detail


def test_a_mapping_takes_exactly_one_child_and_a_positive_ratio():
    """The service's inputs: one of child/child_id, and a ratio that is 3dp and > 0."""
    manager = make_manager()
    parent = stocked("PACK", [("1", "1.00")])
    child = stocked("PIECE", [])

    with pytest.raises(ValidationError) as info:
        services.create_mapping(manager, parent.pk, "10")
    assert "child" in info.value.detail
    with pytest.raises(ValidationError) as both:
        services.create_mapping(manager, parent.pk, "10", child_id=child.pk, child={"name": "X"})
    assert "child" in both.value.detail
    for bad in ("0", "-1"):
        with pytest.raises(ValidationError) as ratio:
            services.create_mapping(manager, parent.pk, bad, child_id=child.pk)
        assert "ratio" in ratio.value.detail
    mapping = services.create_mapping(manager, parent.pk, "2.5", child_id=child.pk)
    assert mapping.ratio == Decimal("2.500")


# ------------------------------------------------------------------------------------- preview


def test_preview_reports_the_layers_the_cost_and_both_sides_on_hand():
    """§9 'Repack preview': server-computed, and the execution writes exactly these numbers."""
    manager = make_manager()
    parent = stocked("PACK", [("3", "2.00"), ("5", "2.50")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child)
    older, newer = FifoLayer.objects.filter(product=parent).order_by("received_at", "pk")

    plan = services.preview_repack(make_actor(), mapping.pk, "4", "forward")

    assert plan.blockers == ()
    assert plan.direction == Direction.FORWARD
    assert plan.qty_parent == Decimal("4.000")
    assert plan.qty_child == Decimal("80.000")
    assert [(row.layer_id, row.qty, row.unit_cost) for row in plan.consumed] == [
        (older.pk, Decimal("3.000"), Decimal("2.00")),
        (newer.pk, Decimal("1.000"), Decimal("2.50")),
    ]
    assert plan.consumed_total_cost == Decimal("8.50")
    assert plan.created == services.RepackLayerDTO(None, Decimal("80.000"), Decimal("0.11"))
    assert plan.destination_unit_cost == Decimal("0.11")
    assert plan.remainder == Decimal("-0.30")
    assert (plan.parent_on_hand_after, plan.child_on_hand_after) == (
        Decimal("4.000"),
        Decimal("80.000"),
    )

    layer = services.execute_repack(make_actor(), mapping.pk, "4", "forward")

    assert (layer.qty_received, layer.unit_cost) == (
        plan.created.qty,
        plan.created.unit_cost,
    )
    assert FifoLayer.objects.filter(product=parent, qty_remaining__gt=0).count() == 1
    parent.refresh_from_db()
    child.refresh_from_db()
    assert (parent.on_hand_qty, child.on_hand_qty) == (
        plan.parent_on_hand_after,
        plan.child_on_hand_after,
    )


def test_preview_writes_nothing():
    """The preview is read-only: no layer, movement or on-hand changes."""
    manager = make_manager()
    parent = stocked("PACK", [("5", "2.00")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child)

    services.preview_repack(make_actor(), mapping.pk, "2", "FORWARD")

    assert FifoLayer.objects.count() == 1
    assert StockMovement.objects.count() == 0
    parent.refresh_from_db()
    child.refresh_from_db()
    assert (parent.on_hand_qty, child.on_hand_qty) == (Decimal("5.000"), Decimal("0"))


def test_preview_switching_direction_swaps_which_side_is_consumed():
    """PRD §4.7: switching direction swaps the consumed side; the mapping is the same row."""
    manager = make_manager()
    parent = stocked("PACK", [("5", "2.00")])
    child = stocked("PIECE", [("100", "0.10")])
    mapping = mapping_for(manager, parent, child)

    forward = services.preview_repack(make_actor(), mapping.pk, "1", "FORWARD")
    reverse = services.preview_repack(make_actor(), mapping.pk, "1", "REVERSE")

    assert forward.source_qty == Decimal("1.000")
    assert forward.qty_child == Decimal("20.000")
    assert forward.consumed[0].layer_id == FifoLayer.objects.get(product=parent).pk
    assert reverse.source_qty == Decimal("20.000")
    assert reverse.qty_child == Decimal("20.000")
    assert reverse.consumed[0].layer_id == FifoLayer.objects.get(product=child).pk
    assert reverse.consumed[0].qty == Decimal("20.000")
    assert (reverse.parent_on_hand_after, reverse.child_on_hand_after) == (
        Decimal("6.000"),
        Decimal("80.000"),
    )


def test_preview_reports_every_blocker_instead_of_raising():
    """PRD §4.7: no mapping, zero quantity and insufficient stock all disable Confirm."""
    manager = make_manager()
    parent = stocked("PACK", [("1", "2.00")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child)

    none = services.preview_repack(make_actor(), None, "1", "FORWARD")
    assert [row.code for row in none.blockers] == [errors.REPACK_NO_MAPPING]
    assert none.mapping_id is None and none.parent is None

    zero = services.preview_repack(make_actor(), mapping.pk, "0", "FORWARD")
    assert [row.code for row in zero.blockers] == [errors.REPACK_ZERO_QUANTITY]
    assert zero.blockers[0].field == "qty"

    short = services.preview_repack(make_actor(), mapping.pk, "2", "FORWARD")
    assert [row.code for row in short.blockers] == [errors.INSUFFICIENT_STOCK]
    assert short.blockers[0].message.startswith(f"{parent.sku} {parent.name} has 1.000 on hand")
    assert short.created is None and short.destination_unit_cost is None

    services.archive_product(manager, child, "Discontinued")
    archived = services.preview_repack(make_actor(), mapping.pk, "1", "FORWARD")
    assert [row.code for row in archived.blockers] == [errors.PRODUCT_ARCHIVED]


def test_preview_reports_a_ratio_that_swallows_the_quantity():
    """A 3dp ratio can turn a 3dp quantity into nothing; the preview says so before any write."""
    manager = make_manager()
    parent = stocked("PACK", [("1", "1.00")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child, "0.001")

    plan = services.preview_repack(make_actor(), mapping.pk, "0.001", "FORWARD")

    assert [row.code for row in plan.blockers] == [errors.REPACK_QTY_TOO_SMALL]
    assert plan.qty_child == Decimal("0.000")
    assert refused(
        lambda: services.execute_repack(make_actor(), mapping.pk, "0.001", "FORWARD")
    ).code == (errors.REPACK_QTY_TOO_SMALL)


# ----------------------------------------------------------------------------------- execution


def test_forward_repack_consumes_fifo_and_creates_one_child_layer():
    """§5: consume parent FIFO, one child layer at the propagated cost, on-hand both sides."""
    manager = make_manager()
    actor = make_actor()
    parent = stocked("PACK", [("3", "2.00"), ("5", "2.50")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child)

    layer = services.execute_repack(actor, mapping.pk, "4", "FORWARD")

    assert (layer.qty_received, layer.qty_remaining) == (Decimal("80.000"), Decimal("80.000"))
    assert layer.unit_cost == Decimal("0.11")
    assert layer.source_type == Source.REPACK_CREATE
    assert layer.source_id == mapping.pk

    moves = list(StockMovement.objects.filter(source_id=mapping.pk).order_by("pk"))
    assert [move.source_type for move in moves] == [
        Source.REPACK_CONSUME,
        Source.REPACK_CONSUME,
        Source.REPACK_CREATE,
    ]
    assert [move.qty_delta for move in moves] == [
        Decimal("-3.000"),
        Decimal("-1.000"),
        Decimal("80.000"),
    ]
    assert [move.unit_cost for move in moves] == [
        Decimal("2.00"),
        Decimal("2.50"),
        Decimal("0.11"),
    ]
    assert moves[-1].note == "remainder -0.3"
    assert moves[-1].on_hand_after == Decimal("80.000")
    assert len({move.at for move in moves}) == 1, "one execution shares one instant"
    assert all(move.operator == actor for move in moves)

    parent.refresh_from_db()
    child.refresh_from_db()
    assert parent.on_hand_qty == Decimal("4.000")
    assert child.on_hand_qty == Decimal("80.000")
    assert list(
        FifoLayer.objects.filter(product=parent).values_list("qty_remaining", flat=True)
    ) == [
        Decimal("0.000"),
        Decimal("4.000"),
    ]


def test_the_rounding_remainder_is_recorded_not_dropped():
    """PRD §3.3: the cost the 2dp unit cannot carry is written into the movement's note."""
    manager = make_manager()
    parent = stocked("PACK", [("0.013", "200.10")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child, "200")

    layer = services.execute_repack(make_actor(), mapping.pk, "0.013", "FORWARD")

    assert (layer.qty_received, layer.unit_cost) == (Decimal("2.600"), Decimal("1.00"))
    movement = StockMovement.objects.get(source_type=Source.REPACK_CREATE, source_id=mapping.pk)
    assert movement.note == "remainder 0.0013"


def test_the_child_unit_cost_rounds_half_up():
    """§9 'Repack': 1.005 per unit is money at 2dp, so it stores 1.01, not 1.00."""
    manager = make_manager()
    parent = stocked("PACK", [("0.500", "2.01")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child, "2")

    plan = services.preview_repack(make_actor(), mapping.pk, "0.5", "FORWARD")
    layer = services.execute_repack(make_actor(), mapping.pk, "0.5", "FORWARD")

    assert plan.consumed_total_cost == Decimal("1.005")
    assert layer.unit_cost == Decimal("1.01")
    assert plan.remainder == Decimal("-0.005")
    assert StockMovement.objects.get(source_type=Source.REPACK_CREATE).note == "remainder -0.005"


def test_reverse_repack_consumes_the_child_and_creates_the_parent_layer():
    """PRD §4.4: the mirror image — oldest child layers first, one parent layer at total/packs."""
    manager = make_manager()
    parent = stocked("PACK", [])
    child = stocked("PIECE", [("40", "0.10"), ("20", "0.15")])
    mapping = mapping_for(manager, parent, child)

    layer = services.execute_repack(make_actor(), mapping.pk, "2", "REVERSE")

    assert (layer.qty_received, layer.unit_cost) == (Decimal("2.000"), Decimal("2.00"))
    assert layer.source_type == Source.REPACK_CREATE
    parent.refresh_from_db()
    child.refresh_from_db()
    assert (parent.on_hand_qty, child.on_hand_qty) == (Decimal("2.000"), Decimal("20.000"))
    assert list(
        FifoLayer.objects.filter(product=child).values_list("qty_remaining", flat=True)
    ) == [
        Decimal("0.000"),
        Decimal("20.000"),
    ]
    moves = list(StockMovement.objects.filter(source_id=mapping.pk).order_by("pk"))
    assert [(move.qty_delta, move.unit_cost) for move in moves] == [
        (Decimal("-40.000"), Decimal("0.10")),
        (Decimal("2.000"), Decimal("2.00")),
    ]
    assert moves[-1].note == "remainder 0"


def test_insufficient_stock_is_refused_before_any_write():
    """PRD §3.5/§4.5: a short source is a 422, and no layer, movement or on-hand changes."""
    manager = make_manager()
    parent = stocked("PACK", [("1", "2.00")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child)

    error = refused(lambda: services.execute_repack(make_actor(), mapping.pk, "2", "FORWARD"))

    assert error.code == errors.INSUFFICIENT_STOCK
    assert error.fields["shortfall"] == "1.000"
    assert FifoLayer.objects.filter(source_type=Source.REPACK_CREATE).count() == 0
    assert StockMovement.objects.count() == 0
    parent.refresh_from_db()
    child.refresh_from_db()
    assert (parent.on_hand_qty, child.on_hand_qty) == (Decimal("1.000"), Decimal("0"))


def test_execution_is_idempotent_under_its_scope():
    """PRD §4.5: a replayed submission writes one layer; a different body under the key is 409."""
    manager = make_manager()
    actor = make_actor()
    parent = stocked("PACK", [("10", "2.00")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child)

    first = services.execute_repack(actor, mapping.pk, "1", "FORWARD", idempotency_key="repack-1")
    replay = services.execute_repack(actor, mapping.pk, "1", "FORWARD", idempotency_key="repack-1")

    assert replay.pk == first.pk
    assert FifoLayer.objects.filter(source_type=Source.REPACK_CREATE).count() == 1
    assert StockMovement.objects.filter(source_type=Source.REPACK_CONSUME).count() == 1
    parent.refresh_from_db()
    assert parent.on_hand_qty == Decimal("9.000")

    reused = refused(
        lambda: services.execute_repack(
            actor, mapping.pk, "2", "FORWARD", idempotency_key="repack-1"
        )
    )
    assert reused.code == "idempotency_key_reused"


def test_any_active_account_can_execute_a_repack():
    """PRD §4.5: execution is available to all logged-in users, cashier included."""
    manager = make_manager()
    parent = stocked("PACK", [("5", "2.00")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child)

    layer = services.execute_repack(make_actor("CASHIER"), mapping.pk, "1", "FORWARD")

    assert layer.unit_cost == Decimal("0.10")
    child.refresh_from_db()
    assert child.on_hand_qty == Decimal("20.000")


def test_execution_needs_an_existing_mapping_and_a_real_direction():
    """A missing mapping is a refusal, never an implicit one; a third direction is a 400."""
    manager = make_manager()
    parent = stocked("PACK", [("5", "2.00")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child)

    assert refused(lambda: services.execute_repack(make_actor(), None, "1", "FORWARD")).code == (
        errors.REPACK_NO_MAPPING
    )
    assert refused(lambda: services.execute_repack(make_actor(), 999999, "1", "FORWARD")).code == (
        errors.REPACK_MAPPING_NOT_FOUND
    )
    with pytest.raises(ValidationError) as info:
        services.execute_repack(make_actor(), mapping.pk, "1", "SIDEWAYS")
    assert "direction" in info.value.detail


def test_an_archived_product_cannot_be_repacked():
    """PRD §1.4: archived products stay resolvable on old records but leave every stock flow."""
    manager = make_manager()
    parent = stocked("PACK", [("5", "2.00")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child)
    services.archive_product(manager, parent, "Discontinued")

    error = refused(lambda: services.execute_repack(make_actor(), mapping.pk, "1", "FORWARD"))

    assert error.code == errors.PRODUCT_ARCHIVED
    assert StockMovement.objects.count() == 0


# ------------------------------------------------------------------------------------- history


def test_repack_history_reads_one_row_per_execution_with_its_cost_summary():
    """PRD §13: direction, mapping, quantities, operator, at and the cost summary, newest first."""
    manager = make_manager()
    actor = make_actor()
    parent = stocked("PACK", [("10", "2.00")])
    child = stocked("PIECE", [("100", "0.10")])
    mapping = mapping_for(manager, parent, child)

    services.execute_repack(actor, mapping.pk, "4", "FORWARD")
    services.execute_repack(actor, mapping.pk, "2", "REVERSE")

    page = services.repack_history()

    assert page["count"] == 2
    assert set(page) == {"count", "page", "page_size", "pages", "results"}
    newest, oldest = page["results"]
    assert newest.direction == Direction.REVERSE
    assert (newest.qty_parent, newest.qty_child) == (Decimal("2.000"), Decimal("40.000"))
    assert newest.destination_unit_cost == Decimal("2.00")
    assert newest.consumed_total_cost == Decimal("4.00")
    assert newest.consumed[0].qty == Decimal("40.000")
    assert newest.remainder == Decimal("0")
    assert (newest.parent_id, newest.child_id, newest.ratio) == (
        parent.pk,
        child.pk,
        Decimal("20.000"),
    )
    assert newest.operator_id == actor.pk
    assert newest.operator_name == actor.display_name

    assert oldest.direction == Direction.FORWARD
    assert (oldest.qty_parent, oldest.qty_child) == (Decimal("4.000"), Decimal("80.000"))
    assert oldest.consumed_total_cost == Decimal("8.00")
    assert oldest.destination_unit_cost == Decimal("0.10")
    assert [row.qty for row in oldest.consumed] == [Decimal("4.000")]

    only_forward = services.repack_history(direction="forward")
    assert [row.direction for row in only_forward["results"]] == [Direction.FORWARD]
    assert len(services.repack_history(product_id=parent.pk)["results"]) == 2
    assert len(services.repack_history(mapping_id=mapping.pk)["results"]) == 2
    assert len(services.repack_history(operator_id=actor.pk)["results"]) == 2
    assert len(services.repack_history(since=timezone.now() - timedelta(minutes=5))["results"]) == 2
    assert services.repack_history(until=timezone.now() - timedelta(minutes=5))["count"] == 0


def test_repack_history_is_one_row_per_layer_split_and_names_the_remainder():
    """A repack that splits across layers is still one execution with one cost summary."""
    manager = make_manager()
    parent = stocked("PACK", [("3", "2.00"), ("5", "2.50")])
    child = stocked("PIECE", [])
    mapping = mapping_for(manager, parent, child)

    services.execute_repack(make_actor(), mapping.pk, "4", "FORWARD")

    (row,) = services.repack_history()["results"]
    assert [(layer.qty, layer.unit_cost) for layer in row.consumed] == [
        (Decimal("3.000"), Decimal("2.00")),
        (Decimal("1.000"), Decimal("2.50")),
    ]
    assert row.consumed_total_cost == Decimal("8.50")
    assert row.destination_unit_cost == Decimal("0.11")
    assert row.remainder == Decimal("-0.30")
