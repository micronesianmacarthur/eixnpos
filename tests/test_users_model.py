"""The custom User model and the AUTH_USER_MODEL migration (docs/spec/users.md §1, §7).

These are the §7 rows that live in the schema rather than in a service: the project starts on an
empty database with the users app as `AUTH_USER_MODEL`, usernames collide case-insensitively
through the table's collation, and the generated `active_pin` column keeps one fingerprint per
active account while letting archived accounts repeat one.

The account's services (§2) map collisions to `409`/`422`; here the database itself must refuse,
so a missing service check is a failing test rather than a silent duplicate.
"""

import importlib

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader

User = get_user_model()

TABLE = User._meta.db_table
PIN_A = "a" * 64
PIN_B = "b" * 64

pytestmark = pytest.mark.django_db


def make_user(**overrides):
    """A valid account whose PIN is `PIN_A` unless the test overrides it."""
    values = {
        "username": "cashier",
        "display_name": "CASHIER ONE",
        "pin_hash": "not-a-real-hash",
        "pin_fingerprint": PIN_A,
    }
    values.update(overrides)
    return User.objects.create(**values)


def test_the_users_app_ships_the_auth_user_model_in_its_first_migration():
    """§7 row 1: the model is `users.User`, and its first migration is the one that creates it."""
    assert settings.AUTH_USER_MODEL == "users.User"
    assert User._meta.label_lower == "users.user"

    loader = MigrationLoader(connection)
    users_migrations = sorted(
        name for app_label, name in loader.disk_migrations if app_label == "users"
    )
    # Later cards add migrations after this one (0002 is the audit trail); the invariant is
    # that the *first* users migration is the one that ships `AUTH_USER_MODEL`, not that it is
    # the only one forever.
    assert users_migrations[0] == "0001_initial"

    migration = importlib.import_module("eixnpos.apps.users.migrations.0001_initial").Migration
    assert migration.initial is True
    assert [dependency for dependency in migration.dependencies if dependency[0] == "users"] == []

    # The admin's FK to the user table is a swappable dependency, so this is also the proof that
    # Django resolves `AUTH_USER_MODEL` to the users app before building the admin tables.
    admin_parents = {
        parent.key for parent in loader.graph.node_map[("admin", "0001_initial")].parents
    }
    assert ("users", "0001_initial") in admin_parents


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_an_empty_database_migrates_to_the_users_table_and_back():
    """§7 row 1: `migrate` on an empty database builds the users table from zero."""
    executor = MigrationExecutor(connection)
    # The executor has no "unapply everything": name every migrated app, and the plan dedupes
    # the shared dependency graph while keeping dependents ahead of their dependencies.
    executor.migrate([(app_label, None) for app_label in sorted(executor.loader.migrated_apps)])
    assert TABLE not in connection.introspection.table_names()

    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())

    assert TABLE in connection.introspection.table_names()
    assert User.objects.count() == 0


def test_username_uniqueness_is_case_insensitive_via_the_table_collation():
    """§7 row 2: `Admin` cannot exist beside `admin` — the collation, not a service, says so."""
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT TABLE_COLLATION FROM information_schema.TABLES
               WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s""",
            [TABLE],
        )
        collation = cursor.fetchone()[0]
    assert collation == "utf8mb4_0900_ai_ci"

    make_user(username="admin")
    with pytest.raises(IntegrityError), transaction.atomic():
        make_user(username="Admin", pin_fingerprint=PIN_B)

    assert User.objects.filter(username__iexact="admin").count() == 1


def test_a_second_active_account_with_the_same_pin_is_rejected():
    """§7 row 3, first half: one fingerprint per active account."""
    make_user(username="one")
    with pytest.raises(IntegrityError), transaction.atomic():
        make_user(username="two")


def test_changing_a_pin_to_a_taken_fingerprint_is_rejected():
    """§7 row 3, second half: the same rule on update, not only on insert."""
    make_user(username="one", pin_fingerprint=PIN_A)
    other = make_user(username="two", pin_fingerprint=PIN_B)

    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.filter(pk=other.pk).update(pin_fingerprint=PIN_A)


def test_archived_accounts_do_not_reserve_their_pin():
    """The generated column is `NULL` when archived, so the PIN is released (PRD §1.5, §3.7)."""
    first = make_user(username="one", pin_fingerprint=PIN_A)
    archived = make_user(username="old", pin_fingerprint=PIN_A, is_active=False)

    archived.refresh_from_db()
    first.refresh_from_db()
    assert archived.active_pin is None
    assert first.active_pin == PIN_A

    first.is_active = False
    first.save(update_fields=["is_active"])

    replacement = make_user(username="two", pin_fingerprint=PIN_A)
    replacement.refresh_from_db()
    assert replacement.active_pin == PIN_A
