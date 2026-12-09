"""The inventory tables of §1: catalogue, FIFO, ledger, receiving, owner money and audit.

§1 fixes the columns; docs/spec/README.md §3, §4 and §7 fix their types, their UTC timestamps
and the audit table's shape. The tests read the **shipped schema** where a type matters
(`information_schema.COLUMNS`) rather than trusting the model field, because a wrong
`decimal_places` is exactly the kind of defect that compiles, migrates and then rounds a cent
away in production.

The two invariants the rest of the feature stands on are proven at the database boundary:

- negative `on_hand_qty` raises `IntegrityError` (decision I2) — through the ORM *and* through raw
  SQL, so the guard cannot be a Python check in disguise;
- a posted record cannot be edited or deleted, through the instance, the queryset or the admin
  registration, whatever a service forgets (§1 immutability).

`Product`, `Category` and `RepackMapping` are the three mutable tables the card names; product
audit rows are `InventoryAuditEntry`, which is the shared `AuditBase` plus a `PROTECT` subject.
"""

import ast
import itertools
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, models, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.db.models import F, ProtectedError

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory.models import (
    Category,
    FifoLayer,
    InventoryAuditEntry,
    InventoryRecordImmutable,
    OwnerContribution,
    Product,
    ReceivingLine,
    ReceivingRecord,
    RepackMapping,
    SettlementApplication,
    Source,
    StockMovement,
)
from eixnpos.apps.suppliers.models import Supplier
from eixnpos.core.audit import AuditAdmin, AuditEntryImmutable

User = get_user_model()

pytestmark = pytest.mark.django_db

INVENTORY_DIR = Path("src/eixnpos/apps/inventory")

_seq = itertools.count(1)


def next_id() -> int:
    """A per-test unique suffix for the columns with a unique index."""
    return next(_seq)


def make_actor(username: str | None = None) -> User:
    username = username or f"user{next_id()}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
    )


def make_supplier(name: str | None = None) -> Supplier:
    return Supplier.objects.create(name=name or f"SUPPLIER {next_id()}")


def make_category(name: str | None = None) -> Category:
    return Category.objects.create(name=name or f"CATEGORY {next_id()}")


def standard_tax() -> TaxCategory:
    """The band the seed migration writes; PRD §1.2 makes every product reference one."""
    return TaxCategory.objects.get(name="STANDARD")


def make_product(**overrides) -> Product:
    values = {
        "sku": f"gen-{next_id():04d}",
        "name": "TEST PRODUCT",
        "kind": Product.Kind.STOCKED,
        "tax_category": standard_tax(),
    }
    values.update(overrides)
    return Product.objects.create(**values)


def make_receiving(**overrides) -> ReceivingRecord:
    values = {"supplier": make_supplier(), "operator": make_actor()}
    values.update(overrides)
    return ReceivingRecord.objects.create(**values)


def make_layer(product: Product, **overrides) -> FifoLayer:
    values = {
        "product": product,
        "qty_received": Decimal("10.000"),
        "qty_remaining": Decimal("10.000"),
        "unit_cost": Decimal("1.25"),
        "source_type": Source.RECEIVE,
        "source_id": 1,
    }
    values.update(overrides)
    return FifoLayer.objects.create(**values)


def make_movement(product: Product, **overrides) -> StockMovement:
    values = {
        "product": product,
        "qty_delta": Decimal("1.000"),
        "source_type": Source.RECEIVE,
        "source_id": 1,
        "on_hand_after": Decimal("1.000"),
        "operator": make_actor(),
    }
    values.update(overrides)
    return StockMovement.objects.create(**values)


