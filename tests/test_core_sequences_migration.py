"""The five names are seeded by a migration, proven on an empty database (core.md §3, §7).

A fresh install has no sequence rows until `migrate` runs, and §3 says adding a family is "a
migration plus a row". This test takes the kernel back to zero migrations — the table is really
gone — and runs them forward again, which is the path `manage.py migrate` takes on an empty
database.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from eixnpos.core.sequences import SEQUENCE_NAMES, NumberSequence

pytestmark = pytest.mark.django_db(transaction=True)

HEAD = "0002_seed_number_sequences"
CORE_TABLE = NumberSequence._meta.db_table


def _migrate(target):
    """Apply `core` migrations up to `target` on a freshly built graph of the current state."""
    MigrationExecutor(connection).migrate([("core", target)])


def test_core_migrations_seed_the_five_names_on_an_empty_database():
    _migrate(None)
    assert CORE_TABLE not in connection.introspection.table_names()

    _migrate(HEAD)
    seeded = dict(NumberSequence.objects.values_list("name", "next_value"))
    assert seeded == dict.fromkeys(SEQUENCE_NAMES, 0)


def test_the_seed_reverses_to_an_empty_table_and_applies_again():
    _migrate(None)
    _migrate(HEAD)
    _migrate("0001_initial")
    assert not NumberSequence.objects.exists()

    _migrate(HEAD)
    assert NumberSequence.objects.count() == len(SEQUENCE_NAMES)
