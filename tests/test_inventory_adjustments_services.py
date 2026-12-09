"""The adjustment services of docs/spec/inventory-adjustments.md §3, §4 and §5.

Every test drives `inventory.adjustments` — the same door the routes, a script and a test use —
and asserts on the ledger the post wrote, not on the service's return value alone. The §9 rows
this file owns are Start scope, One open sheet, Authority, Open sheet is inert, Expected
snapshot, Measured difference, Refusal, Cost, Opening-stock boundary, Cause, Posted document,
Movement shape, Immutability, Numbering, Cancel, Report, Idempotency and Coupling. The two rows
that need a second connection — concurrency — live in `test_inventory_adjustments_concurrency.py`;
the schema rows live in `test_inventory_adjustments_model.py`.

Where a rule depends on "stock moved while the sheet was open", the movement is made through
`inventory.services.consume_fifo` with `source_type = SALE` — the exact call a sale makes — because
the sales app does not exist yet and the adjustment must be additive to whatever the ledger did.
"""

import ast
import subprocess
import sys
from datetime import UTC, datetime
from decimal import Decimal
from itertools import count
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from rest_framework.exceptions import PermissionDenied, ValidationError

from eixnpos.apps.app_settings.models import StoreSettings, TaxCategory
from eixnpos.apps.inventory import adjustments, services
from eixnpos.apps.inventory.models import (
    AdjustmentLineState,
    AdjustmentState,
    Category,
    FifoLayer,
    InventoryRecordImmutable,
    Product,
    Source,
    StockAdjustment,
    StockAdjustmentLine,
    StockMovement,
)
from eixnpos.core.errors import BusinessRule
from eixnpos.core.sequences import NumberSequence

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)


@pytest.fixture(autouse=True)
def adjustment_sequence():
    """The `adjustment` counter at zero, so a number in a test is the number the test drew."""
    NumberSequence.objects.update_or_create(name="adjustment", defaults={"next_value": 0})


def make_actor(role: str = "MANAGER") -> User:
    username = f"adj{next(_seq)}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_category(name: str | None = None) -> Category:
    return Category.objects.create(name=name or f"CAT {next(_seq)}")


def make_product(**overrides) -> Product:
    values = {
        "sku": f"adj-{next(_seq):04d}",
        "name": f"PRODUCT {next(_seq)}",
        "kind": Product.Kind.STOCKED,
        "tax_category": TaxCategory.objects.get(name="STANDARD"),
    }
    values.update(overrides)
    return Product.objects.create(**values)


def stocked(actor, qty="12.000", cost="1.00", **overrides) -> Product:
    """A stocked product with one opening layer, so it can be counted and adjusted."""
    product = make_product(**overrides)
    services.add_opening_stock(actor, product.pk, qty, cost, None)
    product.refresh_from_db()
    return product


def sell(actor, product: Product, qty) -> None:
    """Move stock the way a sale does: consume FIFO under `SALE`, one row per layer."""
    services.consume_fifo(product.pk, qty, (Source.SALE, 1), actor)


def refused(call) -> BusinessRule:
    with pytest.raises(BusinessRule) as info:
        call()
    return info.value


def movement_rows(adjustment: StockAdjustment) -> list[StockMovement]:
    return list(
        StockMovement.objects.filter(
            source_type=Source.ADJUSTMENT, source_id=adjustment.pk
        ).order_by("pk")
    )


# ---------------------------------------------------------------------------------- start §3


