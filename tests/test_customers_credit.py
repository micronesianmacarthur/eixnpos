"""The Customers credit kernel of docs/spec/customers.md §2, §3: charge, release and payment.

The §6 rows this file owns are Balance floor/ceiling, Payment and Credit release. Each test
drives `customers.services` and then reads the row and the immutable ledger back, because the
balance is the thing under test and the return value alone would not catch a row that moved
without its activity entry.

`SaleRef` and `ReversalRef` are the smallest objects Sales will hand over: `charge_account` and
`release_credit` only read `pk` and `number`, so the sales app never has to exist for this kernel
to be proved (the card's `sale` contract).
"""

from dataclasses import dataclass
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework.exceptions import PermissionDenied, ValidationError

from eixnpos.apps.customers import services
from eixnpos.apps.customers.models import (
    ActivityDirection,
    ActivityKind,
    Customer,
    CustomerAccountActivity,
    CustomerPayment,
)
from eixnpos.core.errors import BusinessRule
from eixnpos.core.sequences import NumberSequence

pytestmark = pytest.mark.django_db

User = get_user_model()


@dataclass(frozen=True, slots=True)
class SaleRef:
    """What a sale exposes to `charge_account`: its id and its public number."""

    pk: int
    number: str


@dataclass(frozen=True, slots=True)
class ReversalRef:
    """What a void/return exposes to `release_credit`: its public number."""

    pk: int
    number: str


class SaleNumber:
    """A sale whose number is text but whose pk is unknown; `sale_number` is the contract."""

    def __init__(self, number: str) -> None:
        self.number = number


@pytest.fixture(autouse=True)
def payment_sequence():
    """The `payment` counter at zero, so `PAY-000001` in a test is the number the test drew."""
    NumberSequence.objects.update_or_create(name="payment", defaults={"next_value": 0})


def make_actor(role: str = "MANAGER", username: str = "credit-actor") -> User:
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_credit_customer(
    *,
    limit: str = "100.00",
    balance: str = "0.00",
    active: bool = True,
    name: str = "CREDIT CUSTOMER",
) -> Customer:
    return Customer.objects.create(
        name=name,
        credit_enabled=True,
        credit_limit=Decimal(limit),
        credit_balance=Decimal(balance),
        is_active=active,
    )


# ----------------------------------------------------------------------------------- the charge


def test_charge_account_increments_the_balance_and_writes_one_charge_row():
    """§2 `charge_account`, PRD §6.4: one DEBIT row referencing the sale id and number."""
    customer = make_credit_customer()
    sale = SaleRef(pk=7, number="S-000007")

    balance = services.charge_account(customer.pk, "30.00", sale)

    assert balance == Decimal("30.00")
    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("30.00")
    (row,) = CustomerAccountActivity.objects.filter(customer=customer)
    assert row.kind == ActivityKind.CHARGE
    assert row.direction == ActivityDirection.DEBIT
    assert row.amount == Decimal("30.00")
    assert row.balance_after == Decimal("30.00")
    assert row.reference == "S-000007"
    assert row.sale_id == 7


def test_charge_account_refuses_above_available_credit_and_writes_nothing():
    """§6 Balance floor/ceiling, PRD §2.4: `available < amount` is 422 `credit_limit_exceeded`."""
    customer = make_credit_customer(limit="100.00", balance="90.00")

    with pytest.raises(BusinessRule) as refused:
        services.charge_account(customer.pk, "20.00", SaleRef(pk=8, number="S-000008"))

    assert refused.value.code == "credit_limit_exceeded"
    assert refused.value.fields == {
        "customer_id": customer.pk,
        "amount": "20.00",
        "available_credit": "10.00",
    }
    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("90.00")
    assert CustomerAccountActivity.objects.filter(customer=customer).count() == 0


def test_charge_account_accepts_the_exact_ceiling_and_a_number_text_instead_of_a_sale():
    """§2: `sale_number=` is the path for a caller that already holds the text."""
    customer = make_credit_customer()

    balance = services.charge_account(customer.pk, "100.00", sale=None, sale_number="S-000009")

    assert balance == Decimal("100.00")
    (row,) = CustomerAccountActivity.objects.filter(customer=customer)
    assert row.reference == "S-000009"
    assert row.sale_id is None

    with pytest.raises(BusinessRule) as refused:
        services.charge_account(customer.pk, "0.01", sale_number="S-000010")
    assert refused.value.code == "credit_limit_exceeded"


