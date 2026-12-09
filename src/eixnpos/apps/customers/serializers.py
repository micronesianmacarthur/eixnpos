"""Response shapes for the Customers API (docs/spec/customers.md §4, §5; README §3, §4, §6).

The split mirrors the rest of the project: serializers shape output, the services decide. Every
row here comes from a service DTO — none of these classes computes a balance, an available
credit or a running total of its own, so the screen and a script read the same numbers.

Two output conventions come from `docs/spec/README.md`:

* §3 — money is a 2dp ``Decimal`` string, never a JSON number (`MoneyField`); a missing amount
  stays ``null``, because "credit disabled" is not zero.
* §4 — timestamps are ISO-8601 with the **shop offset** applied, so the frontend never converts.
  `ShopDateTimeField` reads the configured zone through `app_settings.services.shop_tz()`
  function-locally (it is the same field `inventory.serializers` defines for its own payloads;
  the rule is shared, the app boundary is not).

Nullable text renders ``null`` rather than ``""`` or ``"None"``: a cleared phone number, an
absent reference and a reason nobody typed are all genuinely absent.
"""

from __future__ import annotations

from datetime import UTC
from typing import Any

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


class CustomerListSerializer(serializers.Serializer):
    """One row of `/api/customers` (PRD §5): identity, credit columns and the owner badge.

    The credit columns are the stored profile, so a disabled profile reports its zero limit and
    balance and the screen renders "—"; `available_credit` is the service's non-negative figure
    (PRD §2.4). `status` is the word the filter and the badge use.
    """

    id = serializers.IntegerField()
    name = serializers.CharField()
    email = serializers.CharField(allow_null=True)
    phone = serializers.CharField(allow_null=True)
    credit_enabled = serializers.BooleanField()
    credit_limit = MoneyField()
    credit_balance = MoneyField()
    available_credit = MoneyField()
    is_owner = serializers.BooleanField()
    is_active = serializers.BooleanField()
    status = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def get_status(self, obj: Any) -> str:
        return "ACTIVE" if obj.is_active else "ARCHIVED"


class CustomerDetailSerializer(CustomerListSerializer):
    """The customer detail card: identity, contact, credit profile and timestamps (PRD §6).

    ``duplicate_warning`` is the PRD §1.3 non-blocking notice on a create or a rename; it is
    never stored and is ``null`` on a plain read. The owner panel, activity, payments, purchase
    history and audit each have their own route, so this payload stays the record itself.
    """

    address = serializers.CharField(allow_null=True)
    initial_balance_set_at = ShopDateTimeField(allow_null=True)
    created_at = ShopDateTimeField()
    updated_at = ShopDateTimeField()
    duplicate_warning = serializers.CharField(allow_null=True)


class CustomerSearchHitSerializer(serializers.Serializer):
    """One F2 result: name, one contact hint and the credit figures (PRD §7).

    The till needs the eligibility hint and the available credit *before* it offers On Account,
    so both travel with the hit; an archived customer never appears.
    """

    id = serializers.IntegerField()
    name = serializers.CharField()
    contact = serializers.CharField(allow_null=True)
    credit_enabled = serializers.BooleanField()
    credit_balance = MoneyField()
    available_credit = MoneyField()


class PaymentSerializer(serializers.Serializer):
    """One payment receipt record (PRD §4.4): the `PAY-` number and the balance it left.

    The row is immutable, so this payload is the receipt: a later read shows the same amount,
    method, operator, note and remaining balance (PRD §14).
    """

    id = serializers.IntegerField()
    number = serializers.IntegerField()
    reference = serializers.CharField()
    customer_id = serializers.IntegerField()
    customer_name = serializers.CharField()
    amount = MoneyField()
    method = serializers.CharField()
    note = serializers.CharField(allow_null=True)
    operator_id = serializers.IntegerField()
    operator_name = serializers.CharField()
    at = ShopDateTimeField()
    balance_after = MoneyField()


class ActivitySerializer(serializers.Serializer):
    """One account-ledger row with its running balance (PRD §6.4, acceptance #12).

    `amount` is positive and `direction` carries the sign, the way the stored row records it;
    `running_balance` repeats the stored balance-after so a client never has to integrate the
    page. `payment_reference` is the `PAY-` number the receipt link opens and is null for a
    charge or a settlement.
    """

    id = serializers.IntegerField()
    at = ShopDateTimeField()
    kind = serializers.CharField()
    amount = MoneyField()
    direction = serializers.CharField()
    balance_after = MoneyField()
    running_balance = MoneyField()
    reference = serializers.CharField(allow_null=True)
    payment_id = serializers.IntegerField(allow_null=True)
    payment_reference = serializers.CharField(allow_null=True)
    sale_id = serializers.IntegerField(allow_null=True)


class CustomerAuditSerializer(serializers.Serializer):
    """One immutable customer-history row, Manager/Admin only (PRD §6.6, §9).

    Values are text because history is evidence; the actor is identity plus display name, so an
    archived account's rows stay readable.
    """

    id = serializers.IntegerField()
    at = ShopDateTimeField()
    actor_id = serializers.IntegerField()
    actor_name = serializers.CharField()
    action = serializers.CharField()
    field = serializers.CharField(allow_null=True)
    old_value = serializers.CharField(allow_null=True)
    new_value = serializers.CharField(allow_null=True)
    reason = serializers.CharField(allow_null=True)


class ContributionSerializer(serializers.Serializer):
    """One owner contribution in the owner panel (PRD §3.5).

    Inventory's row relayed as a DTO: the funded amount, what is still unapplied, when it was
    recorded, the receiving it belongs to (its supplier reference and supplier) and the operator
    who posted that receiving. `reference` is the `CONTRIB-` text a settlement quotes.
    """

    id = serializers.IntegerField()
    reference = serializers.CharField()
    amount = MoneyField()
    remaining = MoneyField()
    at = ShopDateTimeField()
    receiving_id = serializers.IntegerField()
    receiving_reference = serializers.CharField(allow_null=True)
    supplier_name = serializers.CharField()
    operator_id = serializers.IntegerField()
    operator_name = serializers.CharField()


class SettlementSerializer(serializers.Serializer):
    """One immutable settlement application in the owner panel (PRD §3.5, §3.6)."""

    id = serializers.IntegerField()
    contribution_id = serializers.IntegerField()
    contribution_reference = serializers.CharField()
    amount = MoneyField()
    operator_id = serializers.IntegerField()
    operator_name = serializers.CharField()
    at = ShopDateTimeField()


class OwnerPanelSerializer(serializers.Serializer):
    """The owner account panel (PRD §3.5): charge balance, remainder, rows and history.

    `owner_charge_balance` is the owner's credit balance — the same figure the credit card shows
    — and `unapplied_contribution_total` is inventory's aggregate, so the header and the rows
    below it cannot disagree. Every figure is read through a service; nothing here adds up a
    contribution list.
    """

    customer = CustomerDetailSerializer()
    owner_charge_balance = MoneyField()
    unapplied_contribution_total = MoneyField()
    contributions = ContributionSerializer(many=True)
    settlements = SettlementSerializer(many=True)
