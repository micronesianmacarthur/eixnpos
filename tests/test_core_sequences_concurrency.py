"""Concurrency and transaction discipline for `next_number` (docs/spec/core.md §3, §7).

Two allocations at the same instant must not draw the same number, and the row lock is the whole
mechanism behind that. These tests therefore use real threads on their own connections against
MySQL. `transaction=True` is required twice over: a test wrapped in one atomic block would hide
its rows from the other connections, and the autocommit test has to run outside a transaction at
all.
"""

import threading

import pytest
from django.db import connection, transaction
from django.db.transaction import TransactionManagementError

from eixnpos.core.sequences import SEQUENCE_NAMES, NumberSequence, next_number

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

THREADS = 8


@pytest.fixture(autouse=True)
def counters():
    """Committed rows every connection can lock (`transaction=True` writes are not wrapped)."""
    for name in SEQUENCE_NAMES:
        NumberSequence.objects.update_or_create(name=name, defaults={"next_value": 0})


def test_concurrent_allocations_never_collide():
    barrier = threading.Barrier(THREADS)
    numbers: list[int] = []
    errors: list[BaseException] = []

    def allocate():
        try:
            with transaction.atomic():
                barrier.wait(timeout=30)
                numbers.append(next_number("sale"))
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=allocate) for _ in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    assert len(numbers) == THREADS
    # Unique and consecutive: whichever order the lock was granted in, each caller got one of
    # 1..8 and no two callers got the same number.
    assert sorted(numbers) == list(range(1, THREADS + 1))
    assert NumberSequence.objects.get(name="sale").next_value == THREADS


def test_an_allocation_outside_a_transaction_is_refused():
    """Under autocommit the row lock ends with the statement, so a duplicate is possible."""
    with pytest.raises(TransactionManagementError):
        next_number("sale")

    assert NumberSequence.objects.get(name="sale").next_value == 0
