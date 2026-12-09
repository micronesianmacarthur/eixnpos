"""Two connections on one adjustment: the one-open rule and the post against a sale.

Both §9 concurrency rows need a real second connection, so every test here is
`transaction=True`: a test wrapped in one atomic block would hide its rows from the other
connection and the lock under test would never be taken. The two rules proved:

* **One open sheet** — two simultaneous starts both pass the service read, the unique index over
  `open_guard` lets exactly one insert win, and the loser answers the 409 naming the winner
  (ADR 0025 §5).
* **A post against a sale** — the two writers serialise on the product row, so one of them sees
  the other's committed quantity and neither can leave `on_hand_qty` negative (ADR 0019).
"""

import threading
from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth import get_user_model
from django.db import connection

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory import adjustments, services
from eixnpos.apps.inventory.models import (
    AdjustmentState,
    Product,
    Source,
    StockAdjustment,
    StockMovement,
)
from eixnpos.core.errors import BusinessRule
from eixnpos.core.sequences import NumberSequence

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

User = get_user_model()

_seq = count(1)


def make_actor(role: str = "MANAGER") -> User:
    username = f"adjconc{next(_seq)}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_product(**overrides) -> Product:
    values = {
        "sku": f"ajc-{next(_seq):04d}",
        "name": f"CONCURRENT ADJUSTMENT {next(_seq)}",
        "kind": Product.Kind.STOCKED,
        "tax_category": TaxCategory.objects.get(name="STANDARD"),
    }
    values.update(overrides)
    return Product.objects.create(**values)


def run_both(work) -> tuple[list, list]:
    """Run two callables behind a barrier, each on its own connection; collect results."""
    results: list = [None] * 2
    failures: list = [None] * 2

    def runner(index: int) -> None:
        try:
            barrier.wait(timeout=30)
            results[index] = work[index]()
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            failures[index] = exc
        finally:
            connection.close()

    barrier = threading.Barrier(2)
    threads = [threading.Thread(target=runner, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results, failures


def test_two_concurrent_starts_leave_exactly_one_open_sheet():
    """§9 One open sheet: two simultaneous starts, one wins and the other names it."""
    manager = make_actor()
    NumberSequence.objects.update_or_create(name="adjustment", defaults={"next_value": 0})

    results, failures = run_both(
        [lambda: adjustments.start(manager, "NONE", "COUNT ERROR") for _ in range(2)]
    )

    failures = [failure for failure in failures if failure is not None]
    assert len(failures) == 1, f"exactly one start must lose the race: {failures!r}"
    assert isinstance(failures[0], BusinessRule)
    assert failures[0].code == "open_adjustment_exists"

    winner = next(result for result in results if result is not None)
    assert failures[0].fields["adjustment_id"] == winner.pk
    assert StockAdjustment.objects.filter(state=AdjustmentState.OPEN).count() == 1


def test_a_sale_and_a_post_serialise_and_neither_leaves_stock_negative():
    """§9 Concurrency: a sale and a post on one product serialise on `on_hand_qty`."""
    manager = make_actor()
    product = make_product()
    services.add_opening_stock(manager, product.pk, "12.000", "1.00", None)
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, product.pk, "2.000", cause="MISSING")
    NumberSequence.objects.update_or_create(name="adjustment", defaults={"next_value": 0})

    _results, failures = run_both(
        [
            lambda: services.consume_fifo(product.pk, "8.000", (Source.SALE, 1), manager),
            lambda: adjustments.post(manager, adjustment.pk),
        ]
    )

    product.refresh_from_db()
    assert product.on_hand_qty >= 0, "the ledger's floor held under two writers"
    assert product.on_hand_qty in (Decimal("2.000"), Decimal("4.000"))
    outcomes = [failure is None for failure in failures]
    assert sum(outcomes) == 1, f"exactly one writer must win: {failures!r}"
    assert isinstance(next(f for f in failures if f is not None), BusinessRule)

    adjustment.refresh_from_db()
    movements = StockMovement.objects.filter(source_type=Source.ADJUSTMENT, source_id=adjustment.pk)
    if adjustment.state == AdjustmentState.POSTED:
        assert product.on_hand_qty == Decimal("2.000")
        assert movements.count() == 1
        assert movements.get().qty_delta == Decimal("-10.000")
    else:
        assert adjustment.state == AdjustmentState.OPEN
        assert product.on_hand_qty == Decimal("4.000")
        assert movements.count() == 0
        assert NumberSequence.objects.get(name="adjustment").next_value == 0


def test_two_concurrent_posts_of_one_sheet_issue_one_number():
    """§9 Numbering: the header lock lets one post through and consumes exactly one number."""
    manager = make_actor()
    product = make_product()
    services.add_opening_stock(manager, product.pk, "5.000", "1.00", None)
    adjustment = adjustments.start(manager, "NONE", "COUNT ERROR")
    adjustments.count(manager, adjustment.pk, product.pk, "4.000", cause="MISSING")
    NumberSequence.objects.update_or_create(name="adjustment", defaults={"next_value": 0})

    results, failures = run_both(
        [lambda: adjustments.post(manager, adjustment.pk) for _ in range(2)]
    )

    succeeded = [result for result in results if result is not None]
    failed = [failure for failure in failures if failure is not None]
    assert len(succeeded) == 1
    assert len(failed) == 1
    assert isinstance(failed[0], BusinessRule)
    assert failed[0].code == "not_open"

    posted = StockAdjustment.objects.get(pk=adjustment.pk)
    assert posted.state == AdjustmentState.POSTED
    assert posted.number == 1
    assert NumberSequence.objects.get(name="adjustment").next_value == 1
    assert (
        StockMovement.objects.filter(source_type=Source.ADJUSTMENT, source_id=adjustment.pk).count()
        == 1
    )
