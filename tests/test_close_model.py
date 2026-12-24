"""The close tables of docs/spec/close.md §1, proved at the database.

§1's columns, the seeded denomination set, the disposable attempt, the immutable record and the
generated-column "one backup at a time" are schema facts, not service conventions. This file
reads the **shipped** MySQL schema where a type, a generated expression or an index matters and
tries the illegal write where a rule matters, because a rule that only lives in the model is one
a bulk update ignores.

The three mechanism points this card added to §1 are asserted here: `CloseAuditEntry` exists
(the PRD's "Data and audit requirements" makes close started/committed/discarded audited),
`Denomination.version` exists so `CloseRecord.denomination_set_version` names something, and the
seed migration reverses as cleanly as it applies.
"""

import importlib
from decimal import Decimal
from pathlib import Path

import pytest
from django.apps import apps as django_apps
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import IntegrityError, models, transaction
from django.db.models.deletion import Collector
from django.test import RequestFactory
from django.utils import timezone

from eixnpos.apps.close.models import (
    BackupRun,
    BackupStatus,
    CloseAttempt,
    CloseAuditEntry,
    CloseRecord,
    CloseRecordImmutable,
    CloseRecordLine,
    Denomination,
    DenominationKind,
    Direction,
)
from eixnpos.apps.sales.models import TradingSession
from eixnpos.core.audit import AuditAdmin, AuditEntryImmutable

User = get_user_model()

pytestmark = pytest.mark.django_db

SEED = importlib.import_module("eixnpos.apps.close.migrations.0002_seed_denominations")


# ------------------------------------------------------------------------------------- fixtures


def make_actor(role: str = "CASHIER") -> User:
    """A valid account; any role may close (PRD §Users and permissions)."""
    username = f"closer-{role.lower()}-{User.objects.count() + 1}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_session(**overrides) -> TradingSession:
    values = {
        "number": TradingSession.objects.count() + 1,
        "opened_by": make_actor(),
        "opening_float": Decimal("200.00"),
    }
    values.update(overrides)
    return TradingSession.objects.create(**values)


def make_record(session: TradingSession | None = None, **overrides) -> CloseRecord:
    entity = session or make_session()
    values = {
        "session": entity,
        "opened_at": entity.opened_at,
        "opened_by": entity.opened_by,
        "closed_by": make_actor(),
        "closed_at": timezone.now(),
        "opening_float": Decimal("200.00"),
        "counted_total": Decimal("180.00"),
        "kept_float": Decimal("150.00"),
        "cash_tendered": Decimal("0.00"),
        "cash_refunded": Decimal("0.00"),
        "payments_received": Decimal("0.00"),
        "expected_cash": Decimal("200.00"),
        "difference": Decimal("-20.00"),
        "direction": Direction.SHORT,
        "reason": "Two tills counted as one.",
        "recounts": 1,
        "denomination_set_version": 1,
    }
    values.update(overrides)
    return CloseRecord.objects.create(**values)


def field_names(model) -> set[str]:
    return {field.name for field in model._meta.fields}


# -------------------------------------------------------------------------------- the app itself


def test_the_close_app_is_installed_after_sales():
    """README §9: build order `… → sales → close → dashboard`; migrations depend on it."""
    installed = [app for app in settings.INSTALLED_APPS if app.startswith("eixnpos.apps.")]
    assert installed.index("eixnpos.apps.sales") < installed.index("eixnpos.apps.close")
    config = django_apps.get_app_config("close")
    assert config.label == "close"
    assert config.name == "eixnpos.apps.close"


# ------------------------------------------------------------------------------ denominations


