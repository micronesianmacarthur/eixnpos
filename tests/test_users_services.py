"""The account services: authority, roles, credentials and sign-in (docs/spec/users.md §2, §7).

These are the §7 rows that live in a service rather than the schema: PIN uniqueness becomes
`409 pin_in_use`, self-service changes are `403`, the last active admin is `409`, a manager
cannot create or touch an admin, archiving kills live sessions, and `users.services` imports no
other app's models. Every write is also checked for its audit row, because a change that leaves
no history is a defect the PRD calls out explicitly.
"""

import ast
from itertools import count
from pathlib import Path

import pytest
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.sessions.backends.db import SessionStore
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from eixnpos.apps.users import errors, services
from eixnpos.apps.users.models import Role, User, UserAction, UserAuditEntry
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

PIN_SEQUENCE = count(1000)
PASSWORD = "correct horse"


def make_user(
    username: str,
    role: str = Role.CASHIER,
    *,
    password: str = PASSWORD,
    pin: str | None = None,
    is_active: bool = True,
    must_change_password: bool = False,
) -> User:
    """An account fixture written straight to the ORM; the services are what is under test."""
    pin = pin or str(next(PIN_SEQUENCE))
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        role=role,
        password=make_password(password),
        pin_hash=make_password(pin),
        pin_fingerprint=services.pin_fingerprint(pin),
        is_active=is_active,
        must_change_password=must_change_password,
        is_staff=role == Role.ADMIN,
        is_superuser=role == Role.ADMIN,
    )


def audit_rows(user: User, action: str | None = None):
    rows = UserAuditEntry.objects.filter(subject=user)
    return rows.filter(action=action) if action else rows


# ------------------------------------------------------------------------------- create_user


def test_create_sets_the_forced_change_flag_derives_flags_and_writes_audit():
    manager = make_user("manager", Role.MANAGER)

    user = services.create_user(
        manager,
        username="cashier",
        display_name="  jane doe ",
        password="a strong password",
        pin="4321",
        role=Role.CASHIER,
        email="jane@example.com",
        phone="555",
    )

    assert user.display_name == "JANE DOE"
    assert user.must_change_password is True
    assert user.is_staff is False and user.is_superuser is False
    assert check_password("a strong password", user.password)
    assert check_password("4321", user.pin_hash)
    assert user.pin_fingerprint == services.pin_fingerprint("4321")

    entry = audit_rows(user, UserAction.CREATED).get()
    assert entry.actor_id == manager.pk
    assert entry.category == UserAuditEntry.Category.MASTER
    assert entry.reason is None


def test_manager_may_create_a_manager_but_not_an_admin():
    manager = make_user("manager", Role.MANAGER)

    made = services.create_user(
        manager,
        username="second-manager",
        display_name="Second Manager",
        password="a strong password",
        pin="4321",
        role=Role.MANAGER,
    )
    assert made.role == Role.MANAGER
    assert made.is_staff is False

    with pytest.raises(BusinessRule) as raised:
        services.create_user(
            manager,
            username="escalated",
            display_name="Escalated",
            password="a strong password",
            pin="9876",
            role=Role.ADMIN,
        )
    assert raised.value.code == errors.AUTHORITY_EXCEEDED
    assert raised.value.status_code == status.HTTP_403_FORBIDDEN
    assert not User.objects.filter(username="escalated").exists()


def test_a_cashier_cannot_create_an_account_at_all():
    cashier = make_user("cashier")

    with pytest.raises(BusinessRule) as raised:
        services.create_user(
            cashier,
            username="another",
            display_name="Another",
            password="a strong password",
            pin="4321",
        )

    assert raised.value.code == errors.AUTHORITY_EXCEEDED


def test_admin_creates_an_admin_with_the_django_flags_derived_from_the_role():
    admin = make_user("admin", Role.ADMIN)

    made = services.create_user(
        admin,
        username="second-admin",
        display_name="Second Admin",
        password="a strong password",
        pin="4321",
        role=Role.ADMIN,
    )

    assert made.is_staff is True
    assert made.is_superuser is True


