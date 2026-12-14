"""Response shapes for the Inventory API (docs/spec/inventory.md §7, §8; README §3, §4).

The split mirrors the rest of the project: serializers shape output, the services decide. Every
row here is built from a service DTO or a model the service returned — none of these classes
computes a stock rule, a cost or a low-stock flag of its own, so the screen and a script see the
same numbers.

Two output conventions come from `docs/spec/README.md`:

* §3 — money is a 2dp ``Decimal`` string, never a JSON number (`MoneyField`); quantities are 3dp
  strings; the repack remainder keeps its exact decimal text because it is arithmetic evidence,
  not an amount anyone charges.
* §4 — timestamps are ISO-8601 with the **shop offset** applied, so the frontend never converts.
  `ShopDateTimeField` reads the configured zone through `app_settings.services.shop_tz()`
  function-locally: importing that app's serializer would load its models with this module.

Nullable text and amounts render ``null`` rather than ``"None"`` or zero: an absent supplier,
a cleared reference and a product with no minimum are all genuinely absent.
"""

from __future__ import annotations

from datetime import UTC
from typing import Any

from django.utils import timezone
from rest_framework import serializers

from eixnpos.core.money import MoneyField

from . import services
from .models import Category


class ShopDateTimeField(serializers.DateTimeField):
    """ISO-8601 with the shop offset applied (spec/README §4).

    DRF's own field renders in the process timezone, which is UTC by convention — right for
    storage, wrong for a screen that must not convert. A naive value can only come from a
    hand-written fixture, so it is read as UTC rather than guessed.
    """

    def to_representation(self, value):
        if value is None:
            return None
        # Function-local so this module never imports another app's modules at load (README §2.1).
        from eixnpos.apps.app_settings.services import shop_tz

        if timezone.is_naive(value):
            value = timezone.make_aware(value, UTC)
        return value.astimezone(shop_tz()).isoformat()


class QuantityField(serializers.DecimalField):
    """`DECIMAL(10,3)` stock quantities as 3dp strings (README §3)."""

    def __init__(self, **kwargs):
        kwargs.setdefault("max_digits", 10)
        kwargs.setdefault("decimal_places", 3)
        super().__init__(**kwargs)


class ProductSerializer(serializers.Serializer):
    """One catalogue row: identity, prices, stock and its level (PRD §1.2, §1.7).

    `stock_status` is the product's level as the service decided it — `OUT`, `LOW`, `OK` or `NA` —
    so the list's status column renders the same four states the `stock=` filter names, and the
    screen never re-derives a rule. `is_low_stock` stays for an older client that reads the
    boolean; it spells low only, and nothing new should use it. `category` is an identity pair
    rather than an id because every product screen renders the name.
    """

    id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    kind = serializers.CharField()
    is_pass_through = serializers.BooleanField()
    category = serializers.SerializerMethodField()
    supplier = serializers.IntegerField(source="supplier_id", allow_null=True)
    tax_category = serializers.IntegerField(source="tax_category_id")
    cost_price = MoneyField(allow_null=True)
    retail_price = MoneyField(allow_null=True)
    min_stock_level = QuantityField(allow_null=True)
    on_hand_qty = QuantityField()
    is_active = serializers.BooleanField()
    status = serializers.SerializerMethodField()
    stock_status = serializers.CharField()
    is_low_stock = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def get_category(self, obj: Any) -> dict[str, Any] | None:
        if obj.category_id is None:
            return None
        return {"id": obj.category_id, "name": obj.category_name}

    def get_status(self, obj: Any) -> str:
        return "ACTIVE" if obj.is_active else "ARCHIVED"

    def get_is_low_stock(self, obj: Any) -> bool:
        return services.is_low_stock(obj)


class CategorySerializer(serializers.ModelSerializer):
    """One category: the name a product selects and its archived state (PRD §1.6)."""

    class Meta:
        model = Category
        fields = ("id", "name", "is_archived")


class ValuationRowSerializer(serializers.Serializer):
    """One line of the FIFO valuation report: what a product still holds and what it is worth."""

    product_id = serializers.IntegerField()
    sku = serializers.CharField()
    qty = QuantityField()
    value = MoneyField()


class MovementLineSerializer(serializers.Serializer):
    """One FIFO layer behind a document row — what the expansion shows (PRD §3.4, spec §7)."""

    id = serializers.IntegerField()
    at = ShopDateTimeField()
    qty_delta = QuantityField()
    unit_cost = MoneyField(allow_null=True)
    on_hand_after = QuantityField()


