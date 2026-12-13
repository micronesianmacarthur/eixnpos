"""Request and response shapes for the settings API (docs/spec/app-settings.md §5).

The split mirrors the users API: a serializer parses and shapes, the service decides. Tab
payloads are deliberately *not* re-declared here — `app_settings.services.update` owns the
allowed fields per tab, the reason rule and the validation wording, so a script, a test and
the screen receive the same refusal. Declaring the fields twice would let a serializer drop
an unknown key before the service could refuse it.

Two output rules come from `docs/spec/README.md`:

* §3 — money and percentages are 2dp ``Decimal`` strings, never JSON floats. `MoneyField`
  (kernel) and `DecimalField` both emit ``"30.00"``; nothing here can emit a number.
* §4 — timestamps are ISO-8601 with the **shop offset** applied, so the frontend never
  converts. `ShopDateTimeField` reads the configured zone through `services.shop_tz()`.

Nullable text (an unset email, an audit row's cleared value) stays ``null`` rather than the
string ``"None"``; that is what `NullableCharField` is for.
"""

from __future__ import annotations

from datetime import UTC
from pathlib import Path
from typing import Any

from django.urls import reverse
from django.utils import timezone
from rest_framework import serializers

from eixnpos.core.money import MoneyField

from . import services
from .models import (
    SEED_BUSINESS_NAME,
    AppSettingsAuditEntry,
    StoreSettings,
    TaxCategory,
    TaxRate,
)


class ShopDateTimeField(serializers.DateTimeField):
    """ISO-8601 with the shop offset applied (spec/README §4).

    DRF's own field renders in the process timezone, which is UTC by convention — correct for
    storage, wrong for a screen that must not convert. A naive value can only come from a
    hand-written fixture, so it is read as UTC rather than guessed.
    """

    def to_representation(self, value):
        if value is None:
            return None
        if timezone.is_naive(value):
            value = timezone.make_aware(value, UTC)
        return value.astimezone(services.shop_tz()).isoformat()


class NullableCharField(serializers.CharField):
    """A character column where ``null`` means "not set" and must not render as ``"None"``."""

    def to_representation(self, value):
        return None if value is None else str(value)