def test_start_seeds_the_scope_it_was_given():
    """§9 Start scope: ALL seeds every active stocked product, CATEGORY one, NONE nothing."""
    manager = make_actor()
    category = make_category()
    other = make_category()
    visible = stocked(manager, category=category, name="VISIBLE")
    other_visible = stocked(manager, category=other, name="OTHER VISIBLE")
    archived = stocked(manager, category=category, name="ARCHIVED")
    archived.is_active = False
    archived.save(update_fields=["is_active"])
    non_stock = make_product(kind=Product.Kind.NON_STOCK, category=category, name="NOT STOCKED")

    everything = adjustments.start(manager, {"kind": "ALL"}, "COUNT ERROR")
    assert set(
        StockAdjustmentLine.objects.filter(adjustment=everything).values_list(
            "product_id", flat=True
        )
    ) == {visible.pk, other_visible.pk}
    assert all(
        line.state == AdjustmentLineState.NOT_COUNTED
        for line in StockAdjustmentLine.objects.filter(adjustment=everything)
    )
    assert non_stock.pk not in set(
        StockAdjustmentLine.objects.filter(adjustment=everything).values_list(
            "product_id", flat=True
        )
    )
    assert archived.pk not in set(
        StockAdjustmentLine.objects.filter(adjustment=everything).values_list(
            "product_id", flat=True
        )
    )
    adjustments.cancel(manager, everything.pk)

    one_category = adjustments.start(
        manager, {"kind": "CATEGORY", "category_id": category.pk}, "COUNT ERROR"
    )
    assert list(
        StockAdjustmentLine.objects.filter(adjustment=one_category).values_list(
            "product_id", flat=True
        )
    ) == [visible.pk]
    adjustments.cancel(manager, one_category.pk)

    nothing = adjustments.start(manager, "NONE", "BROKEN")
    assert not StockAdjustmentLine.objects.filter(adjustment=nothing).exists()
    assert nothing.scope_kind == "NONE"
    assert nothing.scope_category_id is None


def test_a_category_scope_requires_a_real_category():
    """§6: `{scope:{kind,category_id}}` — a CATEGORY scope names the category it counts."""
    manager = make_actor()

    with pytest.raises(ValidationError):
        adjustments.start(manager, {"kind": "CATEGORY"}, "COUNT ERROR")

    with pytest.raises(ValidationError):
        adjustments.start(manager, {"kind": "CATEGORY", "category_id": 999_999}, "COUNT ERROR")

    with pytest.raises(ValidationError):
        adjustments.start(manager, {"kind": "ALL", "category_id": 1}, "COUNT ERROR")


def test_a_second_start_is_refused_naming_the_open_sheet():
    """§9 One open sheet: the refusal names the sheet, who started it and when (ADR 0025 §2)."""
    manager = make_actor()
    first = adjustments.start(manager, "NONE", "COUNT ERROR")

    rule = refused(lambda: adjustments.start(manager, "ALL", "BROKEN"))

    assert rule.code == "open_adjustment_exists"
    assert rule.status_code == 409
    assert rule.fields["adjustment_id"] == first.pk
    assert rule.fields["started_by"] == manager.display_name
    assert manager.display_name in rule.message
    assert StockAdjustment.objects.filter(state=AdjustmentState.OPEN).count() == 1


# ------------------------------------------------------------------------------- authority §7


def test_authority_is_enforced_in_the_service_not_only_the_view():
    """§9 Authority: cashier start/cancel/post/preview are 403; count and reset are allowed."""
    cashier = make_actor("CASHIER")
    manager = make_actor("MANAGER")
    product = stocked(manager)
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")

    with pytest.raises(PermissionDenied):
        adjustments.start(cashier, "NONE", "COUNT ERROR")
    with pytest.raises(PermissionDenied):
        adjustments.preview(cashier, adjustment.pk)
    with pytest.raises(PermissionDenied):
        adjustments.post(cashier, adjustment.pk)
    with pytest.raises(PermissionDenied):
        adjustments.cancel(cashier, adjustment.pk)

    line = adjustments.count(cashier, adjustment.pk, product.pk, "11.000")
    assert line.counted_qty == Decimal("11.000")
    adjustments.reset(cashier, line.pk)
    assert StockAdjustmentLine.objects.get(pk=line.pk).state == AdjustmentLineState.NOT_COUNTED


def test_an_archived_or_signed_out_account_cannot_count():
    """core.md §6 / ADR 0016: a role is a capability, and a non-account has none."""
    manager = make_actor()
    product = stocked(manager)
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")
    manager.is_active = False
    manager.save(update_fields=["is_active"])

    with pytest.raises(PermissionDenied):
        adjustments.count(manager, adjustment.pk, product.pk, "1.000")
    with pytest.raises(PermissionDenied):
        adjustments.post(manager, adjustment.pk)


# ------------------------------------------------------------------------ open sheet is inert


