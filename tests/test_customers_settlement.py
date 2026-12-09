"""The settlement path across inventory and customers, and the close coupling read (spec §2, §7).

`inventory.services.settle_contribution` is the two-way edge's write half: it locks the
contribution row first, then `customers.services.apply_settlement_credit` locks the owner row
(README §2.1 rule 6). Every row of the acceptance list that is about that transaction is proved
here against both tables at once:

* a partial settlement reduces the owner's charge balance and the contribution's remainder by
  the same amount, and writes one immutable application plus one `SETTLEMENT` ledger row;
* an amount over the owner balance, or over the contribution's remainder, is refused with
  **both sides unchanged** — the refusal rolls the whole transaction back;
* a full settlement leaves the excess unapplied: there is no cash-out and no cross-contribution
  allocation, so the remainder waits for a future charge (PRD §3.6);
* a replayed `Idempotency-Key` answers the first application (`inventory.settlement`);
* `customers.services.cash_payments_in_session` counts cash only, inside a half-open window —
  the `close → customers` read (README §2.1).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from rest_framework.exceptions import PermissionDenied, ValidationError

from eixnpos.apps.customers import services as customer_services
from eixnpos.apps.customers.models import (
    ActivityKind,
    Customer,
    CustomerAccountActivity,
    CustomerPayment,
)
from eixnpos.apps.inventory import services as inventory_services
from eixnpos.apps.inventory.models import (
    OwnerContribution,
    ReceivingRecord,
    SettlementApplication,
)
from eixnpos.apps.suppliers.models import Supplier
from eixnpos.apps.users.models import Role, User
from eixnpos.core.errors import BusinessRule
from eixnpos.core.sequences import next_number

pytestmark = pytest.mark.django_db

USER_SEQUENCE = count(1)
NAME_SEQUENCE = count(1)


def make_user(role: str = Role.MANAGER.value) -> User:
    number = next(USER_SEQUENCE)
    return User.objects.create(
        username=f"settle{number}",
        display_name=f"SETTLEMENT {number}",
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
        is_staff=role == Role.ADMIN.value,
        is_superuser=role == Role.ADMIN.value,
    )


def make_owner(balance: str = "0.00", limit: str = "1000.00", *, owner: bool = True) -> Customer:
    return Customer.objects.create(
        name=f"OWNER {next(NAME_SEQUENCE)}",
        credit_enabled=True,
        credit_limit=Decimal(limit),
        credit_balance=Decimal(balance),
        is_owner=owner,
    )


def make_contribution(operator: User, amount: str = "500.00") -> OwnerContribution:
    supplier = Supplier.objects.create(name=f"SUPPLIER {next(NAME_SEQUENCE)}")
    record = ReceivingRecord.objects.create(
        supplier=supplier, operator=operator, supplier_ref=f"INV-{next(NAME_SEQUENCE):03d}"
    )
    return OwnerContribution.objects.create(
        record=record, amount=Decimal(amount), remaining=Decimal(amount)
    )


# ------------------------------------------------------------------------------------ settlement


def test_a_partial_settlement_reduces_both_sides():
    """§6 Settlement — a partial application reduces both the owner balance and the
    contribution remainder."""
    manager = make_user()
    owner = make_owner(balance="120.00")
    contribution = make_contribution(manager, "500.00")

    application = inventory_services.settle_contribution(manager, contribution.pk, "45.00")

    owner.refresh_from_db()
    contribution.refresh_from_db()
    assert owner.credit_balance == Decimal("75.00")
    assert contribution.remaining == Decimal("455.00")
    assert application.amount == Decimal("45.00")
    assert application.contribution_id == contribution.pk
    assert application.operator_id == manager.pk

    stored = SettlementApplication.objects.get(pk=application.id)
    assert stored.amount == Decimal("45.00")

    activity = CustomerAccountActivity.objects.get(customer=owner, kind=ActivityKind.SETTLEMENT)
    assert activity.amount == Decimal("45.00")
    assert activity.direction == "CREDIT"
    assert activity.balance_after == Decimal("75.00")
    assert activity.reference == f"CONTRIB-{contribution.pk:06d}"


def test_the_owner_version_moves_so_a_stale_edit_form_loses():
    manager = make_user()
    owner = make_owner(balance="100.00")
    contribution = make_contribution(manager, "100.00")
    before = owner.version

    inventory_services.settle_contribution(manager, contribution.pk, "30.00")

    owner.refresh_from_db()
    assert owner.version == before + 1


def test_an_over_balance_settlement_is_refused_with_neither_side_moved():
    """§6 Settlement — an over-balance amount is refused with neither side moved."""
    manager = make_user()
    owner = make_owner(balance="100.00")
    contribution = make_contribution(manager, "500.00")

    with pytest.raises(BusinessRule) as refusal:
        inventory_services.settle_contribution(manager, contribution.pk, "200.00")

    assert refusal.value.code == "settlement_exceeds_owner_balance"
    owner.refresh_from_db()
    contribution.refresh_from_db()
    assert owner.credit_balance == Decimal("100.00")
    assert contribution.remaining == Decimal("500.00")
    assert SettlementApplication.objects.count() == 0
    assert CustomerAccountActivity.objects.filter(kind=ActivityKind.SETTLEMENT).count() == 0


def test_a_settlement_cannot_exceed_the_contribution_remainder():
    manager = make_user()
    owner = make_owner(balance="200.00")
    contribution = make_contribution(manager, "50.00")

    with pytest.raises(BusinessRule) as refusal:
        inventory_services.settle_contribution(manager, contribution.pk, "60.00")

    assert refusal.value.code == "settlement_exceeds_remaining"
    owner.refresh_from_db()
    contribution.refresh_from_db()
    assert owner.credit_balance == Decimal("200.00")
    assert contribution.remaining == Decimal("50.00")


def test_a_settlement_never_pays_out_the_excess():
    manager = make_user()
    owner = make_owner(balance="100.00")
    contribution = make_contribution(manager, "500.00")

    inventory_services.settle_contribution(manager, contribution.pk, "100.00")

    owner.refresh_from_db()
    contribution.refresh_from_db()
    assert owner.credit_balance == Decimal("0.00")
    assert contribution.remaining == Decimal("400.00")

    with pytest.raises(BusinessRule) as refusal:
        inventory_services.settle_contribution(manager, contribution.pk, "50.00")
    assert refusal.value.code == "settlement_exceeds_owner_balance"
    contribution.refresh_from_db()
    assert contribution.remaining == Decimal("400.00")


def test_a_replayed_settlement_key_answers_the_first_application():
    """§6 Settlement — a replayed key answers the first application."""
    manager = make_user()
    owner = make_owner(balance="500.00")
    contribution = make_contribution(manager, "500.00")

    first = inventory_services.settle_contribution(
        manager, contribution.pk, "30.00", idempotency_key="settle-once"
    )
    second = inventory_services.settle_contribution(
        manager, contribution.pk, "30.00", idempotency_key="settle-once"
    )

    assert first.id == second.id
    assert SettlementApplication.objects.count() == 1
    contribution.refresh_from_db()
    owner.refresh_from_db()
    assert contribution.remaining == Decimal("470.00")
    assert owner.credit_balance == Decimal("470.00")


def test_a_settlement_amount_must_be_positive():
    manager = make_user()
    make_owner(balance="100.00")
    contribution = make_contribution(manager, "100.00")

    for amount in ("0.00", "-5.00", None):
        with pytest.raises(ValidationError):
            inventory_services.settle_contribution(manager, contribution.pk, amount)
    assert SettlementApplication.objects.count() == 0


def test_a_cashier_cannot_settle():
    cashier = make_user(Role.CASHIER.value)
    make_owner(balance="100.00")
    contribution = make_contribution(cashier, "100.00")

    with pytest.raises(PermissionDenied):
        inventory_services.settle_contribution(cashier, contribution.pk, "10.00")
    assert SettlementApplication.objects.count() == 0


def test_a_settlement_needs_an_active_owner_account():
    manager = make_user()
    contribution = make_contribution(manager, "100.00")

    with pytest.raises(BusinessRule) as refusal:
        inventory_services.settle_contribution(manager, contribution.pk, "10.00")

    assert refusal.value.code == "no_owner_account"
    contribution.refresh_from_db()
    assert contribution.remaining == Decimal("100.00")


def test_an_unknown_contribution_is_a_lookup_miss():
    manager = make_user()
    make_owner(balance="100.00")

    with pytest.raises(OwnerContribution.DoesNotExist):
        inventory_services.settle_contribution(manager, 999999, "10.00")


def test_the_owner_panel_reads_see_the_settled_rows():
    manager = make_user()
    owner = make_owner(balance="120.00")
    contribution = make_contribution(manager, "500.00")
    inventory_services.settle_contribution(manager, contribution.pk, "20.00")

    panel = customer_services.owner_panel(owner.pk)

    assert panel.owner_charge_balance == Decimal("100.00")
    assert panel.unapplied_contribution_total == Decimal("480.00")
    assert panel.contributions[0].remaining == Decimal("480.00")
    assert panel.settlements[0].amount == Decimal("20.00")
    assert panel.settlements[0].contribution_reference == f"CONTRIB-{contribution.pk:06d}"


# ------------------------------------------------------------------------------- close coupling


def test_cash_payments_in_session_counts_only_cash_inside_the_window():
    """§6 Cash payments for close — `cash_payments_in_session` counts `CASH` only, inside a
    half-open window (PRD §4.5); the PRD row the §6 table names only obliquely."""
    cashier = make_user(Role.CASHIER.value)
    manager = make_user()
    paid_by_cash = make_owner(balance="100.00")
    paid_by_card = make_owner(balance="100.00", owner=False)
    paid_by_cheque = make_owner(balance="100.00", owner=False)

    customer_services.record_payment(cashier, paid_by_cash.pk, "5.00", "CASH")
    start = datetime.now(UTC)
    customer_services.record_payment(cashier, paid_by_cash.pk, "10.00", "CASH")
    customer_services.record_payment(cashier, paid_by_card.pk, "20.00", "CARD")
    customer_services.record_payment(manager, paid_by_cheque.pk, "30.00", "CHEQUE")
    end = datetime.now(UTC)

    landed = customer_services.cash_payments_in_session(start, end)

    assert landed.count == 1
    assert landed.total == Decimal("10.00")


def test_cash_payments_in_session_is_a_half_open_window():
    cashier = make_user(Role.CASHIER.value)
    customer = make_owner(balance="1000.00")
    moment = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)

    for at, amount in ((moment - timedelta(minutes=1), "3.00"), (moment, "4.00")):
        CustomerPayment.objects.create(
            number=next_number("payment"),
            customer=customer,
            amount=Decimal(amount),
            method="CASH",
            operator=cashier,
            at=at,
            balance_after=Decimal("0.00"),
        )

    start = moment
    end = moment + timedelta(hours=1)
    landed = customer_services.cash_payments_in_session(start, end)
    assert landed.count == 1
    assert landed.total == Decimal("4.00")

    at_start = customer_services.cash_payments_in_session(moment - timedelta(minutes=1), moment)
    assert at_start.count == 1
    assert at_start.total == Decimal("3.00")

    empty = customer_services.cash_payments_in_session(end, end + timedelta(hours=1))
    assert empty.count == 0
    assert empty.total == Decimal("0.00")
