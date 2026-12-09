"""The adjustment tables of docs/spec/inventory-adjustments.md §1, proved at the database.

§1's columns, its five CHECKs, the two uniqueness rules (one line per product, A1; one open
sheet, A5) and the immutability rule are schema facts, not service conventions. This file reads
the **shipped** MySQL schema where a type matters and tries the illegal write where a rule
matters, because a constraint that only exists in the model is a constraint a bulk update can
ignore.

The admin registration is the other half of §1's immutability: both models are read-only there,
so a superuser with the admin open still cannot edit a posted count.
"""

import itertools
from decimal import Decimal

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, models, transaction
from django.utils import timezone

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory.admin import PostedDocumentAdmin
from eixnpos.apps.inventory.models import (
    AdjustmentCause,
    AdjustmentLineState,
    AdjustmentScope,
    AdjustmentState,
    Category,
    InventoryRecordImmutable,
    Product,
    StockAdjustment,
    StockAdjustmentLine,
)

User = get_user_model()

pytestmark = pytest.mark.django_db

_seq = itertools.count(1)


def next_id() -> int:
    return next(_seq)


def make_actor(role: str = "MANAGER") -> User:
    username = f"adjuster{next_id()}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_category(name: str | None = None) -> Category:
    return Category.objects.create(name=name or f"ADJ CATEGORY {next_id()}")


def make_product(**overrides) -> Product:
    values = {
        "sku": f"adj-{next_id():04d}",
        "name": f"ADJUSTED PRODUCT {next_id()}",
        "kind": Product.Kind.STOCKED,
        "tax_category": TaxCategory.objects.get(name="STANDARD"),
    }
    values.update(overrides)
    return Product.objects.create(**values)


def make_adjustment(**overrides) -> StockAdjustment:
    values = {
        "started_by": make_actor(),
        "scope_kind": AdjustmentScope.NONE,
        "default_cause": AdjustmentCause.COUNT_ERROR,
    }
    values.update(overrides)
    return StockAdjustment.objects.create(**values)


def make_line(adjustment: StockAdjustment, product: Product, **overrides) -> StockAdjustmentLine:
    values = {
        "adjustment": adjustment,
        "product": product,
        "touched_by": adjustment.started_by,
        "touched_at": timezone.now(),
    }
    values.update(overrides)
    return StockAdjustmentLine.objects.create(**values)


def counted_line(
    adjustment: StockAdjustment,
    product: Product,
    expected: str,
    counted: str,
    **overrides,
) -> StockAdjustmentLine:
    """A valid counted line: the difference is derived so the CHECK is satisfied by construction."""
    expected_qty = Decimal(expected)
    counted_qty = Decimal(counted)
    values = {
        "state": AdjustmentLineState.COUNTED,
        "expected_qty": expected_qty,
        "counted_qty": counted_qty,
        "difference_qty": counted_qty - expected_qty,
    }
    values.update(overrides)
    return make_line(adjustment, product, **values)


def column_types(table: str) -> dict[str, str]:
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COLUMN_NAME, COLUMN_TYPE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            [table],
        )
        return dict(cur.fetchall())


def field_names(model) -> set[str]:
    return {field.name for field in model._meta.fields}


# ------------------------------------------------------------------------------- the header


def test_the_stock_adjustment_table_is_exactly_the_spec_table():
    """§1: the header's columns, their types and their nullability, read from MySQL."""
    assert field_names(StockAdjustment) == {
        "id",
        "number",
        "state",
        "open_guard",
        "started_by",
        "started_at",
        "scope_kind",
        "scope_category",
        "default_cause",
        "note",
        "posted_by",
        "posted_at",
        "cancelled_by",
        "cancelled_at",
        "cancel_reason",
        "version",
    }

    assert column_types("inventory_stockadjustment") == {
        "id": "bigint",
        "number": "int",
        "state": "varchar(16)",
        "open_guard": "int",
        "started_at": "datetime(6)",
        "scope_kind": "varchar(16)",
        "default_cause": "varchar(32)",
        "note": "varchar(500)",
        "posted_at": "datetime(6)",
        "cancelled_at": "datetime(6)",
        "cancel_reason": "varchar(500)",
        "version": "int",
        "cancelled_by_id": "bigint",
        "posted_by_id": "bigint",
        "scope_category_id": "bigint",
        "started_by_id": "bigint",
    }

    fields = {field.name: field for field in StockAdjustment._meta.fields}
    assert fields["number"].unique is True
    assert fields["number"].null is True
    assert fields["started_at"].null is False
    assert fields["state"].default == AdjustmentState.OPEN
    assert fields["scope_kind"].choices == AdjustmentScope.choices
    assert fields["default_cause"].choices == AdjustmentCause.choices
    for nullable in ("posted_by", "posted_at", "cancelled_by", "cancelled_at", "cancel_reason"):
        assert fields[nullable].null is True


