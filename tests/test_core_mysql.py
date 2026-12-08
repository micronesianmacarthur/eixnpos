"""MySQL-only assertions the SQLite-free unit tests cannot make (§7, spec/README §25).

The unit tests run against the configured backend, which is MySQL in this project — but the
`select_for_update()` guarantee is only real where the backend implements it: on SQLite Django
accepts `select_for_update()` and locks nothing, so a concurrency test there proves nothing.
This file pins what only MySQL 8.4 shows: the actual column types Django shipped, the storage
engine, and the row lock that `next_number()` depends on.

Core itself defines no generated column and no CHECK constraint (core.md has none); those
patterns — a generated column carrying a unique index for state-scoped uniqueness, and
`CHECK` guards — arrive with the feature apps (users, close, customers, inventory). When the
first of those lands, its spec rows get the same treatment here: assert the introspected
schema, then violate the constraint through raw SQL and expect the database, not a service
comment, to refuse.
"""

import pytest
from django.db import connection, transaction

from eixnpos.core.sequences import NumberSequence, next_number

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

TABLE = NumberSequence._meta.db_table


@pytest.fixture
def raw_mysql_connection():
    """A second, independent MySQL connection — outside Django's, so it sees locks."""
    import MySQLdb

    s = connection.settings_dict
    conn = MySQLdb.connect(
        host=s["HOST"],
        port=int(s["PORT"]),
        user=s["USER"],
        passwd=s["PASSWORD"],
        db=s["NAME"],
        autocommit=True,
    )
    try:
        yield conn
    finally:
        conn.close()


def test_the_suite_runs_against_mysql():
    assert connection.vendor == "mysql", (
        f"the MySQL-only assertions need MySQL, got {connection.vendor}"
    )


def test_numbersequence_schema_matches_the_spec():
    """`name varchar(32)` primary key and `next_value int` — as shipped, not as Django says."""
    with connection.cursor() as cur:
        cur.execute(
            """SELECT COLUMN_NAME, COLUMN_TYPE, COLUMN_KEY, IS_NULLABLE
                   FROM information_schema.COLUMNS
                   WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s""",
            [TABLE],
        )
        columns = {row[0]: (row[1], row[2], row[3]) for row in cur.fetchall()}
        cur.execute(
            "SELECT ENGINE FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            [TABLE],
        )
        engine = cur.fetchone()[0]

    assert columns["name"] == ("varchar(32)", "PRI", "NO")
    assert columns["next_value"] == ("int", "", "NO")
    assert engine == "InnoDB"


def test_the_row_lock_is_real_on_mysql(raw_mysql_connection):
    """A holder inside transaction.atomic() blocks another connection's FOR UPDATE read.

    This is the property `next_number()` promises (§3) and only InnoDB can show: an allocator
    in an open transaction holds the row until commit/rollback, so a concurrent allocation
    waits. `innodb_lock_wait_timeout = 1` bounds the wait; the second reader must time out,
    not read a stale value.
    """
    from MySQLdb import OperationalError

    with connection.cursor() as cur:
        cur.execute("SET innodb_lock_wait_timeout = 1")
    second = raw_mysql_connection
    with second.cursor() as cur:
        cur.execute("SET innodb_lock_wait_timeout = 1")

    # Own the seed: the migration's rows may not exist under the transaction runner.
    NumberSequence.objects.bulk_create(
        [NumberSequence(name="sale", next_value=1000)], ignore_conflicts=True
    )
    NumberSequence.objects.filter(name="sale").update(next_value=1000)

    start = 1000
    with transaction.atomic():
        allocated = next_number("sale")
        assert allocated == start + 1

        with second.cursor() as cur:
            with pytest.raises(OperationalError) as excinfo:
                cur.execute(f"SELECT next_value FROM {TABLE} WHERE name = 'sale' FOR UPDATE")
        assert "Lock wait timeout" in str(excinfo.value)
        # The block exits normally, so the allocation commits — and only now may the second
        # connection take the lock.

    with second.cursor() as cur:
        cur.execute(f"SELECT next_value FROM {TABLE} WHERE name = 'sale'")
        assert cur.fetchone()[0] == start + 1