def column_types(table: str) -> dict[str, str]:
    """`{column: COLUMN_TYPE}` straight from MySQL — the schema as shipped, not as Django says."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COLUMN_NAME, COLUMN_TYPE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            [table],
        )
        return dict(cur.fetchall())


def field_names(model: type[models.Model]) -> set[str]:
    return {field.name for field in model._meta.fields}


def assert_append_only(instance: models.Model, changes: dict[str, object]) -> None:
    """The three write paths a posted record must refuse, each on its own (§1)."""
    for field, value in changes.items():
        setattr(instance, field, value)
    with pytest.raises(InventoryRecordImmutable):
        instance.save()
    with pytest.raises(InventoryRecordImmutable):
        type(instance).objects.filter(pk=instance.pk).update(**changes)
    with pytest.raises(InventoryRecordImmutable):
        instance.delete()
    assert type(instance).objects.filter(pk=instance.pk).exists()


# ------------------------------------------------------------------------------- the catalogue


def test_the_category_table_is_exactly_the_spec_table():
    """§1: a category is a unique name and an archive flag, and nothing else."""
    assert field_names(Category) == {"id", "name", "is_archived"}

    fields = {field.name: field for field in Category._meta.fields}
    assert fields["name"].max_length == 100
    assert fields["name"].unique is True
    assert fields["is_archived"].default is False

    columns = column_types("inventory_category")
    assert columns["name"] == "varchar(100)"
    assert columns["is_archived"] == "tinyint(1)"


def test_a_category_name_is_unique_and_stored_uppercased():
    """§1, base.md: the unique index is the guard and the stored form is canonical."""
    category = make_category("  beverages ")

    assert category.name == "BEVERAGES"
    with pytest.raises(IntegrityError), transaction.atomic():
        Category.objects.create(name="beverages")

    # The keyword the SKU rule uses is the stored one, not the operator's keystrokes.
    assert Category.objects.get(pk=category.pk).name == "BEVERAGES"


def test_renaming_a_category_does_not_rewrite_a_produced_sku():
    """PRD §1.6: the SKU is assigned once; a rename is a display change."""
    category = make_category("BEVERAGES")
    product = make_product(sku="bvr-0001", category=category)

    category.name = "DRINKS"
    category.save()

    assert Product.objects.get(pk=product.pk).sku == "bvr-0001"


def test_the_product_table_is_exactly_the_spec_table():
    """§1: the catalogue columns, their nullability and the one default that matters."""
    assert field_names(Product) == {
        "id",
        "sku",
        "name",
        "kind",
        "is_pass_through",
        "category",
        "supplier",
        "tax_category",
        "cost_price",
        "retail_price",
        "min_stock_level",
        "on_hand_qty",
        "is_active",
        "version",
    }

    fields = {field.name: field for field in Product._meta.fields}
    assert fields["sku"].max_length == 32
    assert fields["sku"].unique is True
    assert fields["name"].max_length == 200
    assert fields["kind"].choices == Product.Kind.choices
    assert set(Product.Kind.values) == {"STOCKED", "NON_STOCK"}
    assert fields["kind"].has_default() is False
    assert fields["is_pass_through"].default is False
    assert fields["is_active"].default is True
    assert fields["version"].default == 1
    assert fields["on_hand_qty"].default == Decimal("0")

    # Nullable money and quantity: "not priced yet" is not zero (PRD §1.2).
    for optional in ("cost_price", "retail_price", "min_stock_level"):
        assert fields[optional].null is True, optional
    # Category is recommended, not required; the SKU rule has a fallback without it (PRD §1.5).
    assert fields["category"].null is True
    assert fields["on_hand_qty"].null is False
    assert fields["tax_category"].null is False


def test_the_product_column_types_are_the_spec_money_and_quantity_types():
    """README §3: money `DECIMAL(12,2)`, quantity `DECIMAL(10,3)`, prices nullable."""
    assert connection.vendor == "mysql", (
        f"the column types are a MySQL fact; this suite ran on {connection.vendor}"
    )
    columns = column_types("inventory_product")

    assert columns["sku"] == "varchar(32)"
    assert columns["name"] == "varchar(200)"
    assert columns["kind"] == "varchar(16)"
    assert columns["cost_price"] == "decimal(12,2)"
    assert columns["retail_price"] == "decimal(12,2)"
    assert columns["min_stock_level"] == "decimal(10,3)"
    assert columns["on_hand_qty"] == "decimal(10,3)"
    assert columns["is_pass_through"] == "tinyint(1)"
    assert columns["is_active"] == "tinyint(1)"
    assert columns["version"] == "int"


def test_the_product_cross_app_foreign_keys_are_protect_references():
    """§1, README §2: references only — the supplier, the tax band and a nullable default."""
    fields = {field.name: field for field in Product._meta.fields}

    assert fields["category"].remote_field.on_delete is models.PROTECT
    assert fields["category"].remote_field.model is Category

    assert fields["supplier"].remote_field.on_delete is models.PROTECT
    assert fields["supplier"].remote_field.model._meta.label_lower == "suppliers.supplier"
    assert fields["supplier"].null is True

    assert fields["tax_category"].remote_field.on_delete is models.PROTECT
    assert fields["tax_category"].remote_field.model._meta.label_lower == "app_settings.taxcategory"


def test_a_supplier_with_a_product_cannot_be_deleted():
    """Decision I5: `PROTECT` — a supplier is archived, never deleted out from under a product."""
    supplier = make_supplier()
    product = make_product(supplier=supplier)

    with pytest.raises(ProtectedError):
        supplier.delete()

    assert Product.objects.filter(pk=product.pk).exists()


def test_on_hand_qty_starts_at_zero_and_a_stocked_product_can_be_priced_or_not():
    """§1, PRD §1.2: a created product has no stock until receiving writes some."""
    product = make_product()

    assert product.on_hand_qty == Decimal("0.000")
    assert product.cost_price is None
    assert product.retail_price is None
    assert product.min_stock_level is None
    assert product.category is None
    assert product.supplier is None
    assert product.is_active is True


def test_a_product_name_is_stored_uppercased():
    """base.md's input convention: every text input except username/password/email/website."""
    product = make_product(name="  green tea ")

    assert product.name == "GREEN TEA"
    assert Product.objects.get(pk=product.pk).name == "GREEN TEA"