def test_counting_an_open_sheet_changes_no_stock_figure():
    """§9 Open sheet is inert: on-hand, valuation, low stock and the ledger are unchanged."""
    manager = make_actor()
    product = stocked(manager, qty="12.000", cost="1.00", min_stock_level=Decimal("20.000"))
    before_valuation = services.inventory_valuation().total
    before_low_stock = [row.id for row in services.low_stock()]
    before_movements = StockMovement.objects.count()

    adjustment = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, product.pk, "1.000", note="shelf empty")
    adjustments.reset(
        manager,
        StockAdjustmentLine.objects.get(adjustment=adjustment, product=product).pk,
    )
    adjustments.count(manager, adjustment.pk, product.pk, "2.000")

    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("12.000")
    assert services.inventory_valuation().total == before_valuation
    assert [row.id for row in services.low_stock()] == before_low_stock
    assert StockMovement.objects.count() == before_movements
    assert FifoLayer.objects.get(product=product).qty_remaining == Decimal("12.000")


# ------------------------------------------------------------------------- expected snapshot A2


def test_expected_is_captured_on_the_first_count_and_kept_on_a_re_save():
    """§9 Expected snapshot: 10:00's figure survives the 14:00 edit; only `reset` re-measures."""
    manager = make_actor()
    product = stocked(manager, qty="12.000")
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")

    line = adjustments.count(manager, adjustment.pk, product.pk, "9.000")
    assert line.expected_qty == Decimal("12.000")
    assert line.difference_qty == Decimal("-3.000")

    sell(manager, product, "2.000")  # on-hand is 10 now; the sheet must not notice
    line = adjustments.count(manager, adjustment.pk, product.pk, "8.000")
    assert line.expected_qty == Decimal("12.000"), "a re-save keeps the first measurement"
    assert line.counted_qty == Decimal("8.000")
    assert line.difference_qty == Decimal("-4.000")

    adjustments.reset(manager, line.pk)
    reset_line = StockAdjustmentLine.objects.get(pk=line.pk)
    assert reset_line.expected_qty is None
    assert reset_line.difference_qty is None
    assert reset_line.counted_qty is None
    assert reset_line.state == AdjustmentLineState.NOT_COUNTED

    line = adjustments.count(manager, adjustment.pk, product.pk, "7.000")
    assert line.expected_qty == Decimal("10.000"), "after a reset the next count re-measures"
    assert line.difference_qty == Decimal("-3.000")


# -------------------------------------------------------------------------- measured difference


def test_post_applies_the_measured_difference_not_the_counted_quantity():
    """§9 Measured difference: counted 9 against 12, three sales, post ⇒ on-hand 6."""
    manager = make_actor()
    product = stocked(manager, qty="12.000", cost="1.00")
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, product.pk, "9.000", cause="MISSING")

    for _ in range(3):
        sell(manager, product, "1.000")
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("9.000")
    sale_movements = list(
        StockMovement.objects.filter(source_type=Source.SALE).values_list("qty_delta", flat=True)
    )

    posted = adjustments.post(manager, adjustment.pk)

    product.refresh_from_db()
    assert posted.state == AdjustmentState.POSTED
    assert product.on_hand_qty == Decimal("6.000"), "9 on hand less the measured 3"
    # The sales are additive history: they were not rewritten, re-costed or reversed.
    assert (
        list(
            StockMovement.objects.filter(source_type=Source.SALE).values_list(
                "qty_delta", flat=True
            )
        )
        == sale_movements
    )
    assert product.on_hand_qty == sum(
        StockMovement.objects.filter(product=product).values_list("qty_delta", flat=True),
        Decimal("0"),
    ), "on-hand equals the ledger's sum: the post is additive to the sales, not a rewrite"


def test_post_refuses_a_difference_larger_than_the_stock_on_hand():
    """§9 Refusal: 422 listing the line, sheet still OPEN, no movement, no number consumed."""
    manager = make_actor()
    product = stocked(manager, qty="12.000")
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, product.pk, "2.000", cause="MISSING")
    sell(manager, product, "8.000")  # counted 2 against 12 is -10; only 4 remains

    rule = refused(lambda: adjustments.post(manager, adjustment.pk))

    assert rule.code == "adjustment_blocked"
    assert rule.status_code == 422
    blockers = rule.fields["lines"]
    assert len(blockers) == 1
    assert blockers[0]["product_id"] == product.pk
    assert blockers[0]["counted_qty"] == "2.000"
    assert blockers[0]["on_hand_qty"] == "4.000"
    assert blockers[0]["delta"] == "-10.000"

    assert StockAdjustment.objects.get(pk=adjustment.pk).state == AdjustmentState.OPEN
    assert not movement_rows(adjustment)
    assert NumberSequence.objects.get(name="adjustment").next_value == 0
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("4.000")