def test_the_open_guard_is_a_stored_generated_column():
    """A5: a generated column set only while OPEN — MySQL has no partial unique index."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT EXTRA, GENERATION_EXPRESSION FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'inventory_stockadjustment' "
            "AND COLUMN_NAME = 'open_guard'"
        )
        extra, expression = cur.fetchone()

    assert "STORED GENERATED" in extra
    assert "OPEN" in expression

    with connection.cursor() as cur:
        cur.execute(
            "SHOW INDEX FROM inventory_stockadjustment "
            "WHERE Key_name = 'inventory_stockadjustment_open_guard_uq'"
        )
        rows = cur.fetchall()
    assert len(rows) == 1
    assert rows[0][1] == 0  # non_unique = 0: the index is unique


def test_the_guard_is_one_while_open_and_null_once_the_sheet_closes():
    """§1: `IF(state = 'OPEN', 1, NULL)`; repeated NULLs do not collide, so only one is open."""
    first = make_adjustment()
    assert StockAdjustment.objects.get(pk=first.pk).open_guard == 1

    with pytest.raises(IntegrityError), transaction.atomic():
        make_adjustment()

    first.state = AdjustmentState.CANCELLED
    first.cancelled_by = first.started_by
    first.cancelled_at = timezone.now()
    first.save()
    assert StockAdjustment.objects.get(pk=first.pk).open_guard is None

    second = make_adjustment()
    second.state = AdjustmentState.POSTED
    second.number = 1
    second.posted_by = second.started_by
    second.posted_at = timezone.now()
    second.save()

    assert list(
        StockAdjustment.objects.filter(pk__in=[first.pk, second.pk]).values_list(
            "open_guard", flat=True
        )
    ) == [None, None]
    # Two closed sheets coexist; a third can still open, so the guard released with the close.
    make_adjustment()


# --------------------------------------------------------------------------------- the lines


def test_the_stock_adjustment_line_table_is_exactly_the_spec_table():
    """§1: the line's columns and their types, including the 3dp quantities and 2dp money."""
    assert field_names(StockAdjustmentLine) == {
        "id",
        "adjustment",
        "product",
        "expected_qty",
        "state",
        "counted_qty",
        "difference_qty",
        "unit_cost",
        "cause_code",
        "note",
        "touched_by",
        "touched_at",
    }

    columns = column_types("inventory_stockadjustmentline")
    assert columns["expected_qty"] == "decimal(10,3)"
    assert columns["counted_qty"] == "decimal(10,3)"
    assert columns["difference_qty"] == "decimal(10,3)"
    assert columns["unit_cost"] == "decimal(12,2)"
    assert columns["state"] == "varchar(16)"
    assert columns["cause_code"] == "varchar(32)"
    assert columns["note"] == "varchar(500)"

    fields = {field.name: field for field in StockAdjustmentLine._meta.fields}
    assert fields["adjustment"].remote_field.on_delete is models.CASCADE
    assert fields["product"].remote_field.on_delete is models.PROTECT
    assert fields["state"].default == AdjustmentLineState.NOT_COUNTED


def test_one_line_per_product_per_document():
    """A1: two rows for one product would double-post one measurement."""
    adjustment = make_adjustment()
    product = make_product()
    make_line(adjustment, product)

    with pytest.raises(IntegrityError), transaction.atomic():
        make_line(adjustment, product)


def test_the_difference_check_refuses_a_stored_figure_that_does_not_add_up():
    """§1 CHECK: `difference_qty = counted_qty - expected_qty`, stored, never recomputed."""
    adjustment = make_adjustment()
    product = make_product()

    with pytest.raises(IntegrityError), transaction.atomic():
        make_line(
            adjustment,
            product,
            state=AdjustmentLineState.COUNTED,
            expected_qty=Decimal("5.000"),
            counted_qty=Decimal("3.000"),
            difference_qty=Decimal("3.000"),
        )


def test_a_counted_quantity_requires_a_stored_expectation():
    """§1 CHECK: a count without the figure it was measured against is meaningless."""
    adjustment = make_adjustment()
    with pytest.raises(IntegrityError), transaction.atomic():
        make_line(
            adjustment,
            make_product(),
            state=AdjustmentLineState.COUNTED,
            counted_qty=Decimal("3.000"),
            difference_qty=Decimal("3.000"),
        )


def test_a_counted_line_requires_its_counted_quantity():
    """§1 CHECK: the state is stored, so COUNTED without a quantity is a contradiction."""
    adjustment = make_adjustment()
    with pytest.raises(IntegrityError), transaction.atomic():
        make_line(adjustment, make_product(), state=AdjustmentLineState.COUNTED)


