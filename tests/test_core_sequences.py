"""Contract tests for `eixnpos.core.sequences` (docs/spec/core.md §3, §7).

§3 defines one `NumberSequence` table, a row lock per allocation, the increment inside the
caller's transaction and five seeded names. §7 pins the invariants this file proves: five
allocations in one transaction are consecutive, a rolled-back allocation leaves no gap, each
name owns its counter, the stored value is an integer that widens past six digits, and an
unknown name is an error rather than an implicit row.
"""

import pytest
from django.db import models, transaction

from eixnpos.core.sequences import SEQUENCE_NAMES, NumberSequence, next_number

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def sequences():
    """The five rows at zero; the test's own transaction rolls this state back afterwards."""
    NumberSequence.objects.bulk_create(
        [NumberSequence(name=name, next_value=0) for name in SEQUENCE_NAMES],
        ignore_conflicts=True,
    )
    NumberSequence.objects.filter(name__in=SEQUENCE_NAMES).update(next_value=0)


def test_five_allocations_in_one_transaction_are_consecutive():
    with transaction.atomic():
        numbers = [next_number("sale") for _ in range(5)]

    assert numbers == [1, 2, 3, 4, 5]


def test_a_rolled_back_allocation_leaves_no_gap():
    with transaction.atomic():
        assert next_number("sale") == 1
        with transaction.atomic():
            assert next_number("sale") == 2
            transaction.set_rollback(True)

        # The rolled-back 2 was never committed, so the counter still stands at 1 and the next
        # caller gets 2 again: a rolled-back transaction reuses nothing and leaves no gap.
        assert next_number("sale") == 2

    assert NumberSequence.objects.get(name="sale").next_value == 2


def test_each_name_has_its_own_counter():
    with transaction.atomic():
        numbers = [next_number(name) for name in SEQUENCE_NAMES]

    assert numbers == [1] * len(SEQUENCE_NAMES)


def test_an_unknown_name_is_an_error_and_creates_no_row():
    with pytest.raises(NumberSequence.DoesNotExist):
        next_number("sale_number")  # the sale counter is named `sale`, not `sale_number`

    assert not NumberSequence.objects.filter(name="sale_number").exists()
    assert NumberSequence.objects.count() == len(SEQUENCE_NAMES)


def test_the_stored_value_is_an_integer_that_widens_past_six_digits():
    with transaction.atomic():
        NumberSequence.objects.filter(name="sale").update(next_value=999_999)
        assert next_number("sale") == 1_000_000

    assert NumberSequence.objects.get(name="sale").next_value == 1_000_000
    assert isinstance(NumberSequence._meta.get_field("next_value"), models.IntegerField)


def test_the_name_is_a_32_character_primary_key():
    field = NumberSequence._meta.get_field("name")

    assert field.primary_key
    assert field.max_length == 32