def test_a_blocker_on_one_line_names_every_blocked_line():
    """§4 step 3: all blockers are collected before any write, not one per attempt."""
    manager = make_actor()
    first = stocked(manager, qty="2.000")
    second = stocked(manager, qty="2.000")
    adjustment = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, first.pk, "0.000", cause="MISSING")
    adjustments.count(manager, adjustment.pk, second.pk, "0.000", cause="MISSING")
    sell(manager, first, "1.000")
    sell(manager, second, "1.000")

    rule = refused(lambda: adjustments.post(manager, adjustment.pk))

    assert rule.code == "adjustment_blocked"
    assert {blocker["product_id"] for blocker in rule.fields["lines"]} == {first.pk, second.pk}
    assert StockAdjustmentLine.objects.filter(adjustment=adjustment).count() == 2


# ----------------------------------------------------------------------------------- cost §4


def test_preview_prefills_the_newest_layer_and_the_stored_cost_is_the_one_typed():
    """§9 Cost: the hint is the newest remaining layer's cost; the layer uses the typed cost."""
    manager = make_actor()
    product = make_product(name="FOUND STOCK")
    services.add_opening_stock(manager, product.pk, "10.000", "1.00", None)
    services.add_opening_stock(manager, product.pk, "5.000", "2.50", None)
    product.refresh_from_db()
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")

    counted = Decimal("18.000")  # 15 on hand, three found
    line = adjustments.count(manager, adjustment.pk, product.pk, counted)
    assert line.unit_cost is None

    preview = adjustments.preview(manager, adjustment.pk)
    row = next(item for item in preview.lines if item.product_id == product.pk)
    assert row.unit_cost_hint == Decimal("2.50")
    assert [blocker["code"] for blocker in row.blockers] == ["cost_required"]

    rule = refused(lambda: adjustments.post(manager, adjustment.pk))
    assert [blocker["code"] for blocker in rule.fields["lines"]] == ["cost_required"]

    adjustments.count(manager, adjustment.pk, product.pk, counted, unit_cost="2.00")
    stored = StockAdjustmentLine.objects.get(adjustment=adjustment, product=product)
    assert stored.unit_cost == Decimal("2.00")
    assert stored.expected_qty == Decimal("15.000"), "the re-save kept the first expectation"

    preview = adjustments.preview(manager, adjustment.pk)
    row = next(item for item in preview.lines if item.product_id == product.pk)
    assert row.value == Decimal("6.00")
    assert row.blockers == ()

    adjustments.post(manager, adjustment.pk)
    layer = FifoLayer.objects.get(product=product, source_type=Source.ADJUSTMENT)
    assert layer.qty_remaining == Decimal("3.000")
    assert layer.unit_cost == Decimal("2.00"), "the created layer carries the stated cost"
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("18.000")


def test_a_gain_on_a_product_with_no_layers_asks_for_opening_stock():
    """§9 Opening-stock boundary: 422 naming Opening Stock (PRD §3, ADR 0015)."""
    manager = make_actor()
    product = make_product(name="NEVER RECEIVED")  # no layer, no opening stock
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, product.pk, "5.000", unit_cost="1.00")

    rule = refused(lambda: adjustments.post(manager, adjustment.pk))

    assert rule.code == "adjustment_blocked"
    blocker = rule.fields["lines"][0]
    assert blocker["code"] == "opening_stock_required"
    assert "Opening Stock" in blocker["message"]
    assert not FifoLayer.objects.filter(product=product).exists()


# ---------------------------------------------------------------------------------- cause §5


def test_the_sheet_default_is_inherited_and_may_be_overridden():
    """§9 Cause: the manager's default applies to a new line and a counter can override it."""
    manager = make_actor()
    product = stocked(manager, qty="12.000")
    adjustment = adjustments.start(manager, "NONE", "BROKEN")

    inherited = adjustments.count(manager, adjustment.pk, product.pk, "10.000")
    assert inherited.cause_code == "BROKEN"

    overridden = adjustments.count(manager, adjustment.pk, product.pk, "9.000", cause="MISSING")
    assert overridden.cause_code == "MISSING"

    other = stocked(manager, qty="5.000")
    adjustments.count(manager, adjustment.pk, other.pk, "4.000", cause="count_error")
    assert (
        StockAdjustmentLine.objects.get(adjustment=adjustment, product=other).cause_code
        == "COUNT ERROR"
    )