def test_the_seed_migration_is_the_us_set_with_every_coin_first():
    """§1, PRD §2: the seed is coins before bills, the US set, active and version 1.

    The seed is applied by running the data migration's own functions rather than assuming the
    row set is still there: a `TransactionTestCase` elsewhere in the suite flushes every table,
    and a data migration is not re-applied to a flushed database (Django does not reset
    `django_migrations`), so a test that read the rows the migration happened to leave would
    pass or fail depending on file order. This asserts the migration, deterministically.
    """
    SEED.unseed(django_apps, None)
    SEED.seed(django_apps, None)

    rows = list(Denomination.objects.order_by("display_order", "pk"))

    assert [(row.label, row.value, row.kind) for row in rows] == [
        ("1¢", Decimal("0.01"), DenominationKind.COIN),
        ("5¢", Decimal("0.05"), DenominationKind.COIN),
        ("10¢", Decimal("0.10"), DenominationKind.COIN),
        ("25¢", Decimal("0.25"), DenominationKind.COIN),
        ("50¢", Decimal("0.50"), DenominationKind.COIN),
        ("$1 coin", Decimal("1.00"), DenominationKind.COIN),
        ("$1", Decimal("1.00"), DenominationKind.BILL),
        ("$2", Decimal("2.00"), DenominationKind.BILL),
        ("$5", Decimal("5.00"), DenominationKind.BILL),
        ("$10", Decimal("10.00"), DenominationKind.BILL),
        ("$20", Decimal("20.00"), DenominationKind.BILL),
        ("$50", Decimal("50.00"), DenominationKind.BILL),
        ("$100", Decimal("100.00"), DenominationKind.BILL),
    ]
    kinds = [row.kind for row in rows]
    assert kinds == sorted(kinds, key=lambda kind: kind != DenominationKind.COIN)
    assert all(row.is_active for row in rows)
    assert {row.version for row in rows} == {1}


def test_the_seed_migration_reverses_to_nothing_and_reapplies():
    """§1: the data migration's reverse removes exactly what it inserted."""
    SEED.unseed(django_apps, None)
    assert Denomination.objects.count() == 0

    SEED.seed(django_apps, None)
    assert Denomination.objects.count() == len(SEED.DENOMINATIONS)

    SEED.unseed(django_apps, None)
    assert Denomination.objects.count() == 0


def test_a_value_and_kind_pair_is_unique_but_a_coin_and_a_bill_may_share_a_value():
    """§1: unique `(value, kind)` — the US set is why a value alone cannot be the key."""
    for kind, label in ((DenominationKind.COIN, "$3 coin"), (DenominationKind.BILL, "$3")):
        Denomination.objects.create(value=Decimal("3.00"), kind=kind, label=label, display_order=90)
    assert Denomination.objects.filter(value=Decimal("3.00")).count() == 2

    with pytest.raises(IntegrityError), transaction.atomic():
        Denomination.objects.create(
            value=Decimal("3.00"),
            kind=DenominationKind.COIN,
            label="$3 coin (again)",
            display_order=91,
        )


def test_a_denomination_must_be_worth_something():
    """§1's `DECIMAL(12,2)` value holds money; a zero-value row is not a denomination."""
    with pytest.raises(IntegrityError), transaction.atomic():
        Denomination.objects.create(
            value=Decimal("0.00"), kind=DenominationKind.COIN, label="nothing", display_order=1
        )


def test_denominations_are_editable_in_the_admin():
    """PRD §Data: reference data administered in Django admin in v1."""
    model_admin = admin.site._registry[Denomination]
    superuser = User.objects.create(
        username="admin-user",
        display_name="ADMIN USER",
        pin_hash="hash-admin",
        pin_fingerprint="fingerprint-admin",
        role="ADMIN",
        is_staff=True,
        is_superuser=True,
    )
    request = RequestFactory().get("/admin/")
    request.user = superuser

    assert model_admin.has_add_permission(request) is True
    assert model_admin.has_change_permission(request) is True
    assert model_admin.has_delete_permission(request) is True


# ----------------------------------------------------------------------------------- attempt


def test_an_attempt_defaults_to_step_one_and_is_one_per_session():
    """§1, §3: one row per session; step 1, no keep float, no recount, an empty payload."""
    session = make_session()
    attempt = CloseAttempt.objects.create(session=session, started_by=session.opened_by)

    stored = CloseAttempt.objects.get(pk=attempt.pk)
    assert stored.step == 1
    assert stored.keep_float is None
    assert stored.recounts == 0
    assert stored.payload == {}
    assert stored.updated_at is not None

    with pytest.raises(IntegrityError), transaction.atomic():
        CloseAttempt.objects.create(session=session, started_by=session.opened_by)