def test_two_active_accounts_cannot_hold_the_same_pin():
    manager = make_user("manager", Role.MANAGER)
    services.create_user(
        manager,
        username="one",
        display_name="One",
        password="a strong password",
        pin="4321",
    )

    with pytest.raises(BusinessRule) as raised:
        services.create_user(
            manager,
            username="two",
            display_name="Two",
            password="a strong password",
            pin="4321",
        )

    assert raised.value.code == errors.PIN_IN_USE
    assert raised.value.status_code == status.HTTP_409_CONFLICT
    assert not User.objects.filter(username="two").exists()


def test_create_rejects_a_duplicate_username_case_insensitively():
    manager = make_user("manager", Role.MANAGER)
    make_user("cashier")

    with pytest.raises(ValidationError) as raised:
        services.create_user(
            manager,
            username="CASHIER",
            display_name="Duplicate",
            password="a strong password",
            pin="4321",
        )

    assert "username" in raised.value.detail


@pytest.mark.parametrize("username", ["ab", "has space", "  "])
def test_create_rejects_an_invalid_username(username):
    manager = make_user("manager", Role.MANAGER)

    with pytest.raises(ValidationError):
        services.create_user(
            manager,
            username=username,
            display_name="Someone",
            password="a strong password",
            pin="4321",
        )


@pytest.mark.parametrize("pin", ["123", "1234567", "12a4", ""])
def test_create_rejects_a_pin_that_is_not_four_to_six_digits(pin):
    manager = make_user("manager", Role.MANAGER)

    with pytest.raises(ValidationError):
        services.create_user(
            manager,
            username="cashier",
            display_name="Cashier",
            password="a strong password",
            pin=pin,
        )


# ------------------------------------------------------------------------------------ set_role


def test_promotion_flips_the_django_flags_and_audits_the_role_field():
    admin = make_user("admin", Role.ADMIN)
    cashier = make_user("cashier")

    services.set_role(admin, cashier, Role.MANAGER, reason="takes over evenings")

    cashier.refresh_from_db()
    assert cashier.role == Role.MANAGER
    assert cashier.is_staff is False and cashier.is_superuser is False
    entry = audit_rows(cashier, UserAction.ROLE_CHANGED).get()
    assert (entry.field, entry.old_value, entry.new_value) == (
        "role",
        "CASHIER",
        "MANAGER",
    )
    assert entry.reason == "takes over evenings"


def test_demoting_an_admin_clears_both_backend_flags_in_the_same_save():
    first = make_user("admin-one", Role.ADMIN)
    second = make_user("admin-two", Role.ADMIN)

    services.set_role(first, second, Role.MANAGER, reason="no longer operations")

    second.refresh_from_db()
    assert second.role == Role.MANAGER
    assert second.is_staff is False
    assert second.is_superuser is False


def test_a_manager_cannot_promote_anyone_to_admin():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier")

    with pytest.raises(BusinessRule) as raised:
        services.set_role(manager, cashier, Role.ADMIN, reason="escalation")

    assert raised.value.code == errors.AUTHORITY_EXCEEDED
    cashier.refresh_from_db()
    assert cashier.role == Role.CASHIER


def test_a_manager_cannot_touch_an_admin_account():
    manager = make_user("manager", Role.MANAGER)
    admin = make_user("admin", Role.ADMIN)

    with pytest.raises(BusinessRule) as raised:
        services.set_role(manager, admin, Role.MANAGER, reason="demotion")

    assert raised.value.code == errors.AUTHORITY_EXCEEDED


def test_self_role_change_is_forbidden():
    manager = make_user("manager", Role.MANAGER)
    make_user("manager-two", Role.MANAGER)

    with pytest.raises(BusinessRule) as raised:
        services.set_role(manager, manager, Role.CASHIER, reason="self")

    assert raised.value.code == errors.SELF_ACTION_FORBIDDEN
    assert raised.value.status_code == status.HTTP_403_FORBIDDEN


