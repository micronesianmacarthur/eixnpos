"""The two Customers concurrency rules of docs/spec/customers.md §6, on two real connections.

A test wrapped in one atomic block would hide its rows from the other connection and would also
hide the row lock, which is the thing under test, so this file is `transaction=True` twice over
(the same shape `tests/test_inventory_receiving_concurrency.py` uses).

* two payments on one customer serialise: the customer row lock makes the second wait, read the
  first one's committed balance and draw the next `PAY-` number — no lost update, no duplicate
  number (PRD §11, §19);
* two charges cannot both pass the limit: the second sees the committed balance and is refused,
  so the sum can never cross `credit_limit` (PRD §2.4);
* two `set_owner` attempts leave exactly one active owner, with the loser refused by name or by
  the generated owner-marker index (decision C1).
"""

import threading
from dataclasses import dataclass
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import connection

from eixnpos.apps.customers import services
from eixnpos.apps.customers.models import Customer, CustomerAccountActivity, CustomerPayment
from eixnpos.core.errors import BusinessRule
from eixnpos.core.sequences import NumberSequence

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

User = get_user_model()


@dataclass(frozen=True, slots=True)
class SaleRef:
    """The two attributes `charge_account` reads from a sale."""

    pk: int
    number: str


def make_actor(username: str) -> User:
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role="MANAGER",
    )


def make_credit_customer(*, limit: str, balance: str, name: str) -> Customer:
    return Customer.objects.create(
        name=name,
        credit_enabled=True,
        credit_limit=Decimal(limit),
        credit_balance=Decimal(balance),
    )


def run_together(workers: list) -> tuple[list, list]:
    """Run each callable after one barrier; return `(results, failures)` by index."""
    barrier = threading.Barrier(len(workers))
    results: list = [None] * len(workers)
    failures: list = [None] * len(workers)

    def wrapper(index: int, worker) -> None:
        try:
            barrier.wait(timeout=30)
            results[index] = worker()
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            failures[index] = exc
        finally:
            connection.close()

    threads = [
        threading.Thread(target=wrapper, args=(index, worker))
        for index, worker in enumerate(workers)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results, failures


def test_two_payments_on_one_customer_serialise():
    """§6 Concurrency, PRD §11: both payments land, numbers are distinct and the sum is exact."""
    NumberSequence.objects.update_or_create(name="payment", defaults={"next_value": 0})
    actor = make_actor("credit-racer")
    customer = make_credit_customer(limit="100.00", balance="100.00", name="RACED CUSTOMER")
    actor_pk, customer_pk = actor.pk, customer.pk

    def pay() -> services.PaymentDTO:
        return services.record_payment(User.objects.get(pk=actor_pk), customer_pk, "30.00", "CASH")

    results, failures = run_together([pay, pay])

    assert failures == [None, None], f"a payment failed: {failures!r}"
    references = sorted(dto.reference for dto in results)
    assert references == ["PAY-000001", "PAY-000002"], "the row lock serialised the sequence"
    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("40.00"), "100 - 30 - 30, neither update lost"
    assert CustomerPayment.objects.count() == 2
    assert CustomerAccountActivity.objects.filter(customer_id=customer_pk).count() == 2


def test_two_concurrent_charges_cannot_both_pass_the_limit():
    """§6 Concurrency, PRD §2.4: one charge wins, the other is refused, the ceiling holds."""
    customer = make_credit_customer(limit="100.00", balance="80.00", name="CEILING CUSTOMER")
    customer_pk = customer.pk

    def charge(index: int):
        def run():
            return services.charge_account(
                customer_pk, "20.00", SaleRef(pk=index + 1, number=f"S-{index + 1:06d}")
            )

        return run

    results, failures = run_together([charge(0), charge(1)])

    succeeded = [result for result in results if result is not None]
    refused = [failure for failure in failures if failure is not None]
    assert len(succeeded) == 1, f"exactly one charge may fit: results={results!r}"
    assert succeeded[0] == Decimal("100.00")
    assert len(refused) == 1, f"the other must be refused: failures={failures!r}"
    assert isinstance(refused[0], BusinessRule)
    assert refused[0].code == "credit_limit_exceeded"

    customer.refresh_from_db()
    assert customer.credit_balance == Decimal("100.00")
    assert CustomerAccountActivity.objects.filter(customer_id=customer_pk).count() == 1


def test_two_concurrent_owner_attempts_leave_exactly_one_owner():
    """§6 Single owner, decision C1: the generated marker's index settles the race."""
    manager = make_actor("owner-racer")
    first = Customer.objects.create(name="FIRST")
    second = Customer.objects.create(name="SECOND")
    manager_pk = manager.pk

    def claim(customer_pk: int):
        def run():
            return services.set_owner(User.objects.get(pk=manager_pk), customer_pk, "race")

        return run

    results, failures = run_together([claim(first.pk), claim(second.pk)])

    succeeded = [result for result in results if result is not None]
    refused = [failure for failure in failures if failure is not None]
    assert len(succeeded) == 1, f"exactly one owner may exist: results={results!r}"
    assert len(refused) == 1, f"the other attempt must be refused: failures={failures!r}"
    assert isinstance(refused[0], BusinessRule)
    assert refused[0].code in ("owner_exists", "already_owner")
    assert Customer.objects.filter(is_owner=True, is_active=True).count() == 1
    assert succeeded[0].is_owner is True
    assert succeeded[0].credit_enabled is True
