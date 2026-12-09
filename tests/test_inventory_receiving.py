"""Receiving: §4's one transaction, the master-update rule and the owner contribution (PRD §2, §6).

Every acceptance row the card names for receiving is exercised through
`inventory.services.post_receiving` — the same door a view or a script uses — so a passing test is
a statement about the contract. The §9 rows this file owns are **Receiving atomicity**, **Update
master** and the receiving half of **Archived product**; the concurrency row lives in
`tests/test_inventory_receiving_concurrency.py` because it needs a second connection.
"""

from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth import get_user_model
from rest_framework.exceptions import ValidationError

from eixnpos.apps.app_settings.models import StoreSettings, TaxCategory
from eixnpos.apps.inventory import errors, services
from eixnpos.apps.inventory.models import (
    Category,
    FifoLayer,
    InventoryAuditEntry,
    OwnerContribution,
    Product,
    ReceivingLine,
    ReceivingRecord,
    SettlementApplication,
    Source,
    StockMovement,
)
from eixnpos.apps.suppliers import errors as supplier_errors
from eixnpos.apps.suppliers import services as suppliers
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)


def make_actor() -> User:
    username = f"receiver{next(_seq)}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
    )


def make_supplier(name: str | None = None):
    return suppliers.create(make_actor(), {"name": name or f"SUPPLIER {next(_seq)}"})


def make_product(**overrides) -> Product:
    values = {
        "sku": f"gen-{next(_seq):04d}",
        "name": "TEST PRODUCT",
        "kind": Product.Kind.STOCKED,
        "tax_category": TaxCategory.objects.get(name="STANDARD"),
        "cost_price": Decimal("1.00"),
        "retail_price": Decimal("2.00"),
    }
    values.update(overrides)
    return Product.objects.create(**values)


def make_category(name: str | None = None) -> Category:
    return Category.objects.create(name=name or f"CATEGORY {next(_seq)}")


def post(actor: User, supplier, lines, idempotency_key=None, **header) -> ReceivingRecord:
    payload = {"supplier": supplier.pk}
    payload.update(header)
    return services.post_receiving(actor, payload, lines, idempotency_key)


def line(product: Product | None = None, **overrides) -> dict:
    values = {
        "product": product.pk if product is not None else None,
        "qty": "5",
        "unit_cost": "2.50",
        "retail_price": "4.00",
    }
    values.update(overrides)
    if values.get("product") is None:
        values.pop("product")
    return values


def refused(call) -> BusinessRule:
    with pytest.raises(BusinessRule) as info:
        call()
    return info.value


# ----------------------------------------------------------------------------------- the post


def test_receiving_writes_the_record_lines_layers_and_movements():
    """§4: one record, one immutable line, one RECEIVE layer and movement per line."""
    actor = make_actor()
    supplier = make_supplier()
    product = make_product()

    record = post(
        actor,
        supplier,
        [line(product, qty="5", unit_cost="2.50", retail_price="4.00", min_stock_level="2")],
        supplier_ref="INV-77",
    )

    assert record.supplier_id == supplier.pk
    assert record.supplier_ref == "INV-77"
    assert record.operator == actor
    (row,) = ReceivingLine.objects.filter(record=record)
    assert row.product == product
    assert (row.qty, row.unit_cost, row.retail_price) == (
        Decimal("5.000"),
        Decimal("2.50"),
        Decimal("4.00"),
    )
    assert row.update_master is True
    assert row.line_cost == Decimal("12.50")

    (layer,) = FifoLayer.objects.filter(product=product)
    assert (layer.qty_received, layer.qty_remaining) == (Decimal("5.000"), Decimal("5.000"))
    assert layer.unit_cost == Decimal("2.50")
    assert layer.source_type == Source.RECEIVE
    assert layer.source_id == record.pk

    (movement,) = StockMovement.objects.filter(product=product)
    assert movement.qty_delta == Decimal("5.000")
    assert movement.on_hand_after == Decimal("5.000")
    assert movement.unit_cost == Decimal("2.50")
    assert movement.source_type == Source.RECEIVE
    assert movement.source_id == record.pk
    assert movement.operator == actor

    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("5.000")