def test_demoting_the_last_active_admin_is_a_conflict():
    only_admin = make_user("admin", Role.ADMIN)

    with pytest.raises(BusinessRule) as raised:
        services.set_role(only_admin, only_admin, Role.MANAGER, reason="demote myself")

    assert raised.value.code == errors.LAST_ACTIVE_ADMIN
    assert raised.value.status_code == status.HTTP_409_CONFLICT
    assert raised.value.message == "This is the last active admin — promote another admin first."


def test_a_role_change_requires_a_reason():
    admin = make_user("admin", Role.ADMIN)
    cashier = make_user("cashier")

    with pytest.raises(ValidationError) as raised:
        services.set_role(admin, cashier, Role.MANAGER)

    assert "reason" in raised.value.detail


def test_a_role_change_on_an_archived_account_is_refused():
    admin = make_user("admin", Role.ADMIN)
    archived = make_user("old", is_active=False)

    with pytest.raises(BusinessRule) as raised:
        services.set_role(admin, archived, Role.MANAGER, reason="promote")

    assert raised.value.code == errors.ARCHIVED_USER


# ------------------------------------------------------------------------------- archive_user


def test_archive_deactivates_the_account_kills_its_sessions_and_audits():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier")

    cashier_session = SessionStore()
    cashier_session["_auth_user_id"] = str(cashier.pk)
    cashier_session.create()
    manager_session = SessionStore()
    manager_session["_auth_user_id"] = str(manager.pk)
    manager_session.create()

    services.archive_user(manager, cashier, reason="left the shop")

    cashier.refresh_from_db()
    assert cashier.is_active is False
    assert cashier.active_pin is None
    assert not SessionStore().exists(cashier_session.session_key)
    assert SessionStore().exists(manager_session.session_key)
    entry = audit_rows(cashier, UserAction.ARCHIVED).get()
    assert entry.actor_id == manager.pk
    assert entry.reason == "left the shop"


def test_archive_keeps_the_username_reserved():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier")

    services.archive_user(manager, cashier, reason="left")

    with pytest.raises(ValidationError):
        services.create_user(
            manager,
            username="cashier",
            display_name="New Cashier",
            password="a strong password",
            pin="4321",
        )


def test_a_manager_may_archive_another_manager():
    manager = make_user("manager", Role.MANAGER)
    peer = make_user("manager-two", Role.MANAGER)

    services.archive_user(manager, peer, reason="resigned")

    peer.refresh_from_db()
    assert peer.is_active is False


def test_a_manager_cannot_archive_an_admin():
    manager = make_user("manager", Role.MANAGER)
    admin = make_user("admin", Role.ADMIN)

    with pytest.raises(BusinessRule) as raised:
        services.archive_user(manager, admin, reason="take over")

    assert raised.value.code == errors.AUTHORITY_EXCEEDED


def test_self_archive_is_forbidden():
    manager = make_user("manager", Role.MANAGER)
    make_user("manager-two", Role.MANAGER)

    with pytest.raises(BusinessRule) as raised:
        services.archive_user(manager, manager, reason="self")

    assert raised.value.code == errors.SELF_ACTION_FORBIDDEN


def test_archiving_the_last_active_admin_is_a_conflict():
    only_admin = make_user("admin", Role.ADMIN)

    with pytest.raises(BusinessRule) as raised:
        services.archive_user(only_admin, only_admin, reason="archive myself")

    assert raised.value.code == errors.LAST_ACTIVE_ADMIN
    assert raised.value.status_code == status.HTTP_409_CONFLICT


def test_archiving_an_already_archived_account_is_a_conflict():
    manager = make_user("manager", Role.MANAGER)
    archived = make_user("old", is_active=False)

    with pytest.raises(BusinessRule) as raised:
        services.archive_user(manager, archived, reason="again")

    assert raised.value.code == errors.ARCHIVED_USER


