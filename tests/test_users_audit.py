"""The users audit trail (docs/prd/users.md §7; docs/spec/README.md §7).

§7 fixes what an account's history is — one immutable `UserAuditEntry` per changed field, a
category the trail view filters by, a client IP on authentication events, a required reason on
the dangerous actions, and never a credential value — and who may read it: an admin any account,
a manager cashier and manager accounts, a cashier none.

The table extends the shared `AuditBase`, so the append-only rule and the row-per-field shape
are proven in `test_core_audit.py`; here the tests are the users-side policy on top of that and
the concrete table on MySQL.
"""

import hashlib

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import ProtectedError
from django.test import RequestFactory
from rest_framework.exceptions import PermissionDenied

from eixnpos.apps.users.audit import audit_entries_for, record_auth_event, record_master_change
from eixnpos.apps.users.models import (
    AUTH_ACTIONS,
    MASTER_CHANGE_ACTIONS,
    Role,
    UserAction,
    UserAuditEntry,
)
from eixnpos.core.audit import AuditAdmin, AuditEntryImmutable

User = get_user_model()

pytestmark = pytest.mark.django_db


def make_user(username: str, role: str = Role.CASHIER, **overrides) -> User:
    """A valid account; the PIN fingerprint is derived so two fixtures never collide."""
    values = {
        "username": username,
        "display_name": username.upper(),
        "role": role,
        "pin_hash": f"hash-{username}",
        "pin_fingerprint": hashlib.sha256(username.encode()).hexdigest(),
    }
    values.update(overrides)
    return User.objects.create(**values)


@pytest.fixture
def admin_user(db) -> User:
    return make_user("boss", Role.ADMIN)


@pytest.fixture
def manager_user(db) -> User:
    return make_user("manager", Role.MANAGER)


@pytest.fixture
def cashier_user(db) -> User:
    return make_user("cashier", Role.CASHIER)


def test_the_trail_is_a_concrete_table_with_the_prd_columns(db):
    """§7: `UserAuditEntry` is a real users-owned table, not just a model class."""
    assert UserAuditEntry._meta.abstract is False
    assert UserAuditEntry._meta.label_lower == "users.userauditentry"

    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, UserAuditEntry._meta.db_table
            )
        }
    assert {
        "id",
        "actor_id",
        "subject_id",
        "at",
        "action",
        "field",
        "old_value",
        "new_value",
        "reason",
        "category",
        "client_ip",
    } <= columns


def test_a_master_change_writes_one_row_per_changed_field(admin_user, cashier_user):
    """§7: an edit is one entry per field, carrying both values and the actor."""
    entries = record_master_change(
        admin_user,
        cashier_user,
        UserAction.UPDATED,
        {"display_name": ("OLD NAME", "NEW NAME"), "phone": (None, "0400 000 000")},
    )

    rows = list(UserAuditEntry.objects.filter(subject=cashier_user).order_by("id"))
    assert len(entries) == len(rows) == 2
    assert [(row.field, row.old_value, row.new_value) for row in rows] == [
        ("display_name", "OLD NAME", "NEW NAME"),
        ("phone", None, "0400 000 000"),
    ]
    for row in rows:
        assert row.category == UserAuditEntry.Category.MASTER
        assert row.actor_id == admin_user.pk
        assert row.subject_id == cashier_user.pk
        assert row.action == "updated"
        assert row.client_ip is None
        assert row.at is not None


@pytest.mark.parametrize(
    "action",
    [
        UserAction.ROLE_CHANGED,
        UserAction.ARCHIVED,
        UserAction.RESTORED,
        UserAction.PASSWORD_RESET,
        UserAction.PIN_RESET,
    ],
)
def test_the_actions_the_prd_names_require_a_reason(admin_user, cashier_user, action):
    """§7: role change, archive, restore and the resets may not be recorded without a reason."""
    with pytest.raises(ValueError, match="reason is required"):
        record_master_change(admin_user, cashier_user, action)

    assert not UserAuditEntry.objects.exists()


def test_a_reasoned_role_change_records_both_roles(admin_user, cashier_user):
    """§7 + §1.3: the role change is a field row with the old and new role, plus its reason."""
    record_master_change(
        admin_user,
        cashier_user,
        UserAction.ROLE_CHANGED,
        {"role": (Role.CASHIER, Role.MANAGER)},
        reason="covering the shop while the manager is away",
    )

    row = UserAuditEntry.objects.get()
    assert (row.action, row.reason) == (
        "role_changed",
        "covering the shop while the manager is away",
    )
    assert (row.field, row.old_value, row.new_value) == ("role", "CASHIER", "MANAGER")