class MovementDocumentSerializer(serializers.Serializer):
    """One ledger line as the screen renders it: a source document, not a FIFO layer (PRD §3.4).

    `qty_delta` is the document's summed change and `on_hand_after` the quantity its last layer
    left behind. `unit_cost` is `null` when the document's layers disagree — the screen prints
    "mixed" — and `note` follows the same rule, so a row never quotes one layer's text for all.
    `movements` carries the layers themselves, oldest first, without the document fields they
    share.
    """

    at = ShopDateTimeField()
    qty_delta = QuantityField()
    source_type = serializers.CharField()
    source_id = serializers.IntegerField(allow_null=True)
    on_hand_after = QuantityField()
    operator_id = serializers.IntegerField()
    operator_name = serializers.CharField()
    note = serializers.CharField(allow_null=True)
    unit_cost = MoneyField(allow_null=True)
    movements = MovementLineSerializer(many=True)


class _ReceivingHeaderSerializer(serializers.Serializer):
    """The identity every receiving payload carries: record, instant, supplier, operator."""

    id = serializers.IntegerField()
    at = ShopDateTimeField()
    supplier_id = serializers.IntegerField()
    supplier_name = serializers.CharField()
    supplier_ref = serializers.CharField(allow_null=True)
    operator_id = serializers.IntegerField()
    operator_name = serializers.CharField()


class ReceivingSummarySerializer(_ReceivingHeaderSerializer):
    """One row of the receiving history: supplier, operator and the immutable totals (PRD §13)."""

    line_count = serializers.IntegerField()
    total_cost = MoneyField()


class ReceivingLineSerializer(serializers.Serializer):
    """One immutable line snapshot: product identity, quantities, costs (PRD §2.4)."""

    id = serializers.IntegerField()
    product_id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    qty = QuantityField()
    unit_cost = MoneyField()
    retail_price = MoneyField()
    line_cost = MoneyField()
    update_master = serializers.BooleanField()


class ReceivingDetailSerializer(_ReceivingHeaderSerializer):
    """One posted delivery in full: header, owner contribution and its lines (spec §7).

    The lines are the snapshot the record wrote and nothing here is editable: a receiving record
    is append-only (PRD §2.2).
    """

    owner_contribution_amount = MoneyField(allow_null=True)
    total_cost = MoneyField()
    lines = ReceivingLineSerializer(many=True)


class MappingSideSerializer(serializers.Serializer):
    """One product of a mapping, as the MappingPicker names it (spec §8)."""

    id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()


class RepackMappingSerializer(serializers.Serializer):
    """A conversion rule in both directions, from the one stored ratio (PRD §4.6)."""

    id = serializers.IntegerField()
    parent = MappingSideSerializer()
    child = MappingSideSerializer()
    ratio = QuantityField()
    forward_label = serializers.CharField()
    reverse_label = serializers.CharField()


class RepackLayerSerializer(serializers.Serializer):
    """One layer in a preview: consumed (`layer_id` set) or about to be created (`null`)."""

    layer_id = serializers.IntegerField(allow_null=True)
    qty = QuantityField()
    unit_cost = MoneyField()


class RepackBlockerSerializer(serializers.Serializer):
    """One reason Confirm stays disabled, carrying the code the service would raise (PRD §4.7)."""

    code = serializers.CharField()
    message = serializers.CharField()
    field = serializers.CharField(allow_null=True)
    product_id = serializers.IntegerField(allow_null=True)


class RepackPlanSerializer(serializers.Serializer):
    """The server-computed preview the operator approves (spec §8, PRD §4.7).

    There is no editable cost field in this payload — `destination_unit_cost` is a consequence of
    the mapping and the layers, so it is output only. `remainder` is the exact arithmetic
    leftover the movement's note records, rendered as decimal text rather than a 2dp amount.
    """

    direction = serializers.CharField()
    mapping_id = serializers.IntegerField(allow_null=True)
    parent = ProductSerializer(allow_null=True)
    child = ProductSerializer(allow_null=True)
    ratio = QuantityField(allow_null=True)
    qty_parent = QuantityField()
    qty_child = QuantityField(allow_null=True)
    source_qty = QuantityField(allow_null=True)
    destination_qty = QuantityField(allow_null=True)
    source_available = QuantityField(allow_null=True)
    consumed = RepackLayerSerializer(many=True)
    created = RepackLayerSerializer(allow_null=True)
    consumed_total_cost = MoneyField(allow_null=True)
    destination_unit_cost = MoneyField(allow_null=True)
    remainder = serializers.SerializerMethodField()
    parent_on_hand_after = QuantityField(allow_null=True)
    child_on_hand_after = QuantityField(allow_null=True)
    blockers = RepackBlockerSerializer(many=True)

    def get_remainder(self, obj: Any) -> str | None:
        return None if obj.remainder is None else services.decimal_text(obj.remainder)


