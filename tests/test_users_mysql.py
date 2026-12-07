"""What MySQL 8.4 actually stores for the users table (docs/spec/users.md §1).

`tests/test_core_mysql.py` promised the first feature app's generated column and state-scoped
unique index "the same treatment": assert the introspected schema the spec's table describes, then
violate the rule through raw SQL and expect the database — not a service comment — to refuse. The
users app is that feature app, so the checks live here rather than in a service test.
"""

import pytest
from django.contrib.auth import get_user_model
from django.db import DataError, IntegrityError, connection, transaction

User = get_user_model()
TABLE = User._meta.db_table

#: Every column the ORM never writes on a duplicate-PIN probe, so raw SQL can insert directly.
RAW_INSERT = f"""
    INSERT INTO `{TABLE}`
        (password, last_login, is_superuser, username, first_name, last_name, email, is_staff,
         is_active, date_joined, display_name, phone, role, pin_hash, pin_fingerprint,
         must_change_password, failed_attempts, locked_until, version, last_sign_in)
    VALUES
        ('', NULL, 0, %s, '', '', '', 0, 1, NOW(6), %s, '', %s, '', %s, 0, 0, NULL, 1, NULL)
"""

pytestmark = pytest.mark.django_db


def columns():
    """`COLUMN_TYPE`, `COLUMN_KEY`, `IS_NULLABLE`, `EXTRA`, `GENERATION_EXPRESSION` by name."""
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT COLUMN_NAME, COLUMN_TYPE, COLUMN_KEY, IS_NULLABLE, EXTRA,
                      GENERATION_EXPRESSION
               FROM information_schema.COLUMNS
               WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s""",
            [TABLE],
        )
        return {row[0]: row[1:] for row in cursor.fetchall()}


def test_the_user_table_matches_the_spec_columns():
    """§1's column table, as MySQL 8.4 shipped it — types, widths, keys and nullability."""
    found = columns()
    expected = {
        "username": ("varchar(150)", "UNI", "NO"),
        "display_name": ("varchar(150)", "", "NO"),
        "email": ("varchar(254)", "", "NO"),
        "phone": ("varchar(50)", "", "NO"),
        "role": ("enum('CASHIER','MANAGER','ADMIN')", "", "NO"),
        "pin_hash": ("varchar(128)", "", "NO"),
        "pin_fingerprint": ("char(64)", "", "YES"),
        "active_pin": ("char(64)", "UNI", "YES"),
        "must_change_password": ("tinyint(1)", "", "NO"),
        "failed_attempts": ("smallint", "", "NO"),
        "locked_until": ("datetime(6)", "", "YES"),
        "version": ("int", "", "NO"),
        "last_sign_in": ("datetime(6)", "", "YES"),
    }
    for name, shipped in expected.items():
        assert found[name][:3] == shipped, (name, found[name][:3])


def test_active_pin_is_a_stored_generated_column_over_the_fingerprint_and_status():
    """The state-scoped uniqueness decision (§1, U2): a generated column, not a partial index."""
    found = columns()
    assert "STORED GENERATED" in found["active_pin"][3]
    expression = found["active_pin"][4].lower()
    assert "pin_fingerprint" in expression
    assert "is_active" in expression


def test_the_table_is_innodb_with_the_case_insensitive_collation():
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT ENGINE, TABLE_COLLATION FROM information_schema.TABLES
               WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s""",
            [TABLE],
        )
        engine, collation = cursor.fetchone()
    assert engine == "InnoDB"
    assert collation == "utf8mb4_0900_ai_ci"


def test_raw_sql_cannot_store_two_active_accounts_with_one_pin():
    """The unique index refuses at the database; no service has to be in the path."""
    with connection.cursor() as cursor:
        cursor.execute(RAW_INSERT, ["raw-one", "RAW ONE", "CASHIER", "a" * 64])
    with pytest.raises(IntegrityError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(RAW_INSERT, ["raw-two", "RAW TWO", "CASHIER", "a" * 64])


def test_raw_sql_cannot_store_a_fourth_role():
    """ADR 0001: the closed set is a column type, so the database rejects an unknown role."""
    with pytest.raises(DataError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(RAW_INSERT, ["raw-role", "RAW ROLE", "OWNER", "b" * 64])