def test_an_identity_edit_needs_no_reason(admin_user, cashier_user):
    """§7: a reason is optional for display-name and contact edits."""
    record_master_change(
        admin_user, cashier_user, UserAction.UPDATED, {"email": (None, "cashier@example.test")}
    )

    row = UserAuditEntry.objects.get()
    assert (row.action, row.reason, row.new_value) == ("updated", None, "cashier@example.test")


def test_an_auth_event_records_its_category_and_client_ip(cashier_user):
    """§7: a failed sign-in is an auth event, attributed to the client IP, with no reason."""
    record_auth_event(cashier_user, UserAction.SIGN_IN_FAILED, client_ip="203.0.113.7")

    row = UserAuditEntry.objects.get()
    assert (row.category, row.action, row.client_ip) == (
        UserAuditEntry.Category.AUTH,
        "sign_in_failed",
        "203.0.113.7",
    )
    assert row.actor_id == row.subject_id == cashier_user.pk
    assert (row.field, row.old_value, row.new_value, row.reason) == (None, None, None, None)


def test_an_approval_event_names_the_approver_as_the_actor(manager_user, cashier_user):
    """§7: approval granted/rejected is an auth event; the approver is the actor."""
    record_auth_event(
        cashier_user,
        UserAction.APPROVAL_GRANTED,
        actor=manager_user,
        client_ip="198.51.100.4",
    )

    row = UserAuditEntry.objects.get()
    assert (row.actor_id, row.subject_id) == (manager_user.pk, cashier_user.pk)
    assert (row.category, row.action) == (UserAuditEntry.Category.AUTH, "approval_granted")


def test_an_action_from_the_wrong_category_is_refused(admin_user, cashier_user):
    """§7: the two categories have disjoint action sets, so the view's filter stays honest."""
    with pytest.raises(ValueError, match="not a master-change action"):
        record_master_change(admin_user, cashier_user, UserAction.SIGN_IN)

    with pytest.raises(ValueError, match="not an auth action"):
        record_auth_event(cashier_user, UserAction.UPDATED)

    assert MASTER_CHANGE_ACTIONS.isdisjoint(AUTH_ACTIONS)


def test_the_category_decides_which_extra_facts_are_allowed(admin_user, cashier_user):
    """§7: an IP belongs to auth events, a reason does not; an unknown category is a bug."""
    with pytest.raises(ValueError, match="only auth events carry a client IP"):
        UserAuditEntry.record(
            admin_user,
            UserAction.UPDATED,
            cashier_user,
            category=UserAuditEntry.Category.MASTER,
            client_ip="203.0.113.7",
        )

    with pytest.raises(ValueError, match="auth events carry no reason"):
        UserAuditEntry.record(
            cashier_user,
            UserAction.SIGN_IN,
            cashier_user,
            category=UserAuditEntry.Category.AUTH,
            reason="because",
        )

    with pytest.raises(ValueError, match="unknown audit category"):
        UserAuditEntry.record(admin_user, UserAction.UPDATED, cashier_user, category="nonsense")

    assert not UserAuditEntry.objects.exists()


@pytest.mark.parametrize(
    "field",
    ["password", "pin", "pin_hash", "pin_fingerprint", "active_pin", "new_pin", "secret"],
)
def test_credential_material_can_never_be_a_changed_field(admin_user, cashier_user, field):
    """§7: a credential value or hash never enters an audit row."""
    with pytest.raises(ValueError, match="credential"):
        record_master_change(
            admin_user,
            cashier_user,
            UserAction.PASSWORD_RESET,
            {field: ("old-secret", "new-secret")},
            reason="forgotten",
        )

    assert not UserAuditEntry.objects.exists()


def test_a_reset_entry_names_who_and_why_but_never_the_value(admin_user, cashier_user):
    """§7: a reset is a row-level entry — who did it and why, never what it was set to."""
    record_master_change(
        admin_user, cashier_user, UserAction.PASSWORD_RESET, reason="forgot it at the till"
    )

    row = UserAuditEntry.objects.get()
    assert (row.action, row.reason) == ("password_reset", "forgot it at the till")
    assert (row.field, row.old_value, row.new_value) == (None, None, None)
    assert row.actor_id == admin_user.pk


def test_history_rolls_back_with_the_change_it_describes(admin_user, cashier_user):
    """§7 + core §5: rows commit or roll back with the change, never on their own."""
    with pytest.raises(RuntimeError):
        with transaction.atomic():
            record_master_change(
                admin_user, cashier_user, UserAction.UPDATED, {"phone": (None, "1")}
            )
            raise RuntimeError("the account change itself failed")

    assert not UserAuditEntry.objects.exists()