def test_an_attempt_cannot_sit_outside_the_three_steps():
    """§3: steps 1-3 only; the CHECK is what refuses a fourth state."""
    session = make_session()
    with pytest.raises(IntegrityError), transaction.atomic():
        CloseAttempt.objects.create(session=session, started_by=session.opened_by, step=4)


# ----------------------------------------------------------------------------------- record


def test_a_written_close_record_cannot_be_saved_again_or_deleted():
    """§1, PRD §5: the record is immutable through any path, the queryset included."""
    record = make_record()

    record.counted_total = Decimal("999.00")
    with pytest.raises(CloseRecordImmutable):
        record.save()

    with pytest.raises(CloseRecordImmutable):
        record.delete()

    with pytest.raises(CloseRecordImmutable):
        CloseRecord.objects.filter(pk=record.pk).update(counted_total=Decimal("1.00"))

    with pytest.raises(CloseRecordImmutable):
        CloseRecord.objects.all().delete()


def test_a_written_close_record_line_cannot_be_saved_again_or_deleted():
    """§1: the denomination lines are snapshots and are as final as the record."""
    record = make_record()
    line = CloseRecordLine.objects.create(
        record=record,
        kind=DenominationKind.BILL,
        label="$20",
        value=Decimal("20.00"),
        counted_qty=9,
        removed_qty=7,
        kept_qty=2,
    )

    line.removed_qty = 0
    with pytest.raises(CloseRecordImmutable):
        line.save()
    with pytest.raises(CloseRecordImmutable):
        line.delete()
    with pytest.raises(CloseRecordImmutable):
        CloseRecordLine.objects.filter(pk=line.pk).delete()


def test_the_record_and_its_lines_are_read_only_in_the_admin():
    """PRD §Data: editing or deleting a close record is impossible, the admin included."""
    for model in (CloseRecord, CloseRecordLine):
        model_admin = admin.site._registry[model]
        assert model_admin.has_add_permission(None) is False
        assert model_admin.has_change_permission(None) is False
        assert model_admin.has_delete_permission(None) is False
        assert set(model_admin.get_readonly_fields(None)) == field_names(model)


def test_a_session_with_a_close_record_cannot_be_deleted():
    """PRD §Data: the record names the session, so the session is `PROTECT`ed."""
    record = make_record()
    with pytest.raises(models.ProtectedError):
        Collector(using="default").collect([record.session])


# ------------------------------------------------------------------------------------ backup


def test_a_second_running_backup_is_refused_by_the_generated_index():
    """§6, decision K4: `running_marker` is 1 while RUNNING and NULL otherwise, uniquely."""
    first = BackupRun.objects.create(filename="a.sql", trigger_source="manual")
    assert first.running_marker == 1

    with pytest.raises(IntegrityError), transaction.atomic():
        BackupRun.objects.create(filename="b.sql", trigger_source="manual")

    first.status = BackupStatus.SUCCEEDED
    first.finished_at = timezone.now()
    first.size_bytes = 1024
    first.save()
    assert BackupRun.objects.get(pk=first.pk).running_marker is None

    second = BackupRun.objects.create(filename="b.sql", trigger_source="close")
    assert second.running_marker == 1

    finished = BackupRun.objects.create(
        filename="c.sql", trigger_source="manual", status=BackupStatus.FAILED
    )
    assert finished.running_marker is None
    # Two finished runs coexist with the one running row: NULLs do not collide.
    assert BackupRun.objects.count() == 3


def test_the_generated_column_is_a_stored_if_on_status():
    """§6: the column is generated by the database, not written by the service."""
    field = BackupRun._meta.get_field("running_marker")
    assert field.generated is True
    assert "RUNNING" in str(field.expression).upper()