# ------------------------------------------------------------------- the negative-stock floor


def test_a_direct_decrement_below_zero_fails_the_check_constraint():
    """§9 "Negative stock" / decision I2: the database refuses negative stock, not a service."""
    product = make_product(on_hand_qty=Decimal("2.000"))

    with pytest.raises(IntegrityError), transaction.atomic():
        Product.objects.filter(pk=product.pk).update(on_hand_qty=F("on_hand_qty") - Decimal("3"))

    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("2.000")


def test_raw_sql_cannot_take_on_hand_below_zero_either():
    """The guard is the constraint, so a shell or an import that skips the ORM still fails."""
    product = make_product(on_hand_qty=Decimal("0.500"))

    with pytest.raises(IntegrityError), transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                f"UPDATE {Product._meta.db_table} SET on_hand_qty = -0.001 WHERE id = %s",
                [product.pk],
            )

    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("0.500")


def test_zero_and_positive_on_hand_quantities_are_allowed():
    """The constraint is a floor, not a ban on selling the last unit."""
    product = make_product(on_hand_qty=Decimal("1.000"))

    Product.objects.filter(pk=product.pk).update(on_hand_qty=Decimal("0"))
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("0.000")

    Product.objects.filter(pk=product.pk).update(on_hand_qty=Decimal("7.125"))
    assert Product.objects.get(pk=product.pk).on_hand_qty == Decimal("7.125")


# --------------------------------------------------------------------------------- the layers


def test_the_fifo_layer_table_is_exactly_the_spec_table():
    """§1: a cost layer is a quantity at a cost, with the document that created it."""
    assert field_names(FifoLayer) == {
        "id",
        "product",
        "qty_received",
        "qty_remaining",
        "unit_cost",
        "received_at",
        "source_type",
        "source_id",
    }

    fields = {field.name: field for field in FifoLayer._meta.fields}
    assert fields["product"].remote_field.on_delete is models.PROTECT
    assert fields["source_type"].choices == Source.choices
    assert fields["source_id"].null is True
    assert fields["received_at"].auto_now_add is not True  # a receiving writes the post's instant

    columns = column_types("inventory_fifolayer")
    assert columns["qty_received"] == "decimal(10,3)"
    assert columns["qty_remaining"] == "decimal(10,3)"
    assert columns["unit_cost"] == "decimal(12,2)"
    assert columns["source_type"] == "varchar(32)"
    assert columns["source_id"] == "bigint"


