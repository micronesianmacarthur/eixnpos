"""The App Settings schema and its install seed (spec §1, §7 rows "Singleton" and "Seed").

§1 fixes the tables and every column in them; §7 asks two things of this card's part of them:
a second `StoreSettings` row cannot exist, and a fresh install already carries the two zero-rated
tax categories and the neutral identity. Both are the migration's work, so the last test takes
the app back to zero migrations and forward again — the path `manage.py migrate` takes on an
empty database.

The seed is not a fixture: nothing here writes `MY STORE`, `USD` or the 0% rates before asserting
them, so a test that passes proves the data came from `0002_seed_settings`.
"""

from datetime import date
from decimal import Decimal

import pytest
from django.contrib import admin
from django.db import IntegrityError, connection, models, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader

from eixnpos.apps.app_settings.models import (
    AppSettingsAuditEntry,
    ShortcutBinding,
    StoreSettings,
    TaxCategory,
    TaxRate,
    Theme,
)
from eixnpos.core.audit import AuditAdmin

pytestmark = pytest.mark.django_db

SETTINGS_TABLE = StoreSettings._meta.db_table
SINGLETON_CHECK = "app_settings_storesettings_singleton_ck"


def settings_row(**overrides):
    """Every not-null column of the singleton, so a test varies only the one it is about."""
    values = {
        "id": 1,
        "business_name": "OTHER STORE",
        "phone": "-",
        "timezone": "Pacific/Pohnpei",
        "currency": "USD",
        "default_margin": Decimal("30"),
        "default_credit_limit": Decimal("100"),
        "idle_timeout_minutes": 15,
        "theme_default": Theme.LIGHT,
        "version": 1,
    }
    values.update(overrides)
    return values


def column_types(table):
    """`{column: COLUMN_TYPE}` straight from MySQL — the schema as shipped, not as Django says."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COLUMN_NAME, COLUMN_TYPE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
            [table],
        )
        return dict(cur.fetchall())


def test_a_fresh_install_has_the_neutral_identity_and_the_documented_defaults():
    """§7 Seed: one row, pk 1, the placeholder name, USD and Pacific/Pohnpei."""
    store = StoreSettings.objects.get()

    assert store.pk == 1
    assert store.business_name == "MY STORE"
    # Never the project name: the row a shop is installed with is a placeholder, not branding.
    assert "eixnpos" not in store.business_name.lower()
    assert store.phone == "—"
    assert store.email is None
    assert store.website is None
    assert store.timezone == "Pacific/Pohnpei"
    assert store.currency == "USD"
    assert store.default_margin == Decimal("30")
    assert store.default_credit_limit == Decimal("100")
    assert store.idle_timeout_minutes == 15
    assert store.theme_default == Theme.LIGHT
    assert store.localisation_frozen_at is None
    assert store.first_run_completed_at is None
    assert store.version == 1


def test_a_fresh_install_seeds_both_tax_categories_at_zero_percent():
    """§7 Seed: `STANDARD 0%` and `EXEMPT 0%` — the real rate, as versioned rows."""
    categories = {category.name: category for category in TaxCategory.objects.all()}
    assert set(categories) == {"STANDARD", "EXEMPT"}

    for name, category in categories.items():
        assert category.is_archived is False
        rates = list(category.rates.all())
        assert len(rates) == 1, f"{name} ships with exactly one rate version"
        (rate,) = rates
        assert rate.rate == Decimal("0.00")
        # The baseline version predates any sale the install will ever record, so the lookup
        # `max(effective_from <= sale_date)` always finds it.
        assert rate.effective_from < date(2026, 1, 1)
        # Nobody set it: there is no account at install time, and the row says so.
        assert rate.created_by is None
        assert rate.reason


def test_a_fresh_install_binds_no_shortcuts_so_the_code_defaults_apply():
    """Spec §8 A5: stored sparsely — an empty table is a shop running the defaults."""
    assert ShortcutBinding.objects.count() == 0


def test_a_second_settings_row_cannot_be_created():
    """§7 Singleton: the row is the schema's, not the service's, so the ORM cannot make two."""
    with pytest.raises(IntegrityError) as excinfo:
        with transaction.atomic():
            StoreSettings.objects.create(**settings_row(id=2))
    assert SINGLETON_CHECK in str(excinfo.value)

    assert StoreSettings.objects.count() == 1


def test_the_primary_key_is_not_an_auto_field():
    """There is no auto-increment to hand out a second id; the caller names the singleton."""
    field = StoreSettings._meta.get_field("id")
    assert not isinstance(field, models.AutoField)
    assert field.primary_key is True

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            StoreSettings.objects.create(**settings_row(id=None))


def test_the_database_check_constraint_refuses_a_row_that_is_not_the_singleton():
    """§7 Singleton: `CHECK (id = 1)` refuses a second row even through raw SQL."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT CHECK_CLAUSE FROM information_schema.CHECK_CONSTRAINTS "
            "WHERE CONSTRAINT_SCHEMA = DATABASE() AND CONSTRAINT_NAME = %s",
            [SINGLETON_CHECK],
        )
        row = cur.fetchone()
    assert row is not None, "the singleton CHECK constraint is missing from the schema"
    assert "`id` = 1" in row[0]

    with pytest.raises(IntegrityError) as excinfo:
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute(
                    f"INSERT INTO {SETTINGS_TABLE} "
                    "(id, business_name, phone, timezone, currency, default_margin,"
                    " default_credit_limit, idle_timeout_minutes, theme_default, version) "
                    "VALUES (2, 'OTHER', '-', 'Pacific/Pohnpei', 'USD', 30, 100, 15, 'LIGHT', 1)"
                )
    assert SINGLETON_CHECK in str(excinfo.value)


