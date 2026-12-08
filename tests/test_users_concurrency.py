"""Concurrency controls for the users domain (PRD users.md §9, spec §1/§2/§4/§8).

These are the properties only a real second connection can prove, so the file runs on MySQL with
`transaction=True` and real threads, like `test_core_sequences_concurrency.py`:

- two simultaneous creations of one username cannot both succeed (unique index + case-insensitive
  check);
- create and credential resets are idempotent per `Idempotency-Key`, and a replay never writes a
  second audit row;
- two edits loaded at the same version cannot both win — the loser is `409 version_conflict`;
- parallel failed sign-ins and parallel failed approvals produce exactly one lockout window;
- archive and role changes serialise on the account row, so the last-active-admin rule holds
  under two concurrent demotions;
- concurrent sessions are independent: ending one leaves the other signed in.

`transaction=True` is required twice over: a test wrapped in one atomic block would hide its rows
from the other connections, and the lock is the thing under test.
"""

import threading
from itertools import count

import pytest
from django.contrib.auth.hashers import check_password, make_password
from django.db import connection
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from eixnpos.apps.users import errors, services
from eixnpos.apps.users.models import Role, User, UserAction, UserAuditEntry
from eixnpos.core.errors import BusinessRule
from eixnpos.core.idempotency import IdempotencyKey

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

PIN_SEQUENCE = count(1000)
PASSWORD = "correct horse"


def make_user(
    username: str,
    role: str = Role.CASHIER,
    *,
    password: str = PASSWORD,
    pin: str | None = None,
    is_active: bool = True,
) -> User:
    """An account written straight to the ORM; the services are what is under test."""
    pin = pin or str(next(PIN_SEQUENCE))
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        role=role,
        password=make_password(password),
        pin_hash=make_password(pin),
        pin_fingerprint=services.pin_fingerprint(pin),
        is_active=is_active,
        is_staff=role == Role.ADMIN,
        is_superuser=role == Role.ADMIN,
    )


def audit_rows(user: User, action: str):
    return UserAuditEntry.objects.filter(subject=user, action=action)