def test_a_backup_run_is_read_only_in_the_admin():
    """A dump's outcome is written by the command; an admin edit would falsify it."""
    model_admin = admin.site._registry[BackupRun]
    assert model_admin.has_add_permission(None) is False
    assert model_admin.has_change_permission(None) is False
    assert model_admin.has_delete_permission(None) is False


# ------------------------------------------------------------------------------------- audit


def test_the_close_audit_trail_is_append_only_and_read_only_in_the_admin():
    """PRD §Data: close started/committed/discarded are audited on their own trail."""
    session = make_session()
    entry = CloseAuditEntry.record(session.opened_by, "started", session)[0]

    assert field_names(CloseAuditEntry) == {
        "id",
        "actor",
        "at",
        "action",
        "field",
        "old_value",
        "new_value",
        "reason",
        "subject",
    }
    with pytest.raises(AuditEntryImmutable):
        entry.save()
    with pytest.raises(AuditEntryImmutable):
        entry.delete()

    model_admin = admin.site._registry[CloseAuditEntry]
    assert isinstance(model_admin, AuditAdmin)
    assert model_admin.has_change_permission(None) is False
    assert model_admin.has_delete_permission(None) is False


def test_the_cogs_column_is_nullable_money():
    """ADR 0035 §1, close §1: DECIMAL(12,2), nullable — `NULL` is "written before the column"."""
    field = CloseRecord._meta.get_field("cogs")

    assert isinstance(field, models.DecimalField)
    assert (field.max_digits, field.decimal_places) == (12, 2)
    assert field.null is True
    assert make_record().cogs is None


def test_the_cogs_column_holds_the_figure_the_commit_froze():
    """ADR 0035 §1: the stored figure is money, 2dp, written once with the record."""
    assert make_record(cogs=Decimal("12.34")).cogs == Decimal("12.34")


def test_the_adr_0037_columns_are_nullable_and_stay_null_on_an_older_record():
    """close §1, ADR 0037 §2: a record written before the decision carries `NULL` in all six."""
    for name in ("sales_count", "void_count", "return_count", "categories"):
        assert CloseRecord._meta.get_field(name).null is True
    for name in ("tax_included", "discount_total"):
        field = CloseRecord._meta.get_field(name)
        assert (field.max_digits, field.decimal_places, field.null) == (12, 2, True)

    record = make_record()

    assert (record.sales_count, record.void_count, record.return_count) == (None, None, None)
    assert (record.tax_included, record.discount_total) == (None, None)
    assert record.categories is None


def test_the_adr_0037_columns_hold_the_figures_the_commit_froze():
    """close §1: the counts, the money and the ordered category list as the record stores them."""
    categories = [
        {
            "name": "BEVERAGES",
            "units": "2.000",
            "net_sales": "20.00",
            "cogs": "6.00",
            "gross_profit": "14.00",
        }
    ]

    record = make_record(
        sales_count=3,
        void_count=1,
        return_count=0,
        tax_included=Decimal("2.86"),
        discount_total=Decimal("1.50"),
        categories=categories,
    )

    stored = CloseRecord.objects.get(pk=record.pk)
    assert (stored.sales_count, stored.void_count, stored.return_count) == (3, 1, 0)
    assert (stored.tax_included, stored.discount_total) == (Decimal("2.86"), Decimal("1.50"))
    assert stored.categories == categories


def test_the_close_tables_are_the_ones_the_spec_names():
    """§1 plus the audit table this branch records: one row per close, no stray columns."""
    assert field_names(Denomination) == {
        "id",
        "value",
        "label",
        "kind",
        "display_order",
        "is_active",
        "version",
    }
    assert field_names(CloseRecordLine) == {
        "id",
        "record",
        "kind",
        "label",
        "value",
        "counted_qty",
        "removed_qty",
        "kept_qty",
    }
    assert {"running_marker", "filename", "trigger_source", "triggered_by"} <= field_names(
        BackupRun
    )
    # The audit table is the one §1 did not list (PRD "Data and audit requirements").
    assert Path("src/eixnpos/apps/close/migrations/0001_initial.py").exists()