def test_charge_account_refuses_an_archived_customer():
    """PRD §8: On Account is unavailable for an archived customer."""
    customer = make_credit_customer(balance="0.00", active=False)

    with pytest.raises(BusinessRule) as refused:
        services.charge_account(customer.pk, "1.00", SaleNumber("S-000011"))

    assert refused.value.code == "customer_archived"


def test_the_database_refuses_a_balance_below_zero_or_above_the_limit():
    """§6 Balance floor/ceiling: the CHECKs, not a service comment, hold the invariant."""
    customer = make_credit_customer(limit="100.00", balance="50.00")

    for impossible in (Decimal("-0.01"), Decimal("100.01")):
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                Customer.objects.filter(pk=customer.pk).update(credit_balance=impossible)


def test_charge_account_requires_a_positive_amount():
    """A charge of zero or less is a field error before any row is locked."""
    customer = make_credit_customer()

    for amount in ("0", "-1.00"):
        with pytest.raises(ValidationError) as refused:
            services.charge_account(customer.pk, amount, SaleRef(pk=1, number="S-1"))
        assert "amount" in refused.value.detail


# ---------------------------------------------------------------------------------- the payment


def test_record_payment_takes_pay_000001_from_the_shared_sequence():
    """§6 Payment, spec §3, decision C2: `PAY-000001`, exact balance after, one ledger row."""
    actor = make_actor()
    customer = make_credit_customer(limit="100.00", balance="40.00")

    dto = services.record_payment(actor, customer.pk, "15.00", "CASH", "Paid at the counter")

    assert dto.reference == "PAY-000001"
    assert dto.number == 1
    assert dto.amount == Decimal("15.00")
    assert dto.balance_after == Decimal("25.00")
    assert dto.method == "CASH"
    assert dto.note == "Paid at the counter"
    assert dto.operator_id == actor.pk

    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("25.00")
    payment = CustomerPayment.objects.get(pk=dto.id)
    assert payment.number == 1
    assert payment.balance_after == Decimal("25.00")
    (row,) = CustomerAccountActivity.objects.filter(customer=customer)
    assert row.kind == ActivityKind.PAYMENT
    assert row.direction == ActivityDirection.CREDIT
    assert row.amount == Decimal("15.00")
    assert row.balance_after == Decimal("25.00")
    assert row.reference == "PAY-000001"
    assert row.payment_id == payment.pk


def test_a_second_payment_draws_the_next_number():
    """spec §3: the sequence is allocated inside the payment transaction, one per payment."""
    actor = make_actor()
    customer = make_credit_customer(balance="40.00")

    first = services.record_payment(actor, customer.pk, "10.00", "CARD")
    second = services.record_payment(actor, customer.pk, "5.00", "CASH")

    assert (first.reference, second.reference) == ("PAY-000001", "PAY-000002")
    assert second.balance_after == Decimal("25.00")


def test_payment_amount_must_be_positive_and_may_not_exceed_the_balance():
    """§6 Payment, PRD §4.2, §14: `0 < amount <= balance`; no overpayment in v1."""
    actor = make_actor()
    customer = make_credit_customer(balance="10.00")

    for amount in ("0", "-1.00"):
        with pytest.raises(ValidationError) as refused:
            services.record_payment(actor, customer.pk, amount, "CASH")
        assert "amount" in refused.value.detail

    with pytest.raises(BusinessRule) as overpaid:
        services.record_payment(actor, customer.pk, "10.01", "CASH")
    assert overpaid.value.code == "payment_exceeds_balance"

    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("10.00")
    assert CustomerPayment.objects.count() == 0


def test_payment_replay_returns_the_first_payment_and_a_reused_key_is_refused():
    """PRD §11, acceptance #19: the same key replays; a different body under it is a 409."""
    actor = make_actor()
    customer = make_credit_customer(balance="40.00")

    first = services.record_payment(actor, customer.pk, "10.00", "CASH", idempotency_key="pay-1")
    replay = services.record_payment(actor, customer.pk, "10.00", "CASH", idempotency_key="pay-1")

    assert replay.id == first.id
    assert replay.reference == "PAY-000001"
    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("30.00")
    assert CustomerPayment.objects.count() == 1

    with pytest.raises(BusinessRule) as reused:
        services.record_payment(actor, customer.pk, "5.00", "CASH", idempotency_key="pay-1")
    assert reused.value.code == "idempotency_key_reused"
    assert reused.value.status_code == 409