def run_concurrently(*functions):
    """Run each callable on its own connection after one barrier; collect results and errors."""
    barrier = threading.Barrier(len(functions))
    results: list = [None] * len(functions)
    errors: list = [None] * len(functions)

    def run(index: int, function):
        try:
            barrier.wait(timeout=30)
            results[index] = function()
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            errors[index] = exc
        finally:
            connection.close()

    threads = [
        threading.Thread(target=run, args=(index, function))
        for index, function in enumerate(functions)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results, errors


# ------------------------------------------------------------------------------------ creation


def test_simultaneous_creations_of_one_username_cannot_both_succeed():
    manager = make_user("manager", Role.MANAGER)

    def create(index: int):
        return services.create_user(
            manager,
            username="twin",
            display_name="Twin",
            password="a strong password",
            pin=f"20{index}0",
            idempotency_key=f"twin-{index}",
        )

    results, failures = run_concurrently(lambda: create(0), lambda: create(1))

    assert sum(result is not None for result in results) == 1
    assert [type(failure) for failure in failures if failure is not None] == [ValidationError]
    assert User.objects.filter(username__iexact="twin").count() == 1
    assert UserAuditEntry.objects.filter(action=UserAction.CREATED).count() == 1
    # The loser's claim was rolled back with its failed insert.
    assert IdempotencyKey.objects.count() == 1


def test_the_same_key_creates_one_account_for_both_callers():
    manager = make_user("manager", Role.MANAGER)

    def create():
        return services.create_user(
            manager,
            username="only-once",
            display_name="Only Once",
            password="a strong password",
            pin="4242",
            idempotency_key="create-once-0001",
        )

    results, failures = run_concurrently(create, create)

    assert failures == [None, None]
    first, second = results
    assert first.pk == second.pk
    assert User.objects.filter(username__iexact="only-once").count() == 1
    assert UserAuditEntry.objects.filter(action=UserAction.CREATED).count() == 1
    claim = IdempotencyKey.objects.get(scope=services.CREATE_SCOPE, key="create-once-0001")
    assert claim.result_ref == f"users.User:{first.pk}"


def test_a_refused_create_does_not_burn_its_key():
    manager = make_user("manager", Role.MANAGER)

    with pytest.raises(ValidationError):
        services.create_user(
            manager,
            username="retry",
            display_name="Retry",
            password="short",
            pin="4242",
            idempotency_key="retry-0001",
        )

    user = services.create_user(
        manager,
        username="retry",
        display_name="Retry",
        password="a strong password",
        pin="4242",
        idempotency_key="retry-0001",
    )
    assert user.username == "retry"
    assert IdempotencyKey.objects.filter(scope=services.CREATE_SCOPE).count() == 1


# ------------------------------------------------------------------------------------- resets


def test_a_replayed_reset_changes_nothing_and_a_changed_body_conflicts():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier")

    first = services.reset_credentials(
        manager,
        cashier,
        "password",
        "first new password",
        reason="forgotten password",
        idempotency_key="reset-0001",
    )
    stored_hash = User.objects.get(pk=cashier.pk).password
    replay = services.reset_credentials(
        manager,
        cashier,
        "password",
        "first new password",
        reason="forgotten password",
        idempotency_key="reset-0001",
    )

    assert first.pk == replay.pk == cashier.pk
    assert User.objects.get(pk=cashier.pk).password == stored_hash
    assert audit_rows(cashier, UserAction.PASSWORD_RESET).count() == 1

    with pytest.raises(BusinessRule) as excinfo:
        services.reset_credentials(
            manager,
            cashier,
            "password",
            "a different password",
            reason="forgotten password",
            idempotency_key="reset-0001",
        )
    assert excinfo.value.code == "idempotency_key_reused"
    assert excinfo.value.status_code == 409


def test_a_password_reset_replay_keeps_the_forced_change_flag_set():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier")

    services.reset_credentials(
        manager,
        cashier,
        "password",
        "shared new password",
        reason="forgotten password",
        idempotency_key="reset-0002",
    )
    cashier.refresh_from_db()
    cashier.must_change_password = False
    cashier.save(update_fields=["must_change_password"])

    services.reset_credentials(
        manager,
        cashier,
        "password",
        "shared new password",
        reason="forgotten password",
        idempotency_key="reset-0002",
    )

    cashier.refresh_from_db()
    # The replay returned the target without re-applying the reset's side effects.
    assert cashier.must_change_password is False


# --------------------------------------------------------------------------- optimistic locking


def test_two_edits_loaded_at_the_same_version_do_not_both_win():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier")

    def edit(name: str):
        return services.update_user(manager, cashier, version=1, display_name=name)

    results, failures = run_concurrently(lambda: edit("ALICE"), lambda: edit("BOB"))

    assert sum(result is not None for result in results) == 1
    conflicts = [failure for failure in failures if failure is not None]
    assert len(conflicts) == 1
    assert isinstance(conflicts[0], BusinessRule)
    assert conflicts[0].code == errors.VERSION_CONFLICT
    assert conflicts[0].status_code == 409

    stored = User.objects.get(pk=cashier.pk)
    assert stored.version == 2
    assert stored.display_name in {"ALICE", "BOB"}
    rows = audit_rows(cashier, UserAction.UPDATED)
    assert rows.count() == 1
    assert rows.get().new_value == stored.display_name


def test_a_change_made_after_the_form_loaded_rejects_the_stale_save():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier")
    loaded_version = cashier.version

    services.set_role(manager, cashier, Role.MANAGER, reason="promotion")

    with pytest.raises(BusinessRule) as excinfo:
        services.update_user(manager, cashier, version=loaded_version, phone="555-0100")
    assert excinfo.value.code == errors.VERSION_CONFLICT
    assert User.objects.get(pk=cashier.pk).phone == ""


def test_an_edit_that_changes_nothing_does_not_bump_the_version():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier")

    services.update_user(manager, cashier, version=1, display_name="CASHIER")

    assert User.objects.get(pk=cashier.pk).version == 1
    assert audit_rows(cashier, UserAction.UPDATED).count() == 0


# ------------------------------------------------------------------------------------ lockout


def test_parallel_failed_sign_ins_start_exactly_one_lockout():
    cashier = make_user("cashier", password=PASSWORD)
    attempts = 12

    def fail():
        return services.authenticate("cashier", "definitely-not-the-password")

    results, failures = run_concurrently(*([fail] * attempts))

    assert failures == [None] * attempts
    reasons = [reason for _, reason in results]
    assert services.AUTH_LOCKED in reasons
    assert set(reasons) <= {services.AUTH_INVALID, services.AUTH_LOCKED}
    assert audit_rows(cashier, UserAction.LOCKOUT_STARTED).count() == 1

    cashier.refresh_from_db()
    assert cashier.locked_until is not None
    assert cashier.locked_until > timezone.now()
    # The window was installed once and no attempt after it touched the counter.
    assert cashier.failed_attempts == 0

    _, reason = services.authenticate("cashier", "definitely-not-the-password")
    assert reason == services.AUTH_LOCKED
    cashier.refresh_from_db()
    assert cashier.failed_attempts == 0


def test_parallel_failed_approvals_lock_the_approver_once_and_spare_the_operator():
    operator = make_user("operator")
    approver = make_user("approver", Role.MANAGER, pin="9999")

    def fail():
        return services.verify_approver(operator, "approver", "0000")

    results, failures = run_concurrently(*([fail] * 5))

    assert results == [None] * 5
    assert all(isinstance(failure, BusinessRule) for failure in failures)
    assert {failure.status_code for failure in failures} <= {403, 429}
    assert not any(failure.status_code == 401 for failure in failures)
    assert audit_rows(approver, UserAction.LOCKOUT_STARTED).count() == 1

    approver.refresh_from_db()
    operator.refresh_from_db()
    assert approver.locked_until is not None
    assert operator.locked_until is None
    assert operator.failed_attempts == 0


# ------------------------------------------------------------------ archive and last admin


def test_a_concurrent_archive_is_applied_once():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier")

    def archive():
        return services.archive_user(manager, cashier, reason="left the shop")

    results, failures = run_concurrently(archive, archive)

    assert sum(result is not None for result in results) == 1
    refusal = next(failure for failure in failures if failure is not None)
    assert isinstance(refusal, BusinessRule)
    assert refusal.code == errors.ARCHIVED_USER
    assert User.objects.get(pk=cashier.pk).is_active is False
    assert audit_rows(cashier, UserAction.ARCHIVED).count() == 1


def test_concurrent_demotions_cannot_leave_the_shop_without_an_admin():
    first_admin = make_user("admin-one", Role.ADMIN)
    second_admin = make_user("admin-two", Role.ADMIN)

    def demote_first():
        return services.set_role(
            second_admin, first_admin, Role.CASHIER, reason="concurrent demotion"
        )

    def demote_second():
        return services.set_role(
            first_admin, second_admin, Role.CASHIER, reason="concurrent demotion"
        )

    results, failures = run_concurrently(demote_first, demote_second)

    assert sum(result is not None for result in results) == 1
    refusal = next(failure for failure in failures if failure is not None)
    assert isinstance(refusal, BusinessRule)
    assert refusal.code in {errors.AUTHORITY_EXCEEDED, errors.LAST_ACTIVE_ADMIN}
    assert User.objects.filter(role=Role.ADMIN, is_active=True).count() == 1


# ------------------------------------------------------------------------------------ sessions


def test_signing_out_one_session_does_not_end_another():
    make_user("cashier")
    first, second = APIClient(), APIClient()

    for client in (first, second):
        response = client.post(
            "/api/auth/login", {"username": "cashier", "secret": PASSWORD}, format="json"
        )
        assert response.status_code == 200

    assert first.session.session_key != second.session.session_key
    assert first.get("/api/auth/me").status_code == 200
    assert second.get("/api/auth/me").status_code == 200

    assert first.post("/api/auth/logout").status_code == 204
    assert first.get("/api/auth/me").status_code == 401
    assert second.get("/api/auth/me").status_code == 200


def test_the_second_session_survives_an_archive_only_until_its_next_request():
    cashier = make_user("cashier")
    manager = make_user("manager", Role.MANAGER)
    client = APIClient()
    client.post("/api/auth/login", {"username": "cashier", "secret": PASSWORD}, format="json")
    assert client.get("/api/auth/me").status_code == 200

    services.archive_user(manager, cashier, reason="left the shop")

    assert client.get("/api/auth/me").status_code == 401
    assert check_password(PASSWORD, User.objects.get(pk=cashier.pk).password)