def test_a_not_counted_line_carries_no_quantity_and_no_difference():
    """§1 CHECK: `NOT_COUNTED` is a blank row, not a zero."""
    adjustment = make_adjustment()
    with pytest.raises(IntegrityError), transaction.atomic():
        make_line(
            adjustment,
            make_product(),
            state=AdjustmentLineState.NOT_COUNTED,
            counted_qty=Decimal("0.000"),
            difference_qty=Decimal("0.000"),
        )


def test_a_unit_cost_belongs_to_a_positive_difference_only():
    """§1 CHECK: a loss takes its value from the layers it consumes, not from an entered cost."""
    adjustment = make_adjustment()
    with pytest.raises(IntegrityError), transaction.atomic():
        counted_line(adjustment, make_product(), "12.000", "9.000", unit_cost=Decimal("1.00"))

    # The same cost on a found-stock line is the normal case (ADR 0020).
    gain = counted_line(adjustment, make_product(), "9.000", "12.000", unit_cost=Decimal("1.00"))
    assert gain.unit_cost == Decimal("1.00")


def test_a_valid_counted_line_saves_with_the_state_it_was_given():
    """Control case: the CHECKs do not refuse an honest measurement."""
    adjustment = make_adjustment()
    line = counted_line(adjustment, make_product(), "12.000", "9.000", cause_code="MISSING")

    stored = StockAdjustmentLine.objects.get(pk=line.pk)
    assert stored.state == AdjustmentLineState.COUNTED
    assert stored.expected_qty == Decimal("12.000")
    assert stored.counted_qty == Decimal("9.000")
    assert stored.difference_qty == Decimal("-3.000")
    assert stored.cause_code == "MISSING"


# ------------------------------------------------------------------------------- immutability


def test_a_posted_adjustment_refuses_save_and_delete():
    """§1: `POSTED` is final — no edit, no delete, no un-post (ADR 0017 §5)."""
    adjustment = make_adjustment()
    adjustment.state = AdjustmentState.POSTED
    adjustment.number = 7
    adjustment.posted_by = adjustment.started_by
    adjustment.posted_at = timezone.now()
    adjustment.save()

    adjustment.note = "A DIFFERENT NOTE"
    with pytest.raises(InventoryRecordImmutable):
        adjustment.save()
    with pytest.raises(InventoryRecordImmutable):
        adjustment.delete()

    stored = StockAdjustment.objects.get(pk=adjustment.pk)
    assert stored.state == AdjustmentState.POSTED
    assert stored.note is None


def test_a_cancelled_adjustment_cannot_be_deleted():
    """ADR 0025 §4: a cancelled sheet stays in the list and history."""
    adjustment = make_adjustment()
    adjustment.state = AdjustmentState.CANCELLED
    adjustment.cancelled_by = adjustment.started_by
    adjustment.cancelled_at = timezone.now()
    adjustment.save()

    with pytest.raises(InventoryRecordImmutable):
        adjustment.delete()
    assert StockAdjustment.objects.filter(pk=adjustment.pk).exists()


def test_a_line_refuses_every_write_once_its_document_is_no_longer_open():
    """§1: line writes are the service's, and only while the sheet is `OPEN` (ADR 0017 §4)."""
    adjustment = make_adjustment()
    line = counted_line(adjustment, make_product(), "5.000", "4.000", cause_code="MISSING")

    adjustment.state = AdjustmentState.POSTED
    adjustment.number = 1
    adjustment.posted_by = adjustment.started_by
    adjustment.posted_at = timezone.now()
    adjustment.save()

    line.counted_qty = Decimal("1.000")
    line.difference_qty = Decimal("-4.000")
    with pytest.raises(InventoryRecordImmutable):
        line.save()
    with pytest.raises(InventoryRecordImmutable):
        line.delete()

    assert StockAdjustmentLine.objects.get(pk=line.pk).counted_qty == Decimal("4.000")


def test_the_note_is_stored_uppercased():
    """base.md input conventions: every text input is stored in its canonical uppercase form."""
    adjustment = make_adjustment(note="  lunchtime count ")
    assert adjustment.note == "LUNCHTIME COUNT"

    line = counted_line(adjustment, make_product(), "1.000", "1.000", note=" shelf two ")
    assert StockAdjustmentLine.objects.get(pk=line.pk).note == "SHELF TWO"


# ------------------------------------------------------------------------------------- admin


def test_both_models_are_registered_read_only_in_the_admin():
    """§1: both are registered read-only, so the admin cannot edit a posted count."""
    for model in (StockAdjustment, StockAdjustmentLine):
        model_admin = admin.site._registry[model]

        assert isinstance(model_admin, PostedDocumentAdmin)
        request = None  # the permission hooks must not consult the request
        assert model_admin.has_add_permission(request) is False
        assert model_admin.has_change_permission(request) is False
        assert model_admin.has_delete_permission(request) is False
        assert set(model_admin.get_readonly_fields(request)) == field_names(model)
