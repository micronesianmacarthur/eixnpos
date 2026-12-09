"""Two connections receiving one product: both must commit with the right on-hand total.

The §9 "Concurrency" row is the receiving rule, and it needs a real second connection to prove:
the delivery path locks the product row before it writes a layer, so the second transaction waits
and reads the first one's committed quantity instead of overwriting it. `transaction=True` is
required twice over — a test wrapped in one atomic block would hide its rows from the other
connection, and the row lock is the thing under test (§4 step 3).
"""

import threading
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import connection

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory import services
from eixnpos.apps.inventory.models import FifoLayer, Product, ReceivingRecord, StockMovement
from eixnpos.apps.suppliers.models import Supplier

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

User = get_user_model()


def test_two_concurrent_receivings_of_one_product_both_commit_correct_on_hand():
    """§9 Concurrency: serialised on the product lock, both deliveries land."""
    username = "receiving-racer"
    actor = User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
    )
    supplier = Supplier.objects.create(name="RACER SUPPLIER")
    product = Product.objects.create(
        sku="rcv-0001",
        name="RACED PRODUCT",
        kind=Product.Kind.STOCKED,
        tax_category=TaxCategory.objects.get(name="STANDARD"),
    )

    results: list = [None] * 2
    failures: list = [None] * 2

    def receive(index: int) -> None:
        try:
            barrier.wait(timeout=30)
            results[index] = services.post_receiving(
                actor,
                {"supplier": supplier.pk},
                [
                    {
                        "product": product.pk,
                        "qty": str(3 + index),
                        "unit_cost": "1.00",
                        "retail_price": "2.00",
                        "update_master": False,
                    }
                ],
            )
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            failures[index] = exc
        finally:
            connection.close()

    barrier = threading.Barrier(2)
    threads = [threading.Thread(target=receive, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert failures == [None, None], f"a receiving failed: {failures!r}"
    assert all(isinstance(result, ReceivingRecord) for result in results)
    assert len({result.pk for result in results}) == 2
    assert ReceivingRecord.objects.count() == 2

    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("7.000"), "3 + 4 units, neither overwritten"
    assert FifoLayer.objects.filter(product=product).count() == 2
    movements = list(
        StockMovement.objects.filter(product=product).values_list("qty_delta", flat=True)
    )
    assert sorted(movements) == [Decimal("3.000"), Decimal("4.000")]
    pairs = sorted(StockMovement.objects.values_list("qty_delta", "on_hand_after"))
    assert pairs in (
        [(Decimal("3.000"), Decimal("3.000")), (Decimal("4.000"), Decimal("7.000"))],
        [(Decimal("3.000"), Decimal("7.000")), (Decimal("4.000"), Decimal("4.000"))],
    ), "the first writer saw its own quantity; the second saw the committed total"
