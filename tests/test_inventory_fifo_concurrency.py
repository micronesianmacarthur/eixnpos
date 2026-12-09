"""Two connections, one layer, one unit: the FIFO lock must stop a double allocation.

The §9 "Concurrency" row is about two receivings, but the rule it protects — two writers of one
product cannot both spend the same stock — is the kernel's, and it needs a real second connection
to prove. `transaction=True` is required twice over: a test wrapped in one atomic block would
hide its rows from the other connection, and the row lock is the thing under test (§3 step 1).
"""

import threading
from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth import get_user_model
from django.db import connection

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory import errors, services
from eixnpos.apps.inventory.models import FifoLayer, Product, Source, StockMovement

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

User = get_user_model()

_seq = count(1)


def make_actor() -> User:
    username = f"racer{next(_seq)}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
    )


def test_two_concurrent_takes_of_the_last_units_cannot_both_succeed():
    """§3, §9: `SELECT … FOR UPDATE` over the layers makes the second consumer see zero left."""
    actor = make_actor()
    product = Product.objects.create(
        sku="olx-0001",
        name="LAST OIL",
        kind=Product.Kind.STOCKED,
        tax_category=TaxCategory.objects.get(name="STANDARD"),
        on_hand_qty=Decimal("5.000"),
    )
    layer = FifoLayer.objects.create(
        product=product,
        qty_received=Decimal("5.000"),
        qty_remaining=Decimal("5.000"),
        unit_cost=Decimal("1.25"),
        source_type=Source.OPENING_STOCK,
    )

    results: list = [None] * 2
    failures: list = [None] * 2

    def take(index: int) -> None:
        try:
            barrier.wait(timeout=30)
            results[index] = services.consume_fifo(
                product.pk, "5", (Source.SALE, 100 + index), actor
            )
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            failures[index] = exc
        finally:
            connection.close()

    barrier = threading.Barrier(2)
    threads = [threading.Thread(target=take, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    winners = [result for result in results if result is not None]
    losers = [failure for failure in failures if failure is not None]

    assert len(winners) == 1, f"both consumers took the same units: {results!r}"
    assert len(losers) == 1
    assert isinstance(losers[0], errors.BusinessRule)
    assert losers[0].code == errors.INSUFFICIENT_STOCK

    layer.refresh_from_db()
    product.refresh_from_db()
    assert layer.qty_remaining == Decimal("0.000")
    assert product.on_hand_qty == Decimal("0.000")
    # One movement per layer consumed, and the loser wrote none.
    assert StockMovement.objects.filter(product=product).count() == 1
