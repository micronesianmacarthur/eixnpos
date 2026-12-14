"""Response shape for `GET /api/dashboard` — the payload of dashboard spec §1.

Every field reads a DTO another app's service returned; no serializer here computes a figure.
The two output conventions are the project's (`docs/spec/README.md` §3, §4):

* money is a 2dp `Decimal` string (`MoneyField`), quantities a 3dp string (`QuantityField`);
* timestamps are ISO-8601 with the **shop offset** applied, so the frontend never converts.

`ShopDateTimeField` and `QuantityField` are declared here rather than imported from another
app: the rule is shared, the app boundary is not (the same choice `sales`, `close`,
`customers` and `inventory` each made for their own payloads).
"""

from __future__ import annotations

from datetime import UTC

from django.utils import timezone
from rest_framework import serializers

from eixnpos.core.money import MoneyField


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
    """`DECIMAL(10,3)` quantities as 3dp strings (README §3)."""

    def __init__(self, **kwargs):
        kwargs.setdefault("max_digits", 10)
        kwargs.setdefault("decimal_places", 3)
        super().__init__(**kwargs)


class OnAccountSerializer(serializers.Serializer):
    """The On Account line: how many sales used it and what they charged (PRD §2)."""

    count = serializers.IntegerField(source="on_account_count")
    total = MoneyField(source="on_account_total")


class SessionCardSerializer(serializers.Serializer):
    """The open session's band (§1, §2); every money figure is `session_totals`' own."""

    ref = serializers.CharField(source="reference")
    opened_at = ShopDateTimeField()
    opened_by = serializers.CharField()
    age_seconds = serializers.IntegerField()
    state = serializers.CharField()
    revenue = MoneyField()
    cash = MoneyField()
    card = MoneyField()
    on_account = OnAccountSerializer(source="*")


class LastSessionSerializer(serializers.Serializer):
    """The most recent posted session, shown when none is open (§1, PRD §2)."""

    ref = serializers.CharField(source="reference")
    closed_at = ShopDateTimeField()
    closed_by = serializers.CharField()
    revenue = MoneyField()


class TopProductSerializer(serializers.Serializer):
    """One ranked row: the sale line's own label, net quantity and net revenue (§3)."""

    sku = serializers.CharField()
    name = serializers.CharField()
    qty = QuantityField()
    revenue = MoneyField()


class Top5Serializer(serializers.Serializer):
    """The three anchored periods, all in one payload (§3)."""

    today = TopProductSerializer(many=True)
    week = TopProductSerializer(many=True)
    month = TopProductSerializer(many=True)


class ChartPointSerializer(serializers.Serializer):
    """One local day: `partial` is present only on today's running bucket (§4)."""

    day = serializers.DateField()
    revenue = MoneyField()
    sales = serializers.IntegerField()
    partial = serializers.BooleanField(required=False)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not data.get("partial"):
            data.pop("partial", None)
        return data


class ChartSerializer(serializers.Serializer):
    """The 30-day series; `from`/`to` are the inclusive local dates (§1, §4)."""

    from_ = serializers.DateField(source="start")
    to_ = serializers.DateField(source="end")
    points = ChartPointSerializer(many=True)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        return {"from": data["from_"], "to": data["to_"], "points": data["points"]}


class BackupSerializer(serializers.Serializer):
    """The newest run reduced to when it started and how it ended (§5).

    `id` is the run the card's **Export a copy** posts to (`/api/backups/{id}/export`, spec §6);
    it is the one field the action needs that the card itself does not render.
    """

    id = serializers.IntegerField()
    at = ShopDateTimeField()
    status = serializers.CharField()


class StockSerializer(serializers.Serializer):
    """The Stock alerts card's two counts (§5); the card links each to its filtered catalogue."""

    out = serializers.IntegerField()
    low = serializers.IntegerField()


class DashboardSerializer(serializers.Serializer):
    """§1's payload, one field per card."""

    as_of = ShopDateTimeField()
    session = SessionCardSerializer(allow_null=True)
    last_session = LastSessionSerializer(allow_null=True)
    top5 = Top5Serializer()
    chart = ChartSerializer()
    stock = StockSerializer()
    backup = BackupSerializer(allow_null=True)