def test_a_layer_is_written_once_and_only_qty_remaining_moves():
    """§1, decision I3: consumption decrements; nothing else about a layer ever changes."""
    layer = make_layer(make_product())

    layer.qty_remaining -= Decimal("4.000")
    layer.save(update_fields=["qty_remaining"])
    layer.refresh_from_db()
    assert layer.qty_remaining == Decimal("6.000")

    layer.qty_received = Decimal("99.000")
    with pytest.raises(InventoryRecordImmutable):
        layer.save()

    layer.qty_received = Decimal("10.000")
    layer.unit_cost = Decimal("9.99")
    with pytest.raises(InventoryRecordImmutable):
        layer.save()


def test_a_layer_cannot_grow_and_cannot_be_deleted():
    """I3: a restore writes a new layer; re-incrementing an old one is refused outright."""
    layer = make_layer(make_product())
    layer.refresh_from_db()

    layer.qty_remaining += Decimal("1.000")
    with pytest.raises(InventoryRecordImmutable):
        layer.save()

    with pytest.raises(InventoryRecordImmutable):
        layer.delete()
    with pytest.raises(InventoryRecordImmutable):
        FifoLayer.objects.filter(pk=layer.pk).update(qty_remaining=Decimal("99.000"))

    assert FifoLayer.objects.get(pk=layer.pk).qty_remaining == Decimal("10.000")


def test_the_source_vocabulary_covers_every_operation_the_prd_names():
    """PRD §3.4: receive, opening stock, both repack directions, sale, void, return, adjustment."""
    assert set(Source.values) == {
        "RECEIVE",
        "OPENING_STOCK",
        "REPACK_CONSUME",
        "REPACK_CREATE",
        "SALE",
        "SALE_VOID",
        "RETURN",
        "ADJUSTMENT",
    }


# ------------------------------------------------------------------------- the movement ledger


def test_the_stock_movement_table_is_exactly_the_spec_table():
    """§1: the ledger line — signed quantity, source, cost, on-hand after, operator, instant."""
    assert field_names(StockMovement) == {
        "id",
        "product",
        "qty_delta",
        "source_type",
        "source_id",
        "unit_cost",
        "on_hand_after",
        "operator",
        "at",
        "note",
    }

    fields = {field.name: field for field in StockMovement._meta.fields}
    assert fields["product"].remote_field.on_delete is models.PROTECT
    assert fields["source_type"].choices == Source.choices
    assert fields["operator"].remote_field.model is User
    assert fields["operator"].remote_field.on_delete is models.PROTECT
    assert fields["unit_cost"].null is True  # "cost impact where applicable" (PRD §3.4)
    assert fields["note"].null is True

    columns = column_types("inventory_stockmovement")
    assert columns["qty_delta"] == "decimal(10,3)"
    assert columns["on_hand_after"] == "decimal(10,3)"
    assert columns["unit_cost"] == "decimal(12,2)"
    assert columns["source_type"] == "varchar(32)"
    assert columns["source_id"] == "bigint"
    assert columns["note"] == "varchar(500)"
    assert columns["at"] == "datetime(6)"


def test_a_movement_is_append_only():
    """§1: the ledger is the audit trail for stock; rewriting it is a programming error."""
    movement = make_movement(make_product())

    assert_append_only(movement, {"qty_delta": Decimal("99.000")})


def test_a_movement_keeps_a_signed_delta_and_the_on_hand_it_produced():
    """PRD §3.4: `-2.500` out, `+2.500` in, and both agree with the product's figure."""
    product = make_product(on_hand_qty=Decimal("10.000"))

    out = make_movement(
        product,
        qty_delta=Decimal("-2.500"),
        source_type=Source.SALE,
        on_hand_after=Decimal("7.500"),
        unit_cost=Decimal("1.25"),
    )
    back = make_movement(
        product,
        qty_delta=Decimal("2.500"),
        source_type=Source.SALE_VOID,
        on_hand_after=Decimal("10.000"),
        unit_cost=Decimal("1.25"),
    )

    assert out.qty_delta == Decimal("-2.500")
    assert back.on_hand_after == Decimal("10.000")
    assert list(product.movements.order_by("id")) == [out, back]


# ---------------------------------------------------------------------------------- receiving