def test_a_new_product_line_creates_the_row_and_its_sku_from_the_category():
    """PRD §2.4, §2.7, §1.5: a new line creates the stocked product with the entered master."""
    actor = make_actor()
    supplier = make_supplier()
    category = make_category("BEVERAGES")

    record = post(
        actor,
        supplier,
        [
            {
                "name": "GREEN TEA",
                "category": category.pk,
                "qty": "3",
                "unit_cost": "1.20",
                "retail_price": "2.00",
                "min_stock_level": "1",
            }
        ],
    )

    product = Product.objects.get(receiving_lines__record=record)
    assert product.sku == f"bvr-{product.pk:04d}"
    assert product.name == "GREEN TEA"
    assert product.kind == Product.Kind.STOCKED
    assert product.category_id == category.pk
    assert product.supplier_id == supplier.pk
    assert (product.cost_price, product.retail_price) == (Decimal("1.20"), Decimal("2.00"))
    assert product.min_stock_level == Decimal("1.000")
    assert product.on_hand_qty == Decimal("3.000")
    assert FifoLayer.objects.filter(product=product, source_type=Source.RECEIVE).count() == 1
    assert InventoryAuditEntry.objects.filter(subject=product, action="created").exists()


def test_a_new_product_line_without_a_category_takes_its_sku_from_the_name():
    """PRD §1.5's fallback reaches receiving: no category still mints a deterministic SKU."""
    record = post(
        make_actor(),
        make_supplier(),
        [{"name": "OIL", "qty": "1", "unit_cost": "5", "retail_price": "9"}],
    )

    product = Product.objects.get(receiving_lines__record=record)
    assert product.sku == f"olx-{product.pk:04d}"


def test_several_lines_share_one_record_and_each_gets_its_own_layer():
    """PRD §2.5: a mixed existing/new delivery is one record with a layer per line."""
    actor = make_actor()
    supplier = make_supplier()
    existing = make_product()
    category = make_category("SNACKS")

    record = post(
        actor,
        supplier,
        [
            line(existing, qty="2", unit_cost="1.50"),
            {
                "name": "CRISPS",
                "category": category.pk,
                "qty": "4",
                "unit_cost": "0.75",
                "retail_price": "1.50",
            },
        ],
    )

    assert ReceivingLine.objects.filter(record=record).count() == 2
    assert (
        StockMovement.objects.filter(source_id=record.pk, source_type=Source.RECEIVE).count() == 2
    )
    assert FifoLayer.objects.filter(source_id=record.pk, source_type=Source.RECEIVE).count() == 2
    existing.refresh_from_db()
    assert existing.on_hand_qty == Decimal("2.000")


# --------------------------------------------------------------------------------- atomicity


def test_a_failing_line_leaves_no_record_no_layer_and_no_movement():
    """§9 Receiving atomicity: one bad row rolls the whole delivery back."""
    actor = make_actor()
    supplier = make_supplier()
    product = make_product()

    with pytest.raises(ValidationError) as info:
        post(
            actor,
            supplier,
            [line(product, qty="2"), line(product, qty="0")],
        )

    assert "lines[1].qty" in info.value.detail
    assert ReceivingRecord.objects.count() == 0
    assert ReceivingLine.objects.count() == 0
    assert FifoLayer.objects.count() == 0
    assert StockMovement.objects.count() == 0
    assert OwnerContribution.objects.count() == 0
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("0.000")


def test_a_failing_new_product_line_rolls_back_the_lines_already_written():
    """§9 Receiving atomicity at the write phase: a later row undoes the record and earlier line."""
    actor = make_actor()
    supplier = make_supplier()
    product = make_product()

    with pytest.raises(ValidationError) as info:
        post(
            actor,
            supplier,
            [
                line(product, qty="2"),
                {
                    "name": "BROKEN",
                    "category": 999_999,
                    "qty": "1",
                    "unit_cost": "1",
                    "retail_price": "2",
                },
            ],
        )

    assert "lines[1].category" in info.value.detail
    assert ReceivingRecord.objects.count() == 0
    assert ReceivingLine.objects.count() == 0
    assert FifoLayer.objects.count() == 0
    assert StockMovement.objects.count() == 0
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("0.000")


def test_a_missing_existing_product_is_a_field_error_on_its_line():
    """A stale product id cannot silently drop a line; the form is told which row is wrong."""
    with pytest.raises(ValidationError) as info:
        post(
            make_actor(),
            make_supplier(),
            [{"product": 999_999, "qty": "1", "unit_cost": "1", "retail_price": "2"}],
        )

    assert "lines[0].product" in info.value.detail
    assert ReceivingRecord.objects.count() == 0


def test_qty_cost_and_retail_bounds_are_line_field_errors():
    """PRD §2.8, §4 step 2: qty > 0, cost >= 0 and retail >= 0, addressed at the row."""
    product = make_product()
    cases = (
        ({"qty": "0"}, "qty"),
        ({"unit_cost": "-0.01"}, "unit_cost"),
        ({"retail_price": "-1"}, "retail_price"),
    )
    for overrides, field in cases:
        with pytest.raises(ValidationError) as info:
            post(make_actor(), make_supplier(), [line(product, **overrides)])
        assert f"lines[0].{field}" in info.value.detail, overrides

    assert ReceivingRecord.objects.count() == 0