def test_a_missing_cause_blocks_the_post():
    """§9 Cause: a line with a difference and no code cannot post (ADR 0022 §2)."""
    manager = make_actor()
    product = stocked(manager, qty="12.000")
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")
    line = adjustments.count(manager, adjustment.pk, product.pk, "9.000", cause="MISSING")
    line.cause_code = None
    line.save()

    rule = refused(lambda: adjustments.post(manager, adjustment.pk))

    assert [blocker["code"] for blocker in rule.fields["lines"]] == ["cause_required"]


def test_a_leaving_cause_cannot_explain_a_gain():
    """§9 Cause: BROKEN on a positive difference blocks; COUNT ERROR may go either way."""
    manager = make_actor()
    product = stocked(manager, qty="5.000")
    adjustment = adjustments.start(manager, "NONE", "BROKEN")
    adjustments.count(manager, adjustment.pk, product.pk, "8.000", unit_cost="1.00")

    rule = refused(lambda: adjustments.post(manager, adjustment.pk))
    assert [blocker["code"] for blocker in rule.fields["lines"]] == ["cause_direction"]

    adjustments.count(manager, adjustment.pk, product.pk, "8.000", cause="OTHER", unit_cost="1.00")
    adjustments.post(manager, adjustment.pk)
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("8.000")


def test_a_zero_difference_line_carries_no_cause():
    """§7: the cause explains a difference; a confirmation has nothing to explain."""
    manager = make_actor()
    product = stocked(manager, qty="5.000")
    adjustment = adjustments.start(manager, "NONE", "BROKEN")

    line = adjustments.count(manager, adjustment.pk, product.pk, "5.000")

    assert line.difference_qty == Decimal("0.000")
    assert line.cause_code is None


# ------------------------------------------------------------------------ posted document §7


def test_a_posted_document_keeps_every_line_and_moves_only_the_differences():
    """§9 Posted document: every line appears; zero-difference and uncounted lines move nothing."""
    manager = make_actor()
    unchanged = stocked(manager, qty="5.000", cost="1.00", name="MATCHED")
    differing = stocked(manager, qty="5.000", cost="1.00", name="LOST")
    skipped = stocked(manager, qty="5.000", cost="1.00", name="SKIPPED")
    adjustment = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, unchanged.pk, "5.000")
    adjustments.count(manager, adjustment.pk, differing.pk, "3.000", cause="MISSING")

    posted = adjustments.post(manager, adjustment.pk)

    assert posted.state == AdjustmentState.POSTED
    lines = {
        line.product_id: line for line in StockAdjustmentLine.objects.filter(adjustment=posted)
    }
    assert set(lines) == {unchanged.pk, differing.pk, skipped.pk}
    assert lines[unchanged.pk].state == AdjustmentLineState.COUNTED
    assert lines[unchanged.pk].difference_qty == Decimal("0.000")
    assert lines[skipped.pk].state == AdjustmentLineState.NOT_COUNTED
    assert lines[skipped.pk].counted_qty is None

    movements = movement_rows(posted)
    assert len(movements) == 1, "one counted difference, one layer consumed"
    assert movements[0].product_id == differing.pk
    assert movements[0].qty_delta == Decimal("-2.000")
    assert Product.objects.get(pk=skipped.pk).on_hand_qty == Decimal("5.000")


def test_a_loss_spanning_two_layers_writes_one_movement_per_layer():
    """§9 Movement shape: two layers, two movements, both ADJUSTMENT with the document's id."""
    manager = make_actor()
    product = make_product(name="TWO LAYERS")
    services.add_opening_stock(manager, product.pk, "5.000", "1.00", None)
    services.add_opening_stock(manager, product.pk, "10.000", "2.50", None)
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("15.000")

    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")
    adjustments.count(
        manager, adjustment.pk, product.pk, "7.000", cause="MISSING", note="case fell"
    )
    posted = adjustments.post(manager, adjustment.pk)

    movements = movement_rows(posted)
    assert [(row.qty_delta, row.unit_cost) for row in movements] == [
        (Decimal("-5.000"), Decimal("1.00")),
        (Decimal("-3.000"), Decimal("2.50")),
    ]
    assert {row.source_id for row in movements} == {posted.pk}
    assert {row.operator_id for row in movements} == {manager.pk}
    assert {row.note for row in movements} == {"MISSING — CASE FELL"}
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("7.000")


