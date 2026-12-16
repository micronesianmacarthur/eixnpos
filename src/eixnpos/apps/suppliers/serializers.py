"""Response shapes for the Suppliers API (docs/spec/suppliers.md §5, §6; PRD §4).

The split mirrors the rest of the project: serializers shape output, the service decides. Reads
of inventory — the active product count and receiving history — go through `services`, so these
classes never import inventory and never show a number this app made up (spec §5's circular-import
note).

Timestamps are ISO-8601 with the **shop offset** applied (`ShopDateTimeField`), so the SPA renders
them as-is and never converts in the browser (spec/README §4, frontend §5). The two derived
instants — `last_receiving_at` and a relayed receiving row's `at` — go through the same field even
though neither is a column on this app's model. Every nullable text column renders ``null`` rather
than the string ``"None"``, which is what a cleared phone number or an audit row's absent old
value means (spec/README §3, §7).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from django.utils import timezone
from rest_framework import serializers

from eixnpos.core.money import quantize_money

from . import services
from .models import SupplierAuditEntry


class ShopDateTimeField(serializers.DateTimeField):
    """ISO-8601 with the shop offset applied (spec/README §4, frontend §5).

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


class ShopInstantField(serializers.SerializerMethodField):
    """A computed instant, rendered the way `ShopDateTimeField` renders a stored one (README §4).

    `last_receiving_at` is inventory's answer, not a column on `Supplier`, so it cannot be a
    `ShopDateTimeField`; without this the method's `datetime` would reach the JSON encoder, which
    writes UTC. The method keeps returning the service's value and this field owns the offset.
    """

    def to_representation(self, value):
        return ShopDateTimeField().to_representation(super().to_representation(value))


class SupplierListSerializer(serializers.Serializer):
    """One row of `/api/suppliers` (PRD §4.1): identity, contact, status and the two counts.

    The active-product count and last-receiving date are inventory's (spec §5); while inventory
    is absent they render ``0`` and ``null`` — the same values the screen shows for a supplier
    that has never had stock.
    """

    id = serializers.IntegerField()
    name = serializers.CharField()
    display_name = serializers.SerializerMethodField()
    contact_person = serializers.CharField(allow_null=True)
    phone = serializers.CharField(allow_null=True)
    is_active = serializers.BooleanField()
    status = serializers.SerializerMethodField()
    version = serializers.IntegerField()
    active_product_count = serializers.SerializerMethodField()
    last_receiving_at = ShopInstantField()

    def get_display_name(self, obj: Any) -> str:
        return services.display_name(obj)

    def get_status(self, obj: Any) -> str:
        return "ACTIVE" if obj.is_active else "ARCHIVED"

    def get_active_product_count(self, obj: Any) -> int:
        return services.active_product_count(obj)

    def get_last_receiving_at(self, obj: Any) -> datetime | None:
        return services.last_receiving_at(obj)


class SupplierProductSerializer(serializers.Serializer):
    """One product defaulting to the supplier (PRD §4.2 card 2).

    Only what the card prints and links with: the id the row's link needs, the name and SKU the
    operator scans, and the on-hand the card states. Inventory owns all four values; this app
    relays them (spec §5). `on_hand_qty` is a 3dp quantity string (README §3), exactly as the
    catalogue API writes it.
    """

    id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    on_hand_qty = serializers.DecimalField(max_digits=10, decimal_places=3)


class SupplierDetailSerializer(SupplierListSerializer):
    """The identity card plus the products and history cards (PRD §4.2, spec §5).

    ``recent_receivings`` is the last ten records from inventory, relayed as inventory shaped
    them except for the one instant each row carries; ``products`` is the same relay for the
    active products whose default supplier this is, so the detail page draws PRD §4.2's cards
    from this one read. Nothing here stores a receiving record or a product.
    """

    email = serializers.CharField(allow_null=True)
    address = serializers.CharField(allow_null=True)
    notes = serializers.CharField(allow_null=True)
    created_at = ShopDateTimeField()
    updated_at = ShopDateTimeField()
    products = serializers.SerializerMethodField()
    recent_receivings = serializers.SerializerMethodField()

    def get_products(self, obj: Any) -> list[dict[str, Any]]:
        return SupplierProductSerializer(services.default_products(obj), many=True).data

    def get_recent_receivings(self, obj: Any) -> list[dict[str, Any]]:
        field = ShopDateTimeField()
        return [
            {
                **row,
                "at": field.to_representation(row["at"]),
                # Money crosses the API as a 2dp string (base.md); a bare `Decimal` renders as a
                # JSON number, and the client's `parseMoney` calls `.trim()` on it — the supplier
                # page went white on `total_cost: 50.88` until this line existed.
                "total_cost": f"{quantize_money(row['total_cost']):.2f}",
            }
            for row in services.recent_receivings(obj, limit=10)
        ]


class SupplierOptionSerializer(serializers.Serializer):
    """One `/api/suppliers/options` entry: the id a form submits and the name it shows (spec §6)."""

    id = serializers.IntegerField()
    name = serializers.CharField()


class SupplierAuditSerializer(serializers.ModelSerializer):
    """One immutable history row (PRD §5, §7), read-only.

    Values are text because history is evidence, not a recalculation (core.md §5). The actor is
    reported as identity so the trail stays readable after the account is archived; `source`
    distinguishes a quick-create from receiving or the product form.
    """

    actor = serializers.SerializerMethodField()
    field = serializers.CharField(allow_null=True, read_only=True)
    old_value = serializers.CharField(allow_null=True, read_only=True)
    new_value = serializers.CharField(allow_null=True, read_only=True)
    reason = serializers.CharField(allow_null=True, read_only=True)
    source = serializers.CharField(allow_null=True, read_only=True)

    class Meta:
        model = SupplierAuditEntry
        fields = (
            "id",
            "at",
            "actor",
            "action",
            "field",
            "old_value",
            "new_value",
            "reason",
            "source",
        )

    def get_actor(self, obj: SupplierAuditEntry) -> dict[str, Any]:
        actor = obj.actor
        return {"id": actor.pk, "display_name": actor.display_name}