def test_the_receiving_tables_are_exactly_the_spec_tables():
    """§1: the immutable header and its immutable snapshot lines."""
    assert field_names(ReceivingRecord) == {
        "id",
        "supplier",
        "supplier_ref",
        "operator",
        "at",
        "owner_contribution_amount",
    }
    assert field_names(ReceivingLine) == {
        "id",
        "record",
        "product",
        "qty",
        "unit_cost",
        "retail_price",
        "update_master",
    }

    record_fields = {field.name: field for field in ReceivingRecord._meta.fields}
    assert record_fields["supplier"].remote_field.on_delete is models.PROTECT
    assert record_fields["supplier"].remote_field.model._meta.label_lower == "suppliers.supplier"
    assert record_fields["supplier_ref"].max_length == 100
    assert record_fields["supplier_ref"].null is True
    assert record_fields["owner_contribution_amount"].null is True

    line_fields = {field.name: field for field in ReceivingLine._meta.fields}
    assert line_fields["record"].remote_field.on_delete is models.CASCADE
    assert line_fields["product"].remote_field.on_delete is models.PROTECT
    assert line_fields["update_master"].default is True  # PRD §2.7: default checked

    record_columns = column_types("inventory_receivingrecord")
    assert record_columns["supplier_ref"] == "varchar(100)"
    assert record_columns["owner_contribution_amount"] == "decimal(12,2)"
    assert record_columns["at"] == "datetime(6)"

    line_columns = column_types("inventory_receivingline")
    assert line_columns["qty"] == "decimal(10,3)"
    assert line_columns["unit_cost"] == "decimal(12,2)"
    assert line_columns["retail_price"] == "decimal(12,2)"
    assert line_columns["update_master"] == "tinyint(1)"


def test_a_receiving_record_and_its_lines_are_append_only():
    """PRD §2.2: posted receiving is append-only — no edit, no void, no delete in v1."""
    record = make_receiving(supplier_ref="INV-77")
    line = ReceivingLine.objects.create(
        record=record,
        product=make_product(),
        qty=Decimal("3.000"),
        unit_cost=Decimal("2.50"),
        retail_price=Decimal("4.00"),
    )

    assert_append_only(record, {"supplier_ref": "REWRITTEN"})
    assert_append_only(line, {"qty": Decimal("99.000")})
    assert ReceivingLine.objects.filter(pk=line.pk).exists()


def test_the_line_cost_is_the_system_computed_product_of_qty_and_cost():
    """PRD §2.4: `line_cost = qty x unit_cost`, money 2dp, half-up."""
    line = ReceivingLine.objects.create(
        record=make_receiving(),
        product=make_product(),
        qty=Decimal("2.500"),
        unit_cost=Decimal("1.333"),
        retail_price=Decimal("2.00"),
    )

    # 2.500 x 1.333 = 3.3325 -> 3.33 half-up. The column is derived, not stored (§1 lists none).
    assert line.line_cost == Decimal("3.33")


# --------------------------------------------------------------------------------- the mapping


def test_the_repack_mapping_table_is_exactly_the_spec_table_and_refuses_a_duplicate_pair():
    """§1: parent, child, ratio; one row per pair. The service owns the one-parent/cycle rules."""
    assert field_names(RepackMapping) == {"id", "parent", "child", "ratio"}

    fields = {field.name: field for field in RepackMapping._meta.fields}
    assert fields["parent"].remote_field.on_delete is models.PROTECT
    assert fields["child"].remote_field.on_delete is models.PROTECT
    assert column_types("inventory_repackmapping")["ratio"] == "decimal(10,3)"

    parent, child = make_product(), make_product()
    mapping = RepackMapping.objects.create(parent=parent, child=child, ratio=Decimal("20.000"))
    assert mapping.ratio == Decimal("20.000")

    with pytest.raises(IntegrityError), transaction.atomic():
        RepackMapping.objects.create(parent=parent, child=child, ratio=Decimal("24.000"))


def test_a_repack_mapping_is_editable_unlike_a_posted_record():
    """§1: `RepackMapping` is one of the three mutable tables the card names."""
    mapping = RepackMapping.objects.create(
        parent=make_product(), child=make_product(), ratio=Decimal("20.000")
    )

    mapping.ratio = Decimal("24.000")
    mapping.save()

    assert RepackMapping.objects.get(pk=mapping.pk).ratio == Decimal("24.000")


