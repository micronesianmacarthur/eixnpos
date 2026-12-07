"""Contract tests for `eixnpos.core.audit` (docs/spec/core.md §5 and §7).

§5 fixes what an audit row is: actor, timestamp, action, field, old value, new value, reason,
and the subject FK on the concrete subclass — one row per changed field, written inside the
caller's transaction. It also fixes what an audit row is not: editable or deletable, in code
or in the Django admin.

The concrete subclass lives in `tests.auditapp`, a real app with a real migration, installed
only by the dev settings, so these rules are exercised against a migrated MySQL table rather
than a model class that never reached a database.
"""

from decimal import Decimal

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder
from django.test import RequestFactory
from django.urls import reverse

from eixnpos.core.audit import AuditAdmin, AuditBase, AuditEntryImmutable
from tests.auditapp.models import Widget, WidgetAuditEntry


@pytest.fixture
def actor(db):
    """A signed-in account; model-agnostic so the users app can change the user model."""
    User = get_user_model()
    user = User(**{User.USERNAME_FIELD: "audit-actor"})
    user.set_unusable_password()
    user.save()
    return user


@pytest.fixture
def owner(db):
    """A superuser, so a refusal cannot be explained away by missing permissions."""
    User = get_user_model()
    user = User(**{User.USERNAME_FIELD: "audit-owner", "is_staff": True, "is_superuser": True})
    user.set_unusable_password()
    user.save()
    return user


@pytest.fixture
def widget(db):
    return Widget.objects.create(name="gadget")


def test_audit_base_is_abstract_with_the_documented_columns():
    """The kernel provides the columns and no table; the subject FK belongs to the subclass."""
    assert AuditBase._meta.abstract is True

    fields = {field.name for field in AuditBase._meta.get_fields()}
    assert {
        "actor",
        "at",
        "action",
        "field",
        "old_value",
        "new_value",
        "reason",
    } <= fields
    assert "subject" not in fields  # core.md §5: declared on the concrete subclass


def test_concrete_subclass_migrated_on_the_test_database(db):
    """The test app's migration ran; the §5 columns exist on a real table."""
    assert MigrationRecorder.Migration.objects.filter(
        app="audit_test", name="0001_initial"
    ).exists()

    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, WidgetAuditEntry._meta.db_table
            )
        }
    assert {
        "id",
        "actor_id",
        "at",
        "action",
        "field",
        "old_value",
        "new_value",
        "reason",
        "subject_id",
    } <= columns


def test_record_writes_one_row_per_changed_field(actor, widget):
    """Two changed fields are two rows, each naming its field and both values."""
    entries = WidgetAuditEntry.record(
        actor,
        "updated",
        widget,
        {"name": ("gadget", "gizmo"), "notes": (None, "first")},
        reason="rename",
    )

    rows = list(WidgetAuditEntry.objects.filter(subject=widget).order_by("id"))
    assert len(entries) == len(rows) == 2
    assert [row.field for row in rows] == ["name", "notes"]
    assert [(row.old_value, row.new_value) for row in rows] == [
        ("gadget", "gizmo"),
        (None, "first"),
    ]
    for row in rows:
        assert row.actor_id == actor.pk
        assert row.subject_id == widget.pk
        assert row.action == "updated"
        assert row.reason == "rename"
        assert row.at is not None


def test_record_stores_values_as_text(actor, widget):
    """An audit row must outlive the column's type: numbers become their text form."""
    WidgetAuditEntry.record(actor, "updated", widget, {"price": (Decimal("1.50"), None)})
    WidgetAuditEntry.record(actor, "updated", widget, {"quantity": (0, 3)})

    rows = list(WidgetAuditEntry.objects.filter(subject=widget).order_by("id"))
    assert [(row.field, row.old_value, row.new_value) for row in rows] == [
        ("price", "1.50", None),
        ("quantity", "0", "3"),
    ]


def test_record_with_no_changes_writes_one_row_level_entry(actor, widget):
    """`created`/`archived`/`posted` carry no field; the action itself is the row."""
    entries = WidgetAuditEntry.record(actor, "created", widget)
    assert len(entries) == 1

    row = WidgetAuditEntry.objects.get(pk=entries[0].pk)
    assert (row.action, row.field, row.old_value, row.new_value) == (
        "created",
        None,
        None,
        None,
    )
    assert row.subject_id == widget.pk


def test_record_rolls_back_with_the_caller(actor, widget):
    """Rows are written in the caller's transaction, so a failed change leaves no history."""
    with pytest.raises(RuntimeError):
        with transaction.atomic():
            WidgetAuditEntry.record(actor, "updated", widget, {"name": ("a", "b")})
            raise RuntimeError("the change itself failed")

    assert not WidgetAuditEntry.objects.exists()


def test_save_refuses_to_update_an_existing_row(actor, widget):
    row = WidgetAuditEntry.record(actor, "created", widget)[0]

    row.reason = "rewritten"
    with pytest.raises(AuditEntryImmutable):
        row.save()

    row.refresh_from_db()
    assert row.reason is None


def test_delete_raises_and_keeps_the_row(actor, widget):
    row = WidgetAuditEntry.record(actor, "created", widget)[0]

    with pytest.raises(AuditEntryImmutable):
        row.delete()

    assert WidgetAuditEntry.objects.filter(pk=row.pk).exists()


def test_queryset_update_raises(actor, widget):
    WidgetAuditEntry.record(actor, "created", widget)

    with pytest.raises(AuditEntryImmutable):
        WidgetAuditEntry.objects.update(reason="rewritten")

    assert WidgetAuditEntry.objects.get().reason is None


def test_queryset_delete_raises(actor, widget):
    WidgetAuditEntry.record(actor, "created", widget)

    with pytest.raises(AuditEntryImmutable):
        WidgetAuditEntry.objects.all().delete()

    assert WidgetAuditEntry.objects.exists()


def test_audit_model_is_registered_read_only_in_the_admin(owner):
    """§5: every audit model is registered; §7: the admin cannot add, change or delete."""
    model_admin = admin.site._registry.get(WidgetAuditEntry)
    assert isinstance(model_admin, AuditAdmin)

    request = RequestFactory().get("/admin/")
    request.user = owner
    assert model_admin.has_add_permission(request) is False
    assert model_admin.has_change_permission(request) is False
    assert model_admin.has_delete_permission(request) is False


def test_admin_shows_a_row_but_refuses_to_change_it(client, owner, actor, widget):
    """The view is read-only: listing and reading work, the submit path is a 403."""
    row = WidgetAuditEntry.record(actor, "created", widget)[0]
    client.force_login(owner)
    change_url = reverse("admin:audit_test_widgetauditentry_change", args=[row.pk])

    changelist = client.get(reverse("admin:audit_test_widgetauditentry_changelist"))
    assert changelist.status_code == 200
    assert client.get(change_url).status_code == 200  # readable, every field read-only

    change = client.post(change_url, {"action": "rewritten", "reason": "rewritten"})
    assert change.status_code == 403
    row.refresh_from_db()
    assert row.reason is None


def test_admin_refuses_the_delete_view(client, owner, actor, widget):
    row = WidgetAuditEntry.record(actor, "created", widget)[0]
    client.force_login(owner)

    delete = client.get(reverse("admin:audit_test_widgetauditentry_delete", args=[row.pk]))
    assert delete.status_code == 403
    assert WidgetAuditEntry.objects.filter(pk=row.pk).exists()
