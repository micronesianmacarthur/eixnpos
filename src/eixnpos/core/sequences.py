"""Number sequences: one row-locked counter per document family (docs/spec/core.md §3).

A sale, a return, a customer payment, a trading session and a stock adjustment all carry a
public number drawn from here. One table rather than five counters, because the mechanism is
the same and a sixth sequence should be a migration plus a row, not a new module.

The stored value is an integer. The zero-padded display (`000123`, `RET-000045`, `PAY-000001`,
`ADJ-000001`, `S-000012`) belongs to whoever renders the document; padding here would make the
column a string and break numbering past six digits.
"""

from django.db import models, transaction
from django.db.transaction import TransactionManagementError

#: The document families a fresh install numbers from §3; adding one is a migration plus a row.
SEQUENCE_NAMES = ("sale", "return", "payment", "session", "adjustment")


class NumberSequence(models.Model):
    """The next number to hand out for one document family.

    `name` is the primary key: the set of names is the data, so a sequence is addressed by its
    name and a typo cannot silently create a second counter for the same document.
    """

    name = models.CharField(max_length=32, primary_key=True)
    next_value = models.IntegerField()

    def __str__(self) -> str:
        return f"{self.name}={self.next_value}"


def next_number(name: str) -> int:
    """Allocate the next number for `name`, inside the caller's transaction.

    The row is locked `SELECT … FOR UPDATE` for the rest of the caller's transaction, so two
    tills completing a sale at the same instant take 41 and 42, never 41 and 41. The increment
    is written in that same transaction: a rolled-back allocation leaves no gap because the
    counter rolls back with the document, and the number is then reissued to the next caller.

    An unknown `name` raises `NumberSequence.DoesNotExist` and writes nothing — a typo must not
    invent a counter. Allocate inside `transaction.atomic()`: under autocommit the row lock is
    released at the end of the statement, so the read and the write could straddle another
    caller and hand out a duplicate, and this refuses to do that.
    """
    if not transaction.get_connection().in_atomic_block:
        raise TransactionManagementError(
            "next_number() must run inside the caller's transaction: call it from inside "
            "transaction.atomic(), otherwise the row lock is released before the increment "
            "is written and two callers can draw the same number."
        )

    row = NumberSequence.objects.select_for_update().get(name=name)
    row.next_value += 1
    row.save(update_fields=["next_value"])
    return row.next_value