def test_history_is_append_only(admin_user, cashier_user):
    """§7: the trail is never editable and never deleted, on the concrete table too."""
    row = record_master_change(
        admin_user, cashier_user, UserAction.UPDATED, {"phone": (None, "1")}
    )[0]

    row.reason = "rewritten"
    with pytest.raises(AuditEntryImmutable):
        row.save()
    with pytest.raises(AuditEntryImmutable):
        row.delete()
    with pytest.raises(AuditEntryImmutable):
        UserAuditEntry.objects.update(reason="rewritten")

    row.refresh_from_db()
    assert row.reason is None
    assert UserAuditEntry.objects.filter(pk=row.pk).exists()


def test_an_account_with_history_cannot_be_hard_deleted(admin_user, cashier_user):
    """§7 + §1.5: history protects the account row — users are archived, never deleted."""
    record_master_change(admin_user, cashier_user, UserAction.UPDATED, {"phone": (None, "1")})

    with pytest.raises(ProtectedError):
        cashier_user.delete()

    assert User.objects.filter(pk=cashier_user.pk).exists()


def test_the_trail_is_registered_read_only_in_the_admin(admin_user):
    """§7: an operator can read the trail in the admin and cannot add, change or delete a row."""
    model_admin = admin.site._registry.get(UserAuditEntry)
    assert isinstance(model_admin, AuditAdmin)

    request = RequestFactory().get("/admin/")
    request.user = admin_user
    assert model_admin.has_add_permission(request) is False
    assert model_admin.has_change_permission(request) is False
    assert model_admin.has_delete_permission(request) is False


def test_an_admin_reads_every_accounts_trail(admin_user, manager_user, cashier_user):
    """§7 visibility: an admin reads any account, including another admin's."""
    record_auth_event(cashier_user, UserAction.SIGN_IN, client_ip="203.0.113.9")
    record_auth_event(admin_user, UserAction.SIGN_IN, client_ip="203.0.113.9")

    assert audit_entries_for(admin_user, cashier_user).count() == 1
    assert audit_entries_for(admin_user, admin_user).count() == 1
    assert audit_entries_for(admin_user, manager_user).count() == 0


def test_a_manager_reads_staff_trails_but_never_an_admins(admin_user, manager_user, cashier_user):
    """§7 + §2.3: a manager sees cashier and manager history only; admin accounts are read-only."""
    record_auth_event(cashier_user, UserAction.SIGN_IN, client_ip="203.0.113.9")
    record_auth_event(manager_user, UserAction.SIGN_IN, client_ip="203.0.113.9")
    record_auth_event(admin_user, UserAction.SIGN_IN, client_ip="203.0.113.9")

    assert audit_entries_for(manager_user, cashier_user).count() == 1
    assert audit_entries_for(manager_user, manager_user).count() == 1
    with pytest.raises(PermissionDenied):
        audit_entries_for(manager_user, admin_user)


def test_a_cashier_reads_no_trail(cashier_user):
    """§7 visibility: a cashier reads none, not even their own."""
    with pytest.raises(PermissionDenied):
        audit_entries_for(cashier_user, cashier_user)


def test_an_archived_reader_is_refused(manager_user, cashier_user):
    """§7 + §2.3: an archived manager has no authority left to read a trail."""
    manager_user.is_active = False
    manager_user.save(update_fields=["is_active"])

    with pytest.raises(PermissionDenied):
        audit_entries_for(manager_user, cashier_user)


def test_the_trail_reads_newest_first_and_filters_by_category(admin_user, cashier_user):
    """§7 + §5.4: newest first, filterable by the master-change / auth-event category."""
    first = record_master_change(
        admin_user, cashier_user, UserAction.UPDATED, {"phone": (None, "1")}
    )[0]
    second = record_auth_event(cashier_user, UserAction.SIGN_IN, client_ip="203.0.113.9")[0]

    entries = list(audit_entries_for(admin_user, cashier_user))
    assert [entry.pk for entry in entries] == [second.pk, first.pk]

    auth_only = list(
        audit_entries_for(admin_user, cashier_user, category=UserAuditEntry.Category.AUTH)
    )
    assert [entry.pk for entry in auth_only] == [second.pk]


def test_an_archived_account_keeps_a_readable_trail(admin_user, cashier_user):
    """§5.4: the subject stays resolvable after archiving, so history renders with its name."""
    record_auth_event(cashier_user, UserAction.SIGN_IN, client_ip="203.0.113.9")
    cashier_user.is_active = False
    cashier_user.save(update_fields=["is_active"])
    record_master_change(admin_user, cashier_user, UserAction.RESTORED, reason="back at work")

    entries = list(audit_entries_for(admin_user, cashier_user))
    assert len(entries) == 2
    assert entries[0].subject.display_name == "CASHIER"
    assert entries[0].subject.is_active is False