def test_a_cashier_can_pay_by_cash_or_card_but_not_by_cheque():
    """PRD §4.2, §"Users": paying is a cashier action; the cheque gate is manager/admin."""
    cashier = make_actor("CASHIER", username="credit-cashier")
    manager = make_actor("MANAGER", username="credit-manager")
    customer = make_credit_customer(limit="100.00", balance="100.00")

    cash = services.record_payment(cashier, customer.pk, "10.00", "CASH")
    card = services.record_payment(cashier, customer.pk, "10.00", "CARD")
    assert (cash.method, card.method) == ("CASH", "CARD")

    with pytest.raises(PermissionDenied):
        services.record_payment(cashier, customer.pk, "10.00", "CHEQUE")

    cheque = services.record_payment(manager, customer.pk, "10.00", "CHEQUE")
    assert cheque.method == "CHEQUE"
    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("70.00")


def test_payment_is_refused_on_an_archived_customer():
    """PRD §4.1: pay on account is not available on an archived customer."""
    actor = make_actor()
    customer = make_credit_customer(balance="10.00", active=False)

    with pytest.raises(BusinessRule) as refused:
        services.record_payment(actor, customer.pk, "5.00", "CASH")

    assert refused.value.code == "customer_archived"
    assert refused.value.message == "This customer is archived; no payments can be recorded."


def test_a_payment_method_outside_the_three_is_a_field_error():
    """PRD §4.2: cash, card or cheque only."""
    actor = make_actor()
    customer = make_credit_customer(balance="10.00")

    with pytest.raises(ValidationError) as refused:
        services.record_payment(actor, customer.pk, "5.00", "BITCOIN")
    assert "method" in refused.value.detail


# ---------------------------------------------------------------------------------- the release


def test_release_credit_caps_at_the_outstanding_balance():
    """§6 Credit release, decision C3: balance 30, reversal 50 → credited 30, remainder 20."""
    customer = make_credit_customer(limit="100.00", balance="30.00")

    credited, remainder = services.release_credit(
        customer.pk, "50.00", ReversalRef(pk=3, number="RET-000003")
    )

    assert (credited, remainder) == (Decimal("30.00"), Decimal("20.00"))
    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("0.00")
    (row,) = CustomerAccountActivity.objects.filter(customer=customer)
    assert row.kind == ActivityKind.REVERSAL
    assert row.direction == ActivityDirection.CREDIT
    assert row.amount == Decimal("30.00")
    assert row.balance_after == Decimal("0.00")
    assert row.reference == "RET-000003"


def test_release_credit_never_drives_the_balance_negative_and_writes_nothing_at_zero():
    """§2 `release_credit`: the whole amount goes to cash when nothing is owed."""
    customer = make_credit_customer(balance="0.00")

    credited, remainder = services.release_credit(customer.pk, "12.50", ReversalRef(1, "RET-1"))

    assert (credited, remainder) == (Decimal("0.00"), Decimal("12.50"))
    assert CustomerAccountActivity.objects.filter(customer=customer).count() == 0
    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("0.00")


def test_a_partial_release_leaves_the_account_in_credit_and_writes_one_row():
    """§2: a reversal smaller than the balance credits exactly its amount."""
    customer = make_credit_customer(balance="30.00")

    credited, remainder = services.release_credit(customer.pk, "10.00", None)

    assert (credited, remainder) == (Decimal("10.00"), Decimal("0.00"))
    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("20.00")
    rows = CustomerAccountActivity.objects.filter(customer=customer)
    assert rows.count() == 1
    assert rows.get().reference is None


# ------------------------------------------------------------------------------------ the ledger


def test_the_activity_ledger_is_chronological_with_a_correct_running_balance():
    """PRD §6.4, §12: charge, payment and reversal in order, each with its running balance."""
    actor = make_actor()
    customer = make_credit_customer()

    services.charge_account(customer.pk, "30.00", SaleRef(11, "S-000011"))
    services.record_payment(actor, customer.pk, "10.00", "CASH")
    services.charge_account(customer.pk, "5.00", SaleRef(12, "S-000012"))

    rows = list(CustomerAccountActivity.objects.filter(customer=customer))
    assert [(row.kind, row.amount, row.balance_after) for row in rows] == [
        (ActivityKind.CHARGE, Decimal("5.00"), Decimal("25.00")),
        (ActivityKind.PAYMENT, Decimal("10.00"), Decimal("20.00")),
        (ActivityKind.CHARGE, Decimal("30.00"), Decimal("30.00")),
    ], "newest first, and every row's snapshot is the balance the customer saw then"

    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("25.00")