def test_a_gain_writes_one_movement_and_one_layer():
    """§4: a positive line is one guarded update, one movement and one layer at the stated cost."""
    manager = make_actor()
    product = stocked(manager, qty="5.000", cost="1.00")
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, product.pk, "8.000", cause="OTHER", unit_cost="1.75")
    posted = adjustments.post(manager, adjustment.pk)

    movements = movement_rows(posted)
    assert len(movements) == 1
    assert movements[0].qty_delta == Decimal("3.000")
    assert movements[0].unit_cost == Decimal("1.75")
    assert movements[0].on_hand_after == Decimal("8.000")
    assert FifoLayer.objects.filter(product=product, unit_cost=Decimal("1.75")).count() == 1
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("8.000")


# ----------------------------------------------------------------------------- immutability §1


def test_a_posted_document_cannot_be_counted_reset_cancelled_or_posted_again():
    """§9 Immutability: every service write on a POSTED document is a 409, and the model refuses."""
    manager = make_actor()
    product = stocked(manager, qty="5.000")
    adjustment = adjustments.start(manager, "ALL", "COUNT ERROR")
    line = adjustments.count(manager, adjustment.pk, product.pk, "4.000", cause="MISSING")
    posted = adjustments.post(manager, adjustment.pk)

    for call in (
        lambda: adjustments.count(manager, posted.pk, product.pk, "1.000"),
        lambda: adjustments.reset(manager, line.pk),
        lambda: adjustments.cancel(manager, posted.pk),
        lambda: adjustments.post(manager, posted.pk),
        lambda: adjustments.preview(manager, posted.pk),
    ):
        assert refused(call).code == "not_open"

    posted.note = "CHANGED"
    with pytest.raises(InventoryRecordImmutable):
        posted.save()
    with pytest.raises(InventoryRecordImmutable):
        posted.delete()
    assert movement_rows(posted)[0].qty_delta == Decimal("-1.000")


# -------------------------------------------------------------------------------- numbering §5


def test_numbering_is_gapless_across_a_cancelled_sheet():
    """§9 Numbering: first post ADJ-000001; a cancelled sheet leaves no gap."""
    manager = make_actor()
    product = stocked(manager, qty="5.000")

    first = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, first.pk, product.pk, "4.000", cause="MISSING")
    posted_first = adjustments.post(manager, first.pk)
    assert posted_first.number == 1
    assert adjustments.reference(posted_first.number) == "ADJ-000001"

    abandoned = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, abandoned.pk, product.pk, "1.000", cause="MISSING")
    cancelled = adjustments.cancel(manager, abandoned.pk, "started by mistake")
    assert cancelled.number is None
    assert cancelled.state == AdjustmentState.CANCELLED

    second = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, second.pk, product.pk, "3.000", cause="MISSING")
    posted_second = adjustments.post(manager, second.pk)

    assert posted_second.number == 2, "the cancelled sheet consumed no number"
    assert adjustments.reference(posted_second.number) == "ADJ-000002"
    assert list(
        StockAdjustment.objects.filter(state=AdjustmentState.POSTED)
        .order_by("number")
        .values_list("number", flat=True)
    ) == [1, 2]


# ----------------------------------------------------------------------------------- cancel


def test_cancel_keeps_the_lines_posts_nothing_and_is_final():
    """§9 Cancel: manager-only, lines kept, nothing posted, excluded from the report."""
    manager = make_actor()
    product = stocked(manager, qty="5.000")
    adjustment = adjustments.start(manager, "ALL", "COUNT ERROR")
    line = adjustments.count(manager, adjustment.pk, product.pk, "2.000", cause="MISSING")

    cancelled = adjustments.cancel(manager, adjustment.pk, "wrong shelf")

    assert cancelled.state == AdjustmentState.CANCELLED
    assert cancelled.cancelled_by_id == manager.pk
    assert cancelled.cancelled_at is not None
    assert cancelled.number is None
    assert StockAdjustmentLine.objects.filter(pk=line.pk).exists(), "the lines are the record"
    assert not movement_rows(cancelled)
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("5.000")

    assert refused(lambda: adjustments.cancel(manager, adjustment.pk)).code == "not_open"
    assert adjustments.report().results == ()