def test_a_line_cannot_be_both_an_existing_and_a_new_product():
    """PRD §2.4: the two line kinds are exclusive; a payload naming both is refused."""
    product = make_product()
    category = make_category()
    with pytest.raises(ValidationError) as info:
        post(
            make_actor(),
            make_supplier(),
            [line(product, name="ALSO NEW", category=category.pk)],
        )
    assert "lines[0].product" in info.value.detail

    with pytest.raises(ValidationError) as info:
        post(make_actor(), make_supplier(), [line(product, category=category.pk)])
    assert "lines[0].category" in info.value.detail


# ------------------------------------------------------------------------------ update master


def test_update_master_rewrites_a_ticked_product_and_leaves_an_unticked_one():
    """§9 Update master: ticked rewrites cost/retail/supplier/min; unticked leaves them."""
    actor = make_actor()
    supplier = make_supplier()
    ticked = make_product(name="TICKED", cost_price=Decimal("1.00"), retail_price=Decimal("2.00"))
    unticked = make_product(
        name="UNTICKED", cost_price=Decimal("3.00"), retail_price=Decimal("4.00")
    )

    record = post(
        actor,
        supplier,
        [
            line(
                ticked,
                qty="1",
                unit_cost="2.25",
                retail_price="5.50",
                min_stock_level="7",
            ),
            line(
                unticked,
                qty="1",
                unit_cost="9.99",
                retail_price="19.99",
                min_stock_level="8",
                update_master=False,
            ),
        ],
    )

    ticked.refresh_from_db()
    unticked.refresh_from_db()
    assert (ticked.cost_price, ticked.retail_price) == (Decimal("2.25"), Decimal("5.50"))
    assert ticked.min_stock_level == Decimal("7.000")
    assert ticked.supplier_id == supplier.pk
    assert ticked.version == 2, "a master write bumps the optimistic-locking token"

    assert (unticked.cost_price, unticked.retail_price) == (Decimal("3.00"), Decimal("4.00"))
    assert unticked.min_stock_level is None
    assert unticked.supplier_id is None
    assert unticked.version == 1

    rows = {row.product_id: row for row in ReceivingLine.objects.filter(record=record)}
    assert rows[ticked.pk].update_master is True
    assert rows[unticked.pk].update_master is False

    entries = {
        entry.field: entry
        for entry in InventoryAuditEntry.objects.filter(subject=ticked, action="updated")
    }
    assert set(entries) == {"cost_price", "retail_price", "supplier", "min_stock_level"}
    assert (entries["cost_price"].old_value, entries["cost_price"].new_value) == ("1.00", "2.25")
    assert (entries["min_stock_level"].old_value, entries["min_stock_level"].new_value) == (
        None,
        "7.000",
    )
    assert not InventoryAuditEntry.objects.filter(subject=unticked, action="updated").exists()


def test_update_master_does_not_clear_a_minimum_the_line_did_not_carry():
    """PRD §2.7: the row's values are written; an omitted minimum is not a silent clear."""
    actor = make_actor()
    supplier = make_supplier()
    product = make_product(min_stock_level=Decimal("4.000"))

    post(actor, supplier, [line(product, qty="1", unit_cost="1", retail_price="2")])

    product.refresh_from_db()
    assert product.min_stock_level == Decimal("4.000")
    assert not InventoryAuditEntry.objects.filter(subject=product, field="min_stock_level").exists()


# -------------------------------------------------------------------------- archived products


def test_an_archived_product_cannot_be_received():
    """§9 Archived product, PRD §2.8: history resolves it; receiving refuses it."""
    actor = make_actor()
    supplier = make_supplier()
    product = make_product()
    services.archive_product(actor, product, "Discontinued")

    error = refused(lambda: post(actor, supplier, [line(product)]))

    assert error.code == errors.PRODUCT_ARCHIVED
    assert error.status_code == 422
    assert ReceivingRecord.objects.count() == 0
    assert FifoLayer.objects.count() == 0
    assert StockMovement.objects.count() == 0


def test_a_non_stock_product_cannot_be_received():
    """PRD §2.4: receiving is stocked goods only; a service has no layer to create."""
    product = make_product(kind=Product.Kind.NON_STOCK)

    error = refused(lambda: post(make_actor(), make_supplier(), [line(product)]))

    assert error.code == errors.PRODUCT_NOT_STOCKED
    assert ReceivingRecord.objects.count() == 0


def test_an_archived_supplier_cannot_take_a_delivery():
    """README §2.1, PRD §1.4: `assert_active` is receiving's first step."""
    actor = make_actor()
    supplier = make_supplier()
    product = make_product()
    suppliers.archive(actor, supplier, "Stopped trading")

    error = refused(lambda: post(actor, supplier, [line(product)]))

    assert error.code == supplier_errors.SUPPLIER_INACTIVE
    assert ReceivingRecord.objects.count() == 0


