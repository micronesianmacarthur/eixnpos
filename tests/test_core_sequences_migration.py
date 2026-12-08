"""The five names are seeded by a migration, proven on an empty database (core.md §3, §7).

A fresh install has no sequence rows until `migrate` runs, and §3 says adding a family is "a
migration plus a row". This test takes the kernel back to zero migrations — the table is really
gone — and runs them forward again, which is the path `manage.py migrate` takes on an empty
database. The head is read from the migration graph rather than pinned to a literal, so a new
core migration cannot silently leave a table out of the rebuilt schema.
"""

import pytest
from django.apps import apps
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader

from eixnpos.core.sequences import SEQUENCE_NAMES, NumberSequence

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

CORE_APP = "core"


def _current_head():
    """The last `core` migration on disk: the state a fresh `migrate` reaches."""
    leaves = MigrationLoader(None, ignore_no_migrations=True).graph.leaf_nodes(CORE_APP)
    assert len(leaves) == 1, f"`{CORE_APP}` has diverged migrations: {leaves}"
    return leaves[0][1]


HEAD = _current_head()
CORE_TABLE = NumberSequence._meta.db_table
CORE_TABLES = {model._meta.db_table for model in apps.get_app_config(CORE_APP).get_models()}


def _migrate(target):
    """Apply `core` migrations up to `target` on a freshly built graph of the current state."""
    MigrationExecutor(connection).migrate([("core", target)])


def test_core_migrations_seed_the_five_names_on_an_empty_database():
    _migrate(None)
    assert CORE_TABLE not in connection.introspection.table_names()

    _migrate(HEAD)
    seeded = dict(NumberSequence.objects.values_list("name", "next_value"))
    assert seeded == dict.fromkeys(SEQUENCE_NAMES, 0)
    assert CORE_TABLES <= set(connection.introspection.table_names())


def test_the_seed_reverses_to_an_empty_table_and_applies_again():
    _migrate(None)
    _migrate(HEAD)
    _migrate("0001_initial")
    assert not NumberSequence.objects.exists()

    _migrate(HEAD)
    assert NumberSequence.objects.count() == len(SEQUENCE_NAMES)