# ------------------------------------------------------------------------------- restore_user


def test_restore_reactivates_with_the_role_unchanged_and_audits():
    manager = make_user("manager", Role.MANAGER)
    archived = make_user("old", Role.MANAGER, is_active=False)

    services.restore_user(manager, archived, reason="returned")

    archived.refresh_from_db()
    assert archived.is_active is True
    assert archived.role == Role.MANAGER
    entry = audit_rows(archived, UserAction.RESTORED).get()
    assert entry.reason == "returned"


def test_restore_of_an_active_account_is_a_no_op():
    manager = make_user("manager", Role.MANAGER)
    active = make_user("cashier")

    services.restore_user(manager, active, reason="already back")

    active.refresh_from_db()
    assert active.is_active is True
    assert not audit_rows(active, UserAction.RESTORED).exists()


def test_a_manager_cannot_restore_an_admin():
    manager = make_user("manager", Role.MANAGER)
    archived_admin = make_user("old-admin", Role.ADMIN, is_active=False)

    with pytest.raises(BusinessRule) as raised:
        services.restore_user(manager, archived_admin, reason="bring back")

    assert raised.value.code == errors.AUTHORITY_EXCEEDED


# --------------------------------------------------------------------------- reset_credentials


def test_password_reset_forces_a_change_and_never_records_the_value():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier", must_change_password=False)

    services.reset_credentials(
        manager, cashier, "password", "temporary password", reason="forgot it"
    )

    cashier.refresh_from_db()
    assert check_password("temporary password", cashier.password)
    assert cashier.must_change_password is True
    entry = audit_rows(cashier, UserAction.PASSWORD_RESET).get()
    assert entry.reason == "forgot it"
    assert entry.old_value is None and entry.new_value is None
    assert "temporary" not in (entry.old_value or "") + (entry.new_value or "")


def test_pin_reset_does_not_set_the_password_change_flag():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier")

    services.reset_credentials(manager, cashier, "pin", "4321", reason="forgot PIN")

    cashier.refresh_from_db()
    assert cashier.must_change_password is False
    assert check_password("4321", cashier.pin_hash)
    assert audit_rows(cashier, UserAction.PIN_RESET).exists()


def test_pin_reset_to_a_taken_pin_is_a_conflict():
    manager = make_user("manager", Role.MANAGER)
    make_user("one", pin="4321")
    cashier = make_user("two")

    with pytest.raises(BusinessRule) as raised:
        services.reset_credentials(manager, cashier, "pin", "4321", reason="reset")

    assert raised.value.code == errors.PIN_IN_USE
    cashier.refresh_from_db()
    assert not check_password("4321", cashier.pin_hash)


def test_a_manager_cannot_reset_an_admin_credential():
    manager = make_user("manager", Role.MANAGER)
    admin = make_user("admin", Role.ADMIN)

    with pytest.raises(BusinessRule) as raised:
        services.reset_credentials(manager, admin, "password", "new password", reason="x")

    assert raised.value.code == errors.AUTHORITY_EXCEEDED


def test_credential_reset_on_an_archived_account_is_refused():
    manager = make_user("manager", Role.MANAGER)
    archived = make_user("old", is_active=False)

    with pytest.raises(BusinessRule) as raised:
        services.reset_credentials(manager, archived, "pin", "4321", reason="x")

    assert raised.value.code == errors.ARCHIVED_USER


def test_a_manager_cannot_reset_their_own_credential_through_the_staff_path():
    manager = make_user("manager", Role.MANAGER)

    with pytest.raises(BusinessRule) as raised:
        services.reset_credentials(manager, manager, "password", "new password", reason="x")

    assert raised.value.code == errors.SELF_ACTION_FORBIDDEN
    manager.refresh_from_db()
    assert check_password(PASSWORD, manager.password)


# ------------------------------------------------------------------------ change_own_* and auth