# --------------------------------------------------------------------------- owner contributions


def test_the_owner_contribution_tables_are_exactly_the_spec_tables():
    """§1: the funded amount, its unapplied remainder, and one row per settlement application."""
    assert field_names(OwnerContribution) == {"id", "record", "amount", "remaining", "at"}
    assert field_names(SettlementApplication) == {
        "id",
        "contribution",
        "amount",
        "operator",
        "at",
    }

    contribution_fields = {field.name: field for field in OwnerContribution._meta.fields}
    assert contribution_fields["record"].remote_field.on_delete is models.PROTECT
    contribution_columns = column_types("inventory_ownercontribution")
    assert contribution_columns["amount"] == "decimal(12,2)"
    assert contribution_columns["remaining"] == "decimal(12,2)"
    assert contribution_columns["at"] == "datetime(6)"

    application_fields = {field.name: field for field in SettlementApplication._meta.fields}
    assert application_fields["contribution"].remote_field.on_delete is models.PROTECT
    assert application_fields["operator"].remote_field.model is User
    assert column_types("inventory_settlementapplication")["amount"] == "decimal(12,2)"


def test_a_contribution_and_a_settlement_are_immutable_and_one_instant_carries_one_application():
    """§1, PRD §6.6: append-only; a contribution's remainder may only fall, and only through a
    settlement (the same exception `FifoLayer.qty_remaining` has). `(contribution, at)` is unique
    so a retry cannot write two applications at one instant.
    """
    contribution = OwnerContribution.objects.create(
        record=make_receiving(),
        amount=Decimal("50.00"),
        remaining=Decimal("50.00"),
    )
    application = SettlementApplication.objects.create(
        contribution=contribution, amount=Decimal("20.00"), operator=make_actor()
    )

    # The one column the settlement service moves: a decrease is accepted and persisted.
    contribution.remaining = Decimal("30.00")
    contribution.save(update_fields=["remaining"])
    contribution.refresh_from_db()
    assert contribution.remaining == Decimal("30.00")

    # Growing it back, or touching a frozen column, is still a programming error.
    contribution.remaining = Decimal("50.00")
    with pytest.raises(InventoryRecordImmutable):
        contribution.save(update_fields=["remaining"])
    contribution.refresh_from_db()
    contribution.amount = Decimal("60.00")
    with pytest.raises(InventoryRecordImmutable):
        contribution.save(update_fields=["amount"])

    # The bulk write paths and the delete are refused outright, and the row survives.
    with pytest.raises(InventoryRecordImmutable):
        OwnerContribution.objects.filter(pk=contribution.pk).update(remaining=Decimal("1.00"))
    with pytest.raises(InventoryRecordImmutable):
        contribution.delete()
    assert OwnerContribution.objects.filter(pk=contribution.pk).exists()

    assert_append_only(application, {"amount": Decimal("19.00")})

    with pytest.raises(IntegrityError), transaction.atomic():
        SettlementApplication.objects.create(
            contribution=contribution,
            amount=Decimal("5.00"),
            operator=make_actor(),
            at=application.at,
        )


# ---------------------------------------------------------------------------------- the audit


def test_the_audit_entry_is_the_shared_base_plus_a_protect_subject():
    """§1, README §7: the app's own audit table, one `PROTECT` subject FK to the audited row."""
    fields = {field.name: field for field in InventoryAuditEntry._meta.fields}

    assert {"actor", "at", "action", "field", "old_value", "new_value", "reason"} <= set(fields)
    assert fields["subject"].remote_field.on_delete is models.PROTECT
    assert fields["subject"].remote_field.model is Product
    assert fields["subject"].related_model._meta.db_table == "inventory_product"