# ------------------------------------------------------------------------------------ report


def test_the_report_sums_by_cause_over_the_filtered_period():
    """§9 Report: summary by cause equals the sum of its lines; posted documents only."""
    manager = make_actor()
    tea = stocked(manager, qty="10.000", cost="2.00", name="TEA")
    oil = stocked(manager, qty="10.000", cost="3.00", name="OIL")

    first = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, first.pk, tea.pk, "7.000", cause="MISSING")
    adjustments.count(manager, first.pk, oil.pk, "9.000", cause="BROKEN")
    adjustments.post(manager, first.pk)

    # An open sheet and a cancelled one are not facts and must not appear.
    unposted = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, unposted.pk, tea.pk, "1.000", cause="MISSING")

    report = adjustments.report()

    assert report.count == 2
    rows = {row.product_id: row for row in report.results}
    assert rows[tea.pk].difference_qty == Decimal("-3.000")
    assert rows[tea.pk].value == Decimal("-6.00")
    assert rows[oil.pk].value == Decimal("-3.00")
    assert report.summary["lost"] == {"qty": "4.000", "value": "9.00"}
    assert report.summary["found"] == {"qty": "0.000", "value": "0.00"}
    assert report.summary["net"] == {"qty": "-4.000", "value": "-9.00"}

    causes = {row["cause_code"]: row for row in report.summary["causes"]}
    assert causes["MISSING"] == {"cause_code": "MISSING", "qty": "-3.000", "value": "-6.00"}
    assert causes["BROKEN"] == {"cause_code": "BROKEN", "qty": "-1.000", "value": "-3.00"}
    assert sum(Decimal(row["value"]) for row in report.summary["causes"]) == Decimal(
        report.summary["net"]["value"]
    )
    assert sum(row.value for row in report.results) == Decimal(report.summary["net"]["value"])

    assert adjustments.report(cause="MISSING").count == 1
    assert adjustments.report(product_id=oil.pk).count == 1
    assert adjustments.report(direction="GAIN").count == 0
    assert adjustments.report(direction="LOSS").count == 2


def test_a_late_evening_post_lands_in_its_local_day(monkeypatch):
    """§9 Report bucketing: a 23:40 local post lands in that local day, not the UTC one."""
    StoreSettings.objects.update(timezone="America/New_York")
    manager = make_actor()
    product = stocked(manager, qty="5.000", cost="1.00")
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, product.pk, "4.000", cause="MISSING")

    # 2026-12-10T04:40Z is 2026-12-09T23:40 in New York: the UTC date is the 10th, the local
    # date is the 9th, and the report must file it under the 9th (README §4).
    posted_at = datetime(2026, 12, 10, 4, 40, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: posted_at)
    posted = adjustments.post(manager, adjustment.pk)

    assert posted.posted_at == posted_at
    assert adjustments.report(date_from="2026-12-09", date_to="2026-12-09").count == 1
    assert adjustments.report(date_from="2026-12-10", date_to="2026-12-10").count == 0
    assert adjustments.report(date_from="2026-12-09", date_to="2026-12-10").count == 1


# ------------------------------------------------------------------------------- idempotency


def test_a_replayed_post_returns_the_first_document_and_writes_no_second_movement():
    """§9 Idempotency: a replay returns the first result, never a second movement."""
    manager = make_actor()
    product = stocked(manager, qty="5.000", cost="1.00")
    adjustment = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, product.pk, "3.000", cause="MISSING")

    first = adjustments.post(manager, adjustment.pk, "post-key-1")
    replay = adjustments.post(manager, adjustment.pk, "post-key-1")

    assert replay.pk == first.pk
    assert replay.state == AdjustmentState.POSTED
    assert len(movement_rows(first)) == 1
    assert NumberSequence.objects.get(name="adjustment").next_value == 1