def test_change_own_password_requires_the_current_password_and_clears_the_flag():
    cashier = make_user("cashier", must_change_password=True)

    with pytest.raises(ValidationError) as raised:
        services.change_own_password(cashier, "wrong password", "a new strong password")
    assert "current" in raised.value.detail

    services.change_own_password(cashier, PASSWORD, "a new strong password")

    cashier.refresh_from_db()
    assert check_password("a new strong password", cashier.password)
    assert cashier.must_change_password is False
    # The flag was set by someone else, so this is the forced change completing (PRD §3.6);
    # a voluntary change is the self-change row, asserted below.
    assert audit_rows(cashier, UserAction.FORCED_PASSWORD_CHANGE_COMPLETED).exists()


def test_a_voluntary_password_change_is_recorded_as_a_self_change():
    cashier = make_user("cashier")

    services.change_own_password(cashier, PASSWORD, "a new strong password")

    assert audit_rows(cashier, UserAction.SELF_PASSWORD_CHANGE).exists()
    assert not audit_rows(cashier, UserAction.FORCED_PASSWORD_CHANGE_COMPLETED).exists()


@pytest.mark.parametrize(
    ("new", "field"),
    [
        ("short", "new"),
        ("cashier", "new"),
        (PASSWORD, "new"),
    ],
)
def test_change_own_password_enforces_the_policy(new, field):
    cashier = make_user("cashier")

    with pytest.raises(ValidationError) as raised:
        services.change_own_password(cashier, PASSWORD, new)

    assert field in raised.value.detail


def test_change_own_pin_requires_the_password_and_a_distinct_unique_pin():
    cashier = make_user("cashier", pin="1111")

    with pytest.raises(ValidationError) as raised:
        services.change_own_pin(cashier, "wrong password", "2222")
    assert "current_password" in raised.value.detail

    with pytest.raises(ValidationError) as raised:
        services.change_own_pin(cashier, PASSWORD, "1111")
    assert "new_pin" in raised.value.detail

    with pytest.raises(ValidationError):
        services.change_own_pin(cashier, PASSWORD, "12")

    services.change_own_pin(cashier, PASSWORD, "2222")

    cashier.refresh_from_db()
    assert check_password("2222", cashier.pin_hash)
    assert cashier.pin_fingerprint == services.pin_fingerprint("2222")
    assert audit_rows(cashier, UserAction.SELF_PIN_CHANGE).exists()


def test_change_own_pin_to_another_active_accounts_pin_is_a_conflict():
    other = make_user("other", pin="4321")
    cashier = make_user("cashier", pin="1111")

    with pytest.raises(BusinessRule) as raised:
        services.change_own_pin(cashier, PASSWORD, "4321")

    assert raised.value.code == errors.PIN_IN_USE
    other.refresh_from_db()
    assert check_password("4321", other.pin_hash)


# -------------------------------------------------------------------------------- authenticate


def test_password_sign_in_works_for_every_role_and_username_is_case_insensitive():
    for role in Role:
        user = make_user(f"user-{role.lower()}", role)

        found, reason = services.authenticate(user.username.upper(), PASSWORD)

        assert (found, reason) == (user, services.AUTH_OK)


def test_pin_sign_in_works_for_cashier_and_manager_only():
    make_user("cashier", pin="1111")
    make_user("manager", Role.MANAGER, pin="2222")
    make_user("admin", Role.ADMIN, pin="3333")

    assert services.authenticate("cashier", "1111")[1] == services.AUTH_OK
    assert services.authenticate("manager", "2222")[1] == services.AUTH_OK
    assert services.authenticate("admin", "3333")[1] == services.AUTH_INVALID


def test_unknown_username_and_wrong_secret_share_one_reason():
    make_user("cashier", pin="1111")

    assert services.authenticate("nobody", "1111") == (None, services.AUTH_INVALID)
    assert services.authenticate("cashier", "9999")[1] == services.AUTH_INVALID