def test_a_fresh_install_never_lets_settings_disappear():
    """The row exists before any request runs, so no screen handles "settings do not exist"."""
    assert StoreSettings.objects.count() == 1
    assert StoreSettings.objects.filter(pk=1).exists()


def test_the_columns_are_the_types_the_spec_names():
    """Money and percentages are DECIMAL, the currency is `char(3)`, the theme a MySQL `enum`."""
    assert connection.vendor == "mysql", (
        f"the column types are a MySQL fact; this suite ran on {connection.vendor}"
    )

    store = column_types(SETTINGS_TABLE)
    assert store["business_name"] == "varchar(100)"
    assert store["phone"] == "varchar(50)"
    assert store["timezone"] == "varchar(64)"
    assert store["currency"] == "char(3)"
    assert store["default_margin"] == "decimal(5,2)"
    assert store["default_credit_limit"] == "decimal(12,2)"
    assert store["idle_timeout_minutes"] == "smallint"
    assert store["theme_default"] == "enum('LIGHT','DARK')"
    assert store["version"] == "int"

    assert column_types(TaxRate._meta.db_table)["rate"] == "decimal(5,2)"

    # No float anywhere: spec/README §3 says a money or percentage column is DECIMAL, never a
    # binary float, because 0.10 has no exact binary representation.
    for model in (StoreSettings, TaxRate, TaxCategory, ShortcutBinding, AppSettingsAuditEntry):
        types = column_types(model._meta.db_table).values()
        assert not [column_type for column_type in types if "float" in column_type]


def test_a_category_name_is_stored_uppercased():
    """§1: `name` unique, uppercased — whatever path writes the row."""
    category = TaxCategory.objects.create(name="  wholesale ")

    assert category.name == "WHOLESALE"
    category.refresh_from_db()
    assert category.name == "WHOLESALE"


def test_a_category_holds_one_rate_version_per_effective_date():
    """§1: unique `(category, effective_from)` — a new date is a version, the same date is not."""
    standard = TaxCategory.objects.get(name="STANDARD")
    seeded = standard.rates.get()

    TaxRate.objects.create(
        category=standard,
        rate=Decimal("12"),
        effective_from=date(2026, 1, 1),
        reason="A rate was introduced on this date.",
    )
    assert standard.rates.count() == 2

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            TaxRate.objects.create(
                category=standard,
                rate=Decimal("15"),
                effective_from=seeded.effective_from,
                reason="Two versions cannot share one effective date.",
            )


def test_the_settings_history_is_registered_read_only_in_the_admin():
    """README §7: every audit model is read-only in the admin, filtered by tab here."""
    model_admin = admin.site._registry[AppSettingsAuditEntry]

    assert isinstance(model_admin, AuditAdmin)
    assert "tab" in model_admin.list_display
    assert "tab" in model_admin.list_filter
    request = None  # permission hooks must not consult the request for an audit model
    assert model_admin.has_add_permission(request) is False
    assert model_admin.has_change_permission(request) is False
    assert model_admin.has_delete_permission(request) is False


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_the_migrations_build_and_seed_the_app_from_an_empty_database():
    """Acceptance: `migrate` on an empty database produces the tables *and* the §7 seed."""
    head = MigrationLoader(None, ignore_no_migrations=True).graph.leaf_nodes("app_settings")
    assert len(head) == 1, f"app_settings has diverged migrations: {head}"

    MigrationExecutor(connection).migrate([("app_settings", None)])
    remaining = {
        table
        for table in connection.introspection.table_names()
        if table.startswith("app_settings_")
    }
    assert remaining == set()

    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())

    store = StoreSettings.objects.get(pk=1)
    assert (store.business_name, store.currency, store.timezone) == (
        "MY STORE",
        "USD",
        "Pacific/Pohnpei",
    )
    rates = {rate.category.name: rate.rate for rate in TaxRate.objects.select_related("category")}
    assert rates == {"STANDARD": Decimal("0.00"), "EXEMPT": Decimal("0.00")}