def test_the_post_idempotency_key_cannot_be_reused_for_a_different_document():
    """README §6: a key reused with a different body is a 409, not a second post."""
    manager = make_actor()
    product = stocked(manager, qty="5.000")
    first = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, first.pk, product.pk, "4.000", cause="MISSING")
    adjustments.post(manager, first.pk, "shared-key")

    second = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, second.pk, product.pk, "4.000", cause="MISSING")

    rule = refused(lambda: adjustments.post(manager, second.pk, "shared-key"))

    assert rule.code == "idempotency_key_reused"
    assert rule.status_code == 409
    assert StockAdjustment.objects.get(pk=second.pk).state == AdjustmentState.OPEN


# ----------------------------------------------------------------------------------- reads


def test_the_open_sheet_read_omits_the_blind_figures():
    """§2/ADR 0024: an open sheet's read carries no expected quantity, difference or cost."""
    manager = make_actor()
    product = stocked(manager, qty="12.000")
    adjustment = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, product.pk, "9.000", cause="MISSING")

    open_line = adjustments.read_lines(adjustment)[0]
    assert open_line.counted_qty == Decimal("9.000")
    assert open_line.expected_qty is None
    assert open_line.difference_qty is None
    assert open_line.unit_cost is None

    posted = adjustments.post(manager, adjustment.pk)
    posted_line = adjustments.read_lines(posted)[0]
    assert posted_line.expected_qty == Decimal("12.000")
    assert posted_line.difference_qty == Decimal("-3.000")


def test_the_summary_counts_coverage_from_the_stored_states():
    """PRD count coverage: how many lines were counted and how many were skipped (ADR 0023)."""
    manager = make_actor()
    counted_product = stocked(manager, qty="5.000", name="COUNTED")
    stocked(manager, qty="5.000", name="SKIPPED")
    adjustment = adjustments.start(manager, "ALL", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, counted_product.pk, "5.000")

    summary = adjustments.summary_of(adjustments.get_adjustment(adjustment.pk))

    assert (summary.lines, summary.counted, summary.not_counted) == (2, 1, 1)
    assert summary.reference is None
    assert summary.scope_kind == "ALL"


# ---------------------------------------------------------------------------------- coupling


ADJUSTMENTS_PATH = Path("src/eixnpos/apps/inventory/adjustments.py")
INVENTORY_PREFIX = "eixnpos.apps.inventory"


def test_importing_adjustments_in_a_clean_interpreter_imports_no_other_apps_models():
    """§9 Coupling: `import inventory.adjustments` loads no other app's models."""
    script = "\n".join(
        [
            "import sys",
            "import django",
            "django.setup()",
            "import importlib",
            "import json",
            "baseline = set(sys.modules)",
            "importlib.import_module('eixnpos.apps.inventory.adjustments')",
            "leaks = sorted(",
            "    m for m in sys.modules",
            "    if m.startswith('eixnpos.apps.') and m not in baseline",
            f"    and not m.startswith({INVENTORY_PREFIX!r})",
            ")",
            "print(json.dumps(leaks))",
        ]
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(Path.home()),
            "PYTHONPATH": "src",
            "DJANGO_SETTINGS_MODULE": "eixnpos.settings.dev",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "[]", f"adjustments imported another app's modules: {proc.stdout}"


def test_adjustments_imports_only_its_own_services_and_the_kernel():
    """§3: this module's declared edges are its own app, the kernel, and a local shop-tz read."""
    tree = ast.parse(ADJUSTMENTS_PATH.read_text(encoding="utf-8"))
    app_imports = []
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        app_imports.extend(name for name in names if name.startswith("eixnpos.apps."))

    assert app_imports, "the module must still name its own app"
    for name in app_imports:
        if name.startswith(INVENTORY_PREFIX):
            continue
        assert name == "eixnpos.apps.app_settings.services", (
            f"adjustments imports {name}; the only cross-app read is the shop timezone"
        )

    module_level = {
        id(node) for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))
    }
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.level != 0 or not node.module:
            continue
        if node.module.startswith("eixnpos.apps.app_settings"):
            assert id(node) not in module_level, (
                "the shop timezone read must be function-local, or importing adjustments loads "
                "another app's modules"
            )

    assert "app_settings" in ADJUSTMENTS_PATH.read_text(encoding="utf-8")
