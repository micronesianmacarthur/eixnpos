"""Response shapes for the Suppliers API (docs/spec/suppliers.md §5, §6; PRD §4).

The split mirrors the rest of the project: serializers shape output, the service decides. Reads
of inventory — the active product count and receiving history — go through `services`, so these
classes never import inventory and never show a number this app made up (spec §5's circular-import
note).

Timestamps are UTC ISO-8601 instants (`DateTimeField`); the SPA formats them for display. Every
nullable text column renders ``null`` rather than the string ``"None"``, which is what a cleared
phone number or an audit row's absent old value means (spec/README §3, §7).
"""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from . import services
from .models import SupplierAuditEntry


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
    last_receiving_at = serializers.SerializerMethodField()

    def get_display_name(self, obj: Any) -> str:
        return services.display_name(obj)

    def get_status(self, obj: Any) -> str:
        return "ACTIVE" if obj.is_active else "ARCHIVED"

    def get_active_product_count(self, obj: Any) -> int:
        return services.active_product_count(obj)

    def get_last_receiving_at(self, obj: Any) -> Any:
        return services.last_receiving_at(obj)


class SupplierDetailSerializer(SupplierListSerializer):
    """The identity card plus the history card (PRD §4.2, spec §5).

    ``recent_receivings`` is the last ten records from inventory, relayed as inventory shaped
    them; ``[]`` until that app lands. Nothing here stores a receiving record or a product.
    """

    email = serializers.CharField(allow_null=True)
    address = serializers.CharField(allow_null=True)
    notes = serializers.CharField(allow_null=True)
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()
    recent_receivings = serializers.SerializerMethodField()

    def get_recent_receivings(self, obj: Any) -> list[dict[str, Any]]:
        return services.recent_receivings(obj, limit=10)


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