class RepackHistorySerializer(serializers.Serializer):
    """One executed repack: the immutable audit record the history lists (PRD §4.5, §13).

    `id` is the execution's `REPACK_CREATE` movement — the audit id the confirm dialog shows —
    and the consumed rows are the movements it wrote at the same instant.
    """

    id = serializers.IntegerField()
    direction = serializers.CharField()
    mapping_id = serializers.IntegerField()
    parent_id = serializers.IntegerField()
    parent_name = serializers.CharField()
    child_id = serializers.IntegerField()
    child_name = serializers.CharField()
    ratio = QuantityField()
    qty_parent = QuantityField()
    qty_child = QuantityField()
    consumed = RepackLayerSerializer(many=True)
    consumed_total_cost = MoneyField()
    destination_unit_cost = MoneyField()
    remainder = serializers.SerializerMethodField()
    operator_id = serializers.IntegerField()
    operator_name = serializers.CharField()
    at = ShopDateTimeField()

    def get_remainder(self, obj: Any) -> str:
        return services.decimal_text(obj.remainder)


class LayerSerializer(serializers.Serializer):
    """The FIFO layer a stock-adding POST wrote (opening stock, say), read-only."""

    id = serializers.IntegerField()
    product_id = serializers.IntegerField()
    qty = QuantityField(source="qty_received")
    unit_cost = MoneyField()
    at = ShopDateTimeField(source="received_at")
    source_type = serializers.CharField()


# ---------------------------------------------------------------------------------- settlement


class SettlementApplicationSerializer(serializers.Serializer):
    """The immutable application a settlement write produced (spec §7, PRD §6.4).

    Answered by `POST /api/contributions/{id}/settle` with the default 200, the way an action
    route answers its audit document: the amount applied, the contribution it came from and the
    manager or admin who applied it. A replay of the same `Idempotency-Key` answers this same
    row rather than a second application.
    """

    id = serializers.IntegerField()
    contribution_id = serializers.IntegerField()
    contribution_reference = serializers.CharField()
    amount = MoneyField()
    operator_id = serializers.IntegerField()
    operator_name = serializers.CharField()
    at = ShopDateTimeField()


# --------------------------------------------------------------------------------- adjustments


class AdjustmentSummarySerializer(serializers.Serializer):
    """One adjustment document as the list and the detail header render it (spec §2, §6).

    The coverage counts (`lines`, `counted`, `not_counted`) are the only quantities here: the
    header never carries an aggregate that could be inverted back into the ledger figure on an
    open sheet (ADR 0024). Expected quantities, differences and costs live on the *lines*, and
    `AdjustmentLineSerializer` omits them there while the sheet is `OPEN`.
    """

    id = serializers.IntegerField()
    reference = serializers.CharField(allow_null=True)
    state = serializers.CharField()
    started_by_id = serializers.IntegerField()
    started_by_name = serializers.CharField()
    started_at = ShopDateTimeField()
    scope_kind = serializers.CharField()
    scope_category_id = serializers.IntegerField(allow_null=True)
    default_cause = serializers.CharField()
    note = serializers.CharField(allow_null=True)
    posted_by_id = serializers.IntegerField(allow_null=True)
    posted_by_name = serializers.CharField(allow_null=True)
    posted_at = ShopDateTimeField(allow_null=True)
    cancelled_by_id = serializers.IntegerField(allow_null=True)
    cancelled_at = ShopDateTimeField(allow_null=True)
    cancel_reason = serializers.CharField(allow_null=True)
    version = serializers.IntegerField()
    lines = serializers.IntegerField()
    counted = serializers.IntegerField()
    not_counted = serializers.IntegerField()