class RawValueField(serializers.Field):
    """Hand one JSON value to the service untouched.

    Money, percentages and the shortcut map are parsed by `app_settings.validation`, which
    refuses a binary float and owns the message (spec/README §3). Coercing here — DRF's
    `DecimalField` happily turns ``30.5`` into a `Decimal` — would hide that refusal.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("allow_null", True)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        return data

    def to_representation(self, value):
        return value


# ------------------------------------------------------------------------------------- helpers


def public_logo_url(store: StoreSettings) -> str | None:
    """The logo's public URL, or ``None`` when the shop has not uploaded one (PRD §1).

    One expression, shared by the Business tab and the public shell read (ADR 0032), so the
    settings screen, the receipts and the sign-in card cannot disagree about the URL.
    """
    name = store.logo.name
    if not name:
        return None
    return reverse("business-logo-file", kwargs={"filename": Path(name).name})


# --------------------------------------------------------------------------------- responses


class BusinessSerializer(serializers.Serializer):
    """The Business info tab: identity, logo and the version its form saves against."""

    business_name = serializers.CharField()
    phone = serializers.CharField()
    email = serializers.SerializerMethodField()
    website = serializers.SerializerMethodField()
    logo_url = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def get_email(self, obj: StoreSettings) -> str | None:
        return obj.email

    def get_website(self, obj: StoreSettings) -> str | None:
        return obj.website

    def get_logo_url(self, obj: StoreSettings) -> str | None:
        """The public URL the receipts, close report and sign-in card render (PRD §1)."""
        return public_logo_url(obj)


class ShopSerializer(serializers.Serializer):
    """The four shell values any caller may read (ADR 0032; spec §5).

    The sign-in card needs the shop's identity before a session exists and the till needs the
    currency, so this is a projection of the same singleton rather than a second source. It
    carries no version and no management field: the tabs keep their MANAGER/ADMIN gate.
    """

    business_name = serializers.CharField()
    logo_url = serializers.SerializerMethodField()
    currency = serializers.CharField()
    timezone = serializers.CharField()

    def get_logo_url(self, obj: StoreSettings) -> str | None:
        return public_logo_url(obj)


class LocalisationSerializer(serializers.Serializer):
    """The Localisation tab, including the freeze state the screen renders as text (§3).

    `frozen_reference` is the same string the 409 carries — the session that closed and its
    shop-local day — so the read-only explanation and the refusal cannot disagree.
    """

    timezone = serializers.CharField()
    currency = serializers.CharField()
    frozen = serializers.SerializerMethodField()
    frozen_at = ShopDateTimeField(source="localisation_frozen_at")
    frozen_reference = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def get_frozen(self, obj: StoreSettings) -> bool:
        return obj.localisation_frozen_at is not None

    def get_frozen_reference(self, obj: StoreSettings) -> str | None:
        return services.freeze_reference() if obj.localisation_frozen_at is not None else None


class DefaultsSerializer(serializers.Serializer):
    """The Defaults tab: a percentage and an amount, both 2dp strings (spec/README §3)."""

    default_margin = serializers.DecimalField(max_digits=5, decimal_places=2)
    default_credit_limit = MoneyField()
    version = serializers.IntegerField()


class SecuritySerializer(serializers.Serializer):
    """The Security tab: the idle window in whole minutes (ADR 0012)."""

    idle_timeout_minutes = serializers.IntegerField()
    version = serializers.IntegerField()


class InterfaceSerializer(serializers.Serializer):
    """The Interface tab: the theme default and the effective shortcut map (PRD §5).

    `shortcuts` is every documented action, not only the rows that were rebound: an action
    without a row renders its code default, and the till's help overlay reads the same list.
    """

    theme_default = serializers.CharField()
    shortcuts = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def get_shortcuts(self, obj: StoreSettings) -> list[dict[str, object]]:
        return services.effective_shortcuts()


class TaxRateSerializer(serializers.ModelSerializer):
    """One rate version, read-only: money-shaped percentage output and its actor."""

    rate = serializers.DecimalField(max_digits=5, decimal_places=2, read_only=True)
    created_by = serializers.SerializerMethodField()

    class Meta:
        model = TaxRate
        fields = ("id", "rate", "effective_from", "reason", "created_by")

    def get_created_by(self, obj: TaxRate) -> dict[str, Any] | None:
        if obj.created_by is None:
            return None
        return {"id": obj.created_by_id, "display_name": obj.created_by.display_name}


class TaxCategorySerializer(serializers.ModelSerializer):
    """One Tax tab row: the band, its rate in force and its rate history (PRD §3).

    `current_rate` is ``null`` for a category created without a first rate version — the tab
    shows "no rate" instead of the endpoint refusing to render (spec §2). The archive warning's
    active-product count is not here: Inventory owns products, and the screen renders the number
    from the product list it reads for that category (PRD §3, spec §7).
    """

    is_archived = serializers.BooleanField(read_only=True)
    current_rate = serializers.SerializerMethodField()
    effective_from = serializers.SerializerMethodField()
    rates = serializers.SerializerMethodField()

    class Meta:
        model = TaxCategory
        fields = (
            "id",
            "name",
            "is_archived",
            "current_rate",
            "effective_from",
            "rates",
        )

    def get_current_rate(self, obj) -> str | None:
        row = services.current_tax_rate(obj)
        return None if row is None else str(row.rate)

    def get_effective_from(self, obj) -> str | None:
        row = services.current_tax_rate(obj)
        return None if row is None else row.effective_from.isoformat()

    def get_rates(self, obj) -> list[dict[str, Any]]:
        rows = obj.rates.order_by("-effective_from", "-pk")
        return TaxRateSerializer(rows, many=True).data


class DenominationSerializer(serializers.Serializer):
    """One denomination of the set the close screens count (PRD §7, spec §5).

    Read-only and relayed from `close.services.denomination_set`: the tab renders the coins and
    notes in sheet order, active first, with the retired ones still listed so history keeps
    resolving. Money is a 2dp string like every other amount (spec/README §3).
    """

    id = serializers.IntegerField()
    value = MoneyField()
    label = serializers.CharField()
    kind = serializers.CharField()
    display_order = serializers.IntegerField()
    is_active = serializers.BooleanField()
    version = serializers.IntegerField()


class DenominationCreateSerializer(serializers.Serializer):
    """`{value, label, kind, reason}` for a new coin or note (PRD §7).

    Every field is handed to the service as sent: `app_settings.validation` owns the 2dp money
    rule, the required label and the two kinds, and the relay audits the result. A declared
    `DecimalField` here would coerce a float before the service could refuse it (spec/README §3).
    """

    value = RawValueField()
    label = serializers.CharField(allow_blank=True, required=False)
    kind = serializers.CharField(allow_blank=True, required=False)
    reason = serializers.CharField(allow_blank=True, required=False)


class AuditEntrySerializer(serializers.ModelSerializer):
    """One settings-history row (PRD "Reporting requirements", §9), read-only.

    Values are text because history is evidence, not a recalculation (core.md §5). The actor
    is reported as identity only: the trail must stay readable after the account is archived.
    """

    at = ShopDateTimeField()
    actor = serializers.SerializerMethodField()
    field = NullableCharField(read_only=True)
    old_value = NullableCharField(read_only=True)
    new_value = NullableCharField(read_only=True)
    reason = NullableCharField(read_only=True)

    class Meta:
        model = AppSettingsAuditEntry
        fields = (
            "id",
            "at",
            "actor",
            "tab",
            "action",
            "field",
            "old_value",
            "new_value",
            "reason",
        )

    def get_actor(self, obj: AppSettingsAuditEntry) -> dict[str, Any]:
        actor = obj.actor
        return {
            "id": actor.pk,
            "display_name": actor.display_name,
            "username": actor.username,
        }


class FirstRunSerializer(serializers.Serializer):
    """The Business info card and banner state (PRD §8).

    `card_due` is the timestamp, exactly as the spec words it: the card is due while
    `first_run_completed_at` is null. `banner` is a separate fact — the business name is
    still the seeded placeholder — so skipping the card leaves the banner in place.
    """

    card_due = serializers.SerializerMethodField()
    banner = serializers.SerializerMethodField()
    completed_at = ShopDateTimeField(source="first_run_completed_at")
    business_name = serializers.CharField()

    def get_card_due(self, obj: StoreSettings) -> bool:
        return obj.first_run_completed_at is None

    def get_banner(self, obj: StoreSettings) -> bool:
        return obj.business_name == SEED_BUSINESS_NAME


# ----------------------------------------------------------------------------------- requests


class ReasonSerializer(serializers.Serializer):
    """`{reason}` for archive and reset-to-default; the service decides whether it is required.

    Blank is passed through so `app_settings.validation.clean_reason` answers "A reason is
    required for this change." — one wording wherever the refusal is raised (PRD §9).
    """

    reason = serializers.CharField(allow_blank=True, required=False)


class TaxCategoryCreateSerializer(serializers.Serializer):
    """`{name, reason}` for a new band; the service uppercases, validates and audits it."""

    name = serializers.CharField(allow_blank=True, required=False)
    reason = serializers.CharField(allow_blank=True, required=False)


class TaxRateCreateSerializer(serializers.Serializer):
    """`{rate, reason}` for a new rate version effective today; never an in-place edit."""

    rate = RawValueField()
    reason = serializers.CharField(allow_blank=True, required=False)


class InterfaceResetSerializer(serializers.Serializer):
    """`{action?}`: one action back to its default, or every action when omitted (PRD §5)."""

    action = serializers.CharField(allow_blank=True, allow_null=True, required=False)
