"""The bootstrap and development-seed commands (docs/spec/users.md §5, docs/prd/users.md §6).

§6.1 and §6.2 are the two ways an account appears without a signed-in actor: the one-time
interactive `bootstrap-admin` on a fresh deployment, and the idempotent `seed_dev` on a
developer's machine. These tests drive the commands through `call_command`, so the prompts, the
refusals, the derived Django flags and the audit rows are all observed as an operator would.
"""

import getpass
from io import StringIO

import pytest
from django.contrib.auth.hashers import check_password, make_password
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from eixnpos.apps.users import provisioning, services
from eixnpos.apps.users.models import Role, User, UserAction, UserAuditEntry

pytestmark = pytest.mark.django_db

PASSWORD = "operator password"
PIN_SEQUENCE = iter(str(number) for number in range(1000, 10000))


@pytest.fixture
def debug_on():
    """`seed_dev` gates on DEBUG, and Django's test runner forces DEBUG off (PRD §6.2)."""
    with override_settings(DEBUG=True):
        yield


def make_user(
    username: str,
    role: str = Role.CASHIER,
    *,
    pin: str | None = None,
    is_active: bool = True,
) -> User:
    """An existing account, written straight to the ORM; the commands are what is under test."""
    pin = pin or next(PIN_SEQUENCE)
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        role=role,
        password=make_password(PASSWORD),
        pin_hash=make_password(pin),
        pin_fingerprint=services.pin_fingerprint(pin),
        is_active=is_active,
        is_staff=role == Role.ADMIN,
        is_superuser=role == Role.ADMIN,
    )


def run_bootstrap(
    monkeypatch,
    *,
    username: str = "owner",
    display_name: str = "Dana Owner",
    password: str = PASSWORD,
    confirmation: str | None = None,
    pin: str = "4321",
    stdout: StringIO | None = None,
):
    """Answer the command's prompts in order and return what it printed."""
    answers = iter([username, display_name])
    secrets = iter([password, password if confirmation is None else confirmation, pin])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": next(secrets))
    return call_command("bootstrap-admin", stdout=stdout or StringIO())


# ------------------------------------------------------------------------------ bootstrap-admin


def test_bootstrap_creates_an_active_admin_from_the_operators_answers(monkeypatch):
    stdout = StringIO()

    run_bootstrap(monkeypatch, stdout=stdout)

    user = User.objects.get(username="owner")
    assert user.role == Role.ADMIN
    assert user.is_staff is True
    assert user.is_superuser is True
    assert user.is_active is True
    assert user.must_change_password is False
    assert user.display_name == "DANA OWNER"
    assert check_password(PASSWORD, user.password)
    assert check_password("4321", user.pin_hash)
    assert user.pin_fingerprint == services.pin_fingerprint("4321")
    assert "Created the admin account 'owner'." in stdout.getvalue()


def test_bootstrap_audits_the_account_it_created(monkeypatch):
    run_bootstrap(monkeypatch)

    user = User.objects.get(username="owner")
    entry = UserAuditEntry.objects.get(subject=user, action=UserAction.CREATED)
    assert entry.actor_id == user.pk
    assert entry.category == UserAuditEntry.Category.MASTER
    assert entry.reason is None


def test_bootstrap_refuses_to_run_when_an_active_admin_exists(monkeypatch):
    make_user("boss", Role.ADMIN)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("must not prompt"))
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": pytest.fail("must not prompt"))

    with pytest.raises(CommandError, match="active admin already exists"):
        call_command("bootstrap-admin", stdout=StringIO())

    assert User.objects.filter(username="owner").exists() is False


def test_bootstrap_still_runs_when_the_only_admin_is_archived(monkeypatch):
    make_user("boss", Role.ADMIN, is_active=False)

    run_bootstrap(monkeypatch)

    assert User.objects.get(username="owner").role == Role.ADMIN
    assert User.objects.filter(role=Role.ADMIN, is_active=True).count() == 1


def test_bootstrap_fails_cleanly_on_a_taken_username(monkeypatch):
    make_user("owner")

    with pytest.raises(CommandError, match="username is already taken"):
        run_bootstrap(monkeypatch)

    assert not User.objects.filter(role=Role.ADMIN).exists()


def test_bootstrap_treats_usernames_case_insensitively(monkeypatch):
    make_user("Owner")

    with pytest.raises(CommandError, match="username is already taken"):
        run_bootstrap(monkeypatch, username="owner")

    assert User.objects.count() == 1


def test_bootstrap_does_not_reuse_an_archived_accounts_username(monkeypatch):
    make_user("owner", is_active=False)

    with pytest.raises(CommandError, match="username is already taken"):
        run_bootstrap(monkeypatch)


def test_bootstrap_enforces_the_password_policy(monkeypatch):
    with pytest.raises(CommandError, match="at least 8 characters"):
        run_bootstrap(monkeypatch, password="short")

    assert User.objects.count() == 0