class AdjustmentLineSerializer(serializers.Serializer):
    """One sheet row, shaped by the **document's state**, not by the caller's role (§2).

    Every role sees the same row. While the sheet is `OPEN`, `expected_qty`, `difference_qty`
    and `unit_cost` are not in the payload at all — not `null`, absent — because the service
    read (`adjustments.read_lines`) hands them over as `None` and this serializer drops them
    (ADR 0024 §1, §5). After posting or cancelling they are present, `null` where the line
    genuinely has none.
    """

    id = serializers.IntegerField()
    adjustment_id = serializers.IntegerField()
    product_id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    category_name = serializers.CharField(allow_null=True)
    is_archived = serializers.BooleanField()
    state = serializers.CharField()
    expected_qty = QuantityField(allow_null=True)
    counted_qty = QuantityField(allow_null=True)
    difference_qty = QuantityField(allow_null=True)
    unit_cost = MoneyField(allow_null=True)
    cause_code = serializers.CharField(allow_null=True)
    note = serializers.CharField(allow_null=True)
    touched_by_id = serializers.IntegerField()
    touched_by_name = serializers.CharField()
    touched_at = ShopDateTimeField()

    #: The three figures the blind rule removes from an open sheet (ADR 0024 §1).
    BLIND_FIELDS = ("expected_qty", "difference_qty", "unit_cost")

    def to_representation(self, instance: Any) -> dict[str, Any]:
        data = super().to_representation(instance)
        if self.context.get("blind"):
            for field in self.BLIND_FIELDS:
                data.pop(field, None)
        return data


class AdjustmentDetailSerializer(serializers.Serializer):
    """One sheet or document in full: its header, its coverage counts and its lines (§2, §6).

    `adjustment` is the same summary the list rows carry, and `lines` are the rows themselves.
    The two are separate keys because `lines` on the header is a **count**, and a document that
    showed a count where the screen expects rows would be a payload that lies about its shape.
    """

    adjustment = AdjustmentSummarySerializer()
    lines = AdjustmentLineSerializer(many=True)


class AdjustmentBlockerSerializer(serializers.Serializer):
    """One reason a post would be refused, as `details.lines[]` renders it (§4 step 4, §6).

    A per-line blocker names the product, the counted quantity, the on-hand the post saw and the
    delta it could not apply, so the screen can render it against that line. A header blocker
    (`nothing_counted`) has no line and carries `null` in those fields.
    """

    code = serializers.CharField()
    message = serializers.CharField()
    line_id = serializers.IntegerField(allow_null=True)
    product_id = serializers.IntegerField(allow_null=True)
    product = serializers.CharField(allow_null=True)
    counted_qty = QuantityField(allow_null=True)
    on_hand_qty = QuantityField(allow_null=True)
    delta = QuantityField(allow_null=True)


class AdjustmentPreviewLineSerializer(serializers.Serializer):
    """One line of the posting confirmation: the blind sheet, revealed (ADR 0024 §3)."""

    line_id = serializers.IntegerField()
    product_id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    state = serializers.CharField()
    expected_qty = QuantityField(allow_null=True)
    counted_qty = QuantityField(allow_null=True)
    difference_qty = QuantityField(allow_null=True)
    unit_cost = MoneyField(allow_null=True)
    unit_cost_hint = MoneyField(allow_null=True)
    value = MoneyField(allow_null=True)
    blockers = AdjustmentBlockerSerializer(many=True)


class AdjustmentPreviewSerializer(serializers.Serializer):
    """What approving the post will do: per-line figures, totals and every blocker (§3, §6)."""

    id = serializers.IntegerField()
    reference = serializers.CharField(allow_null=True)
    lines = AdjustmentPreviewLineSerializer(many=True)
    counted = serializers.IntegerField()
    not_counted = serializers.IntegerField()
    net_qty = QuantityField()
    net_value = MoneyField(allow_null=True)
    blockers = AdjustmentBlockerSerializer(many=True)


class AdjustmentReportLineSerializer(serializers.Serializer):
    """One variance row: the document, the product, the measurement and its ledger value (§6)."""

    line_id = serializers.IntegerField()
    adjustment_id = serializers.IntegerField()
    reference = serializers.CharField()
    posted_at = ShopDateTimeField()
    product_id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    cause_code = serializers.CharField(allow_null=True)
    expected_qty = QuantityField()
    counted_qty = QuantityField()
    difference_qty = QuantityField()
    unit_cost = MoneyField(allow_null=True)
    value = MoneyField()
    operator_id = serializers.IntegerField()
    operator_name = serializers.CharField()