def test_a_product_edit_is_recorded_as_one_row_per_changed_field():
    """PRD §1.3: product-master edits write who, when, field, old and new."""
    actor = make_actor()
    product = make_product(cost_price=Decimal("1.00"))

    entries = InventoryAuditEntry.record(
        actor,
        "updated",
        product,
        {"cost_price": (Decimal("1.00"), Decimal("2.50")), "retail_price": (None, Decimal("4.00"))},
        reason="Supplier price rise.",
    )

    assert [entry.field for entry in entries] == ["cost_price", "retail_price"]
    assert entries[0].old_value == "1.00"
    assert entries[0].new_value == "2.50"
    assert entries[1].old_value is None
    assert entries[1].new_value == "4.00"
    assert all(entry.actor == actor for entry in entries)
    assert list(product.audit_entries.order_by("id")) == entries


def test_the_audit_trail_is_append_only_and_the_audited_product_cannot_be_deleted():
    """README §7: no update or delete path; the `PROTECT` subject keeps history resolvable."""
    actor = make_actor()
    product = make_product()
    (entry,) = InventoryAuditEntry.record(actor, "created", product)

    entry.reason = "rewritten"
    with pytest.raises(AuditEntryImmutable):
        entry.save()
    with pytest.raises(AuditEntryImmutable):
        InventoryAuditEntry.objects.filter(pk=entry.pk).update(reason="rewritten")
    with pytest.raises(AuditEntryImmutable):
        entry.delete()
    with pytest.raises(ProtectedError):
        product.delete()


def test_the_trail_is_registered_with_the_read_only_audit_admin():
    """README §7: every audit model is registered `AuditAdmin`, never writable."""
    model_admin = admin.site._registry[InventoryAuditEntry]

    assert isinstance(model_admin, AuditAdmin)
    request = None  # the permission hooks must not consult the request for an audit model
    assert model_admin.has_add_permission(request) is False
    assert model_admin.has_change_permission(request) is False
    assert model_admin.has_delete_permission(request) is False


# ----------------------------------------------------------------------------------- wiring


def test_the_app_is_installed_immediately_after_suppliers():
    """The card: `inventory` sits after `suppliers` in INSTALLED_APPS (build order §9)."""
    apps = list(settings.INSTALLED_APPS)

    assert apps.index("eixnpos.apps.inventory") == apps.index("eixnpos.apps.suppliers") + 1

    from django.apps import apps as registry

    assert registry.get_app_config("inventory").name == "eixnpos.apps.inventory"


def test_the_app_source_imports_no_other_apps_models():
    """README §2.1 rule 1: cross-app FKs are string references, never imports.

    A cross-app *service* read is a different thing: §2.1's coupling budget declares
    `inventory → app_settings` and `inventory → suppliers` as service reads, so a function-local
    `...services` import is allowed. What is never allowed is reaching into another app's model
    module (or its package), because that is the coupling rule 1 forbids — the test below still
    fails on any `eixnpos.apps.<other>.models` import, module-level or inside a function.
    """
    for path in sorted(INVENTORY_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                if not name.startswith("eixnpos.apps."):
                    continue
                if name.startswith("eixnpos.apps.inventory"):
                    continue
                assert name.endswith(".services"), (
                    f"{path} imports {name} — cross-app reads go through a named service only, "
                    "never another app's models or package"
                )


# ----------------------------------------------------------------------------------- migrate


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_the_migrations_build_the_app_from_an_empty_database():
    """Acceptance: `migrate` on an empty database produces the tables and their constraints."""
    head = MigrationLoader(None, ignore_no_migrations=True).graph.leaf_nodes("inventory")
    assert len(head) == 1, f"inventory has diverged migrations: {head}"

    MigrationExecutor(connection).migrate([("inventory", None)])
    remaining = {
        table for table in connection.introspection.table_names() if table.startswith("inventory_")
    }
    assert remaining == set()

    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())

    with connection.cursor() as cur:
        cur.execute(
            "SELECT CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'inventory_product' "
            "AND CONSTRAINT_TYPE = 'CHECK'"
        )
        checks = {row[0] for row in cur.fetchall()}
    assert "inventory_product_on_hand_qty_ck" in checks

    # The rebuilt schema still refuses negative stock.
    product = make_product(on_hand_qty=Decimal("1.000"))
    with pytest.raises(IntegrityError), transaction.atomic():
        Product.objects.filter(pk=product.pk).update(on_hand_qty=Decimal("-0.001"))