def test_an_archived_account_cannot_sign_in_even_with_the_right_password():
    archived = make_user("old", is_active=False)

    found, reason = services.authenticate("old", PASSWORD)

    assert found == archived
    assert reason == services.AUTH_ARCHIVED


def test_five_failures_lock_the_account_and_a_success_clears_everything():
    cashier = make_user("cashier")
    started = UserAuditEntry.objects.filter(subject=cashier).count()

    for attempt in range(1, services.MAX_FAILED_ATTEMPTS + 1):
        _, reason = services.authenticate("cashier", "wrong")
        expected = (
            services.AUTH_LOCKED
            if attempt == services.MAX_FAILED_ATTEMPTS
            else services.AUTH_INVALID
        )
        assert reason == expected

    cashier.refresh_from_db()
    assert cashier.locked_until is not None
    assert cashier.locked_until > timezone.now()
    assert cashier.failed_attempts == 0
    assert audit_rows(cashier, UserAction.LOCKOUT_STARTED).exists()

    # An attempt while locked is refused without touching the counter (still zero).
    _, reason = services.authenticate("cashier", "wrong")
    assert reason == services.AUTH_LOCKED
    cashier.refresh_from_db()
    assert cashier.failed_attempts == 0

    # Clear the lock as time would, then a correct credential succeeds and is audited.
    User.objects.filter(pk=cashier.pk).update(locked_until=None)
    _, reason = services.authenticate("cashier", PASSWORD)
    assert reason == services.AUTH_OK

    cashier.refresh_from_db()
    assert cashier.failed_attempts == 0
    assert cashier.locked_until is None
    assert cashier.last_sign_in is not None
    assert audit_rows(cashier, UserAction.SIGN_IN).exists()
    assert UserAuditEntry.objects.filter(subject=cashier).count() > started


def test_a_few_failures_then_a_success_resets_the_counter():
    cashier = make_user("cashier", pin="1111")

    for _ in range(services.MAX_FAILED_ATTEMPTS - 1):
        services.authenticate("cashier", "wrong")
    cashier.refresh_from_db()
    assert cashier.failed_attempts == services.MAX_FAILED_ATTEMPTS - 1

    assert services.authenticate("cashier", "1111")[1] == services.AUTH_OK

    cashier.refresh_from_db()
    assert cashier.failed_attempts == 0
    assert cashier.locked_until is None


def test_an_expired_lock_clears_itself_and_is_audited():
    cashier = make_user("cashier")
    User.objects.filter(pk=cashier.pk).update(
        failed_attempts=5, locked_until=timezone.now() - services.LOCKOUT_DURATION
    )

    _, reason = services.authenticate("cashier", PASSWORD)

    assert reason == services.AUTH_OK
    assert audit_rows(cashier, UserAction.LOCKOUT_CLEARED).exists()


def test_auth_events_record_the_client_ip_and_no_credential_value():
    cashier = make_user("cashier")

    services.authenticate("cashier", "wrong", client_ip="10.0.0.5")
    services.authenticate("cashier", PASSWORD, client_ip="10.0.0.5")

    failure = audit_rows(cashier, UserAction.SIGN_IN_FAILED).get()
    success = audit_rows(cashier, UserAction.SIGN_IN).get()
    for entry in (failure, success):
        assert entry.category == UserAuditEntry.Category.AUTH
        assert entry.client_ip == "10.0.0.5"
        assert entry.old_value is None and entry.new_value is None


# ------------------------------------------------------------------------------------ coupling


def test_users_services_imports_no_other_apps_models():
    """§7 Coupling: cross-app reads go through the caller's named service functions only."""
    path = Path("src/eixnpos/apps/users/services.py")
    tree = ast.parse(path.read_text(), filename=str(path))
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        for name in names:
            if name.startswith("eixnpos.apps."):
                assert name.startswith("eixnpos.apps.users"), (
                    f"{path} imports {name}; users' services may not reach another app"
                )