def test_bootstrap_requires_the_password_confirmation_to_match(monkeypatch):
    with pytest.raises(CommandError, match="do not match"):
        run_bootstrap(monkeypatch, confirmation="a different password")

    assert User.objects.count() == 0


def test_bootstrap_requires_a_valid_pin(monkeypatch):
    with pytest.raises(CommandError, match="PIN must be 4 to 6 digits"):
        run_bootstrap(monkeypatch, pin="12")

    assert User.objects.count() == 0


def test_bootstrap_refuses_a_pin_another_active_account_already_uses(monkeypatch):
    make_user("cashier", pin="4321")

    with pytest.raises(CommandError, match="PIN is already in use"):
        run_bootstrap(monkeypatch, pin="4321")

    assert not User.objects.filter(username="owner").exists()
    assert User.objects.count() == 1


# ------------------------------------------------------------------------------------ seed_dev


@pytest.mark.usefixtures("debug_on")
def test_seed_creates_the_three_documented_accounts():
    stdout = StringIO()

    call_command("seed_dev", stdout=stdout)

    assert set(User.objects.values_list("username", flat=True)) == {
        "admin",
        "manager",
        "cashier",
    }
    for spec in provisioning.SEED_ACCOUNTS:
        user = User.objects.get(username=spec.username)
        assert user.role == spec.role
        assert user.display_name == spec.display_name
        assert user.is_active is True
        assert user.must_change_password is False
        assert user.is_staff is (spec.role == Role.ADMIN)
        assert user.is_superuser is (spec.role == Role.ADMIN)
        assert check_password(spec.password, user.password)
        assert check_password(spec.pin, user.pin_hash)
        assert user.pin_fingerprint == services.pin_fingerprint(spec.pin)
        assert f"created: {spec.username} ({spec.role})" in stdout.getvalue()


@pytest.mark.usefixtures("debug_on")
def test_seed_is_idempotent_and_leaves_existing_accounts_untouched():
    call_command("seed_dev", stdout=StringIO())
    hashes = dict(User.objects.values_list("username", "password"))
    audit_rows = UserAuditEntry.objects.count()
    manager = User.objects.get(username="manager")
    manager.display_name = "RENAMED BY HAND"
    manager.save(update_fields=["display_name"])
    stdout = StringIO()

    call_command("seed_dev", stdout=stdout)

    assert User.objects.count() == 3
    assert dict(User.objects.values_list("username", "password")) == hashes
    assert UserAuditEntry.objects.count() == audit_rows
    assert User.objects.get(username="manager").display_name == "RENAMED BY HAND"
    assert "kept: manager (MANAGER)" in stdout.getvalue()


@pytest.mark.usefixtures("debug_on")
def test_seed_reset_password_restores_only_the_documented_credentials():
    call_command("seed_dev", stdout=StringIO())
    admin = User.objects.get(username="admin")
    admin.password = make_password("changed by hand")
    admin.pin_hash = make_password("9999")
    admin.pin_fingerprint = services.pin_fingerprint("9999")
    admin.must_change_password = True
    admin.version += 1
    admin.save()
    stdout = StringIO()

    call_command("seed_dev", "--reset-password", stdout=stdout)

    admin.refresh_from_db()
    assert check_password("admin", admin.password)
    assert check_password("0000", admin.pin_hash)
    assert admin.pin_fingerprint == services.pin_fingerprint("0000")
    assert admin.must_change_password is False
    assert admin.role == Role.ADMIN
    assert admin.display_name == "Administrator"
    assert "reset: admin (ADMIN)" in stdout.getvalue()
    actions = set(UserAuditEntry.objects.filter(subject=admin).values_list("action", flat=True))
    assert {UserAction.PASSWORD_RESET, UserAction.PIN_RESET} <= actions


def test_seed_refuses_to_run_when_debug_is_off():
    with override_settings(DEBUG=False):
        with pytest.raises(CommandError, match="--force"):
            call_command("seed_dev", stdout=StringIO())

    assert User.objects.count() == 0


def test_seed_force_runs_when_debug_is_off():
    with override_settings(DEBUG=False):
        call_command("seed_dev", "--force", stdout=StringIO())

    assert User.objects.count() == 3


@pytest.mark.usefixtures("debug_on")
def test_seed_leaves_an_existing_archived_seed_account_archived():
    archived = make_user("manager", Role.MANAGER, is_active=False)

    call_command("seed_dev", stdout=StringIO())

    archived.refresh_from_db()
    assert archived.is_active is False
    assert check_password(PASSWORD, archived.password)
    assert User.objects.count() == 3


@pytest.mark.usefixtures("debug_on")
def test_seed_fails_cleanly_when_a_documented_pin_is_already_in_use():
    make_user("someone", pin="0000")

    with pytest.raises(CommandError, match="PIN is already in use"):
        call_command("seed_dev", stdout=StringIO())

    assert not User.objects.filter(username="admin").exists()
    assert User.objects.count() == 1