# --------------------------------------------------------------------------- owner contribution


def test_an_owner_funded_header_records_the_contribution_and_never_settles_it():
    """PRD §6.3: amount, remaining and the record link; recording is not settlement."""
    actor = make_actor()
    supplier = make_supplier()
    product = make_product()

    record = post(
        actor,
        supplier,
        [line(product, qty="2", unit_cost="10.00")],
        owner_contribution_amount="12.00",
    )

    (contribution,) = OwnerContribution.objects.filter(record=record)
    assert contribution.amount == Decimal("12.00")
    assert contribution.remaining == Decimal("12.00")
    assert record.owner_contribution_amount == Decimal("12.00")
    assert SettlementApplication.objects.count() == 0
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("2.000"), "the inventory effect is unchanged"


def test_the_owner_contribution_is_capped_at_the_receiving_total():
    """PRD §6.3: the amount is > 0 and <= the delivery's total cost."""
    product = make_product()
    actor = make_actor()
    supplier = make_supplier()

    with pytest.raises(ValidationError) as info:
        post(
            actor,
            supplier,
            [line(product, qty="2", unit_cost="10.00")],
            owner_contribution_amount="20.01",
        )
    assert "owner_contribution_amount" in info.value.detail

    with pytest.raises(ValidationError) as info:
        post(actor, supplier, [line(product)], owner_contribution_amount="0")
    assert "owner_contribution_amount" in info.value.detail

    assert ReceivingRecord.objects.count() == 0
    assert OwnerContribution.objects.count() == 0


# ------------------------------------------------------------------------------- idempotency


def test_receiving_is_idempotent_under_its_scope():
    """§4 step 6: a replay returns the first record and writes nothing new."""
    actor = make_actor()
    supplier = make_supplier()
    product = make_product()
    payload = [line(product)]

    first = post(actor, supplier, payload, idempotency_key="receive-1")
    replay = post(actor, supplier, payload, idempotency_key="receive-1")

    assert replay.pk == first.pk
    assert ReceivingRecord.objects.count() == 1
    assert FifoLayer.objects.count() == 1
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("5.000")


def test_a_reused_key_with_a_different_body_is_a_conflict():
    """README §6: the same key with different details is a 409, not a silent second post."""
    actor = make_actor()
    supplier = make_supplier()
    product = make_product()

    post(actor, supplier, [line(product, qty="1")], idempotency_key="receive-2")
    error = refused(
        lambda: post(actor, supplier, [line(product, qty="2")], idempotency_key="receive-2")
    )

    assert error.status_code == 409
    assert error.code == "idempotency_key_reused"
    assert ReceivingRecord.objects.count() == 1
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("1.000")


# ------------------------------------------------------------------------------------- reads


def test_retail_prefill_reads_the_default_margin_and_rounds_half_up():
    """§4: the prefill is `cost x (1 + margin/100)`, half-up, and is never stored."""
    StoreSettings.objects.update(default_margin=Decimal("30"))

    assert services.retail_prefill("2.50") == Decimal("3.25")
    assert services.retail_prefill("1.05") == Decimal("1.37"), "1.365 rounds half-up"

    StoreSettings.objects.update(default_margin=Decimal("10"))
    assert services.retail_prefill("10.00") == Decimal("11.00")


def test_receiving_history_carries_the_batch_operator_and_its_line_totals():
    """Spec §5: the read `suppliers.services.recent_receivings` relays."""
    actor = make_actor()
    supplier = make_supplier()
    product = make_product()

    older = post(actor, supplier, [line(product, qty="1", unit_cost="1.00")], supplier_ref="A-1")
    newer = post(actor, supplier, [line(product, qty="2", unit_cost="3.50")], supplier_ref="B-2")
    newer_at = ReceivingRecord.objects.values_list("at", flat=True).get(pk=newer.pk)

    rows = services.receiving_history_for_supplier(supplier.pk, 10)

    assert [row.id for row in rows] == [newer.pk, older.pk]
    assert rows[0].supplier_id == supplier.pk
    assert rows[0].supplier_ref == "B-2"
    assert rows[0].operator_id == actor.pk
    assert rows[0].operator_name == actor.display_name
    assert rows[0].line_count == 1
    assert rows[0].total_cost == Decimal("7.00")
    assert services.receiving_history_for_supplier(supplier.pk, 1)[0].id == newer.pk
    assert services.receiving_history_for_supplier(supplier.pk + 999) == []

    relayed = suppliers.recent_receivings(supplier, limit=2)
    assert [row["id"] for row in relayed] == [newer.pk, older.pk]
    assert relayed[0]["total_cost"] == Decimal("7.00")
    assert suppliers.last_receiving_at(supplier) == newer_at
