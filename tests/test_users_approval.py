"""Supervisor approval: eligibility, re-authentication and its trail (PRD §4, users.md §4/§7).

The approval modal itself is Sales' screen. This app owns the half Sales calls: who may approve,
how the approver proves it without ending the operator's session, and what the attempt leaves in
the trail. The rows here are the PRD's own: an approver is an active manager or admin who is a
different account from the actor (§4.2); the modal takes a PIN, never a password, and an admin
PIN works here and nowhere else (§4.3, ADR 0003); a failure is charged to the approver's single
lockout counter (§3.3, §4.6); success leaves the operator signed in and the approver is never
signed in (§4.3); every attempt is an auth event (§4.6, §7).

Two choices worth stating because they are visible in the wire shape:

- No refusal is a `401`. The operator is signed in and the modal error is inline; frontend.md §4
  sends any `401` back to `/login`, so a wrong PIN answers `403 approver_ineligible` and a lock
  answers `429 locked`, exactly like a sign-in lockout.
- The immutable `Approval` row (§4.4) is Sales' table (spec README §2), so it is not written here.
  `verify_approver` returns the approver for the caller to stamp into that row inside its own
  transaction; this module owns the eligibility and re-authentication half of the contract.
"""

from datetime import timedelta
from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from django.contrib.sessions.models import Session
from django.test import Client
from django.utils import timezone
from rest_framework import status

from eixnpos.apps.users import errors, services
from eixnpos.apps.users.models import Role, User, UserAction, UserAuditEntry
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

PIN_SEQUENCE = count(1000)
PASSWORD = "correct horse"
CLIENT_IP = "203.0.113.9"


def make_user(
    username: str,
    role: str = Role.CASHIER,
    *,
    password: str = PASSWORD,
    pin: str | None = None,
    is_active: bool = True,
) -> User:
    """An account written straight to the ORM; the service is what is under test."""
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


def audit_rows(user: User, action: str | None = None):
    rows = UserAuditEntry.objects.filter(subject=user)
    return rows.filter(action=action) if action else rows


def refusal(*args, **kwargs) -> BusinessRule:
    """Run `verify_approver` and return the refusal it raised."""
    with pytest.raises(BusinessRule) as caught:
        services.verify_approver(*args, **kwargs)
    return caught.value


# -------------------------------------------------------------------------------- the grant


def test_a_manager_pin_authorises_the_override_and_names_them_in_the_trail():
    cashier = make_user("cashier")
    manager = make_user("manager", Role.MANAGER, pin="1111")

    approver = services.verify_approver(cashier, "manager", "1111", client_ip=CLIENT_IP)

    assert approver.pk == manager.pk
    entry = audit_rows(cashier, UserAction.APPROVAL_GRANTED).get()
    assert (entry.actor_id, entry.subject_id) == (manager.pk, cashier.pk)
    assert entry.category == UserAuditEntry.Category.AUTH
    assert entry.client_ip == CLIENT_IP
    assert (entry.field, entry.old_value, entry.new_value, entry.reason) == (
        None,
        None,
        None,
        None,
    )


def test_usernames_match_case_insensitively():
    cashier = make_user("cashier")
    manager = make_user("manager", Role.MANAGER, pin="1111")

    assert services.verify_approver(cashier, "MaNaGeR", "1111").pk == manager.pk


def test_an_admin_pin_is_refused_at_sign_in_and_accepted_in_the_modal():
    """§7: the one place an admin PIN is verified is the approval modal (ADR 0003)."""
    cashier = make_user("cashier")
    admin = make_user("admin", Role.ADMIN, pin="0000")

    signed_out, reason = services.authenticate("admin", "0000")
    assert (signed_out.pk, reason) == (admin.pk, services.AUTH_INVALID)

    assert services.verify_approver(cashier, "admin", "0000").pk == admin.pk
    admin.refresh_from_db()
    assert admin.failed_attempts == 0


def test_an_approval_clears_a_partial_failure_count():
    cashier = make_user("cashier")
    manager = make_user("manager", Role.MANAGER, pin="1111")
    User.objects.filter(pk=manager.pk).update(failed_attempts=3)

    services.verify_approver(cashier, "manager", "1111")

    manager.refresh_from_db()
    assert (manager.failed_attempts, manager.locked_until) == (0, None)


# ------------------------------------------------------------------------------ eligibility


def test_a_cashier_cannot_approve():
    cashier = make_user("cashier")
    peer = make_user("peer", pin="2222")

    refused = refusal(cashier, "peer", "2222", client_ip=CLIENT_IP)

    assert (refused.code, refused.status_code) == (
        errors.APPROVER_INELIGIBLE,
        status.HTTP_403_FORBIDDEN,
    )
    assert refused.message == "Only an active manager or admin can approve."
    peer.refresh_from_db()
    assert peer.failed_attempts == 0, "an eligibility refusal is not a credential failure"
    entry = audit_rows(cashier, UserAction.APPROVAL_REJECTED).get()
    assert entry.actor_id == peer.pk


def test_an_archived_manager_cannot_approve():
    cashier = make_user("cashier")
    archived = make_user("old", Role.MANAGER, pin="3333", is_active=False)

    refused = refusal(cashier, "old", "3333", client_ip=CLIENT_IP)

    assert (refused.code, refused.status_code) == (
        errors.APPROVER_INELIGIBLE,
        status.HTTP_403_FORBIDDEN,
    )
    assert refused.message == "This account cannot approve — it is archived."
    assert audit_rows(cashier, UserAction.APPROVAL_REJECTED).get().actor_id == archived.pk


def test_a_user_cannot_approve_their_own_action():
    manager = make_user("manager", Role.MANAGER, pin="1111")

    refused = refusal(manager, "manager", "1111", client_ip=CLIENT_IP)

    assert (refused.code, refused.status_code) == (
        errors.APPROVER_INELIGIBLE,
        status.HTTP_403_FORBIDDEN,
    )
    assert refused.message == "You cannot approve your own action."
    manager.refresh_from_db()
    assert manager.failed_attempts == 0
    entry = audit_rows(manager, UserAction.APPROVAL_REJECTED).get()
    assert entry.actor_id == entry.subject_id == manager.pk


@pytest.mark.parametrize(
    ("username", "pin", "scenario"),
    [
        ("manager", "4444", "wrong pin"),
        ("nobody", "1111", "unknown username"),
        ("manager", "correct horse", "password instead of pin"),
        ("manager", "", "blank pin"),
        ("   ", "1111", "blank username"),
    ],
)
def test_the_modal_never_answers_401(username, pin, scenario):
    """frontend.md §4 sends any 401 back to /login; a failed approval must stay inline."""
    cashier = make_user("cashier")
    make_user("manager", Role.MANAGER, pin="1111")

    refused = refusal(cashier, username, pin, client_ip=CLIENT_IP)

    assert refused.status_code in {
        status.HTTP_403_FORBIDDEN,
        status.HTTP_429_TOO_MANY_REQUESTS,
    }, scenario
    assert refused.status_code != status.HTTP_401_UNAUTHORIZED, scenario


# -------------------------------------------------------------------------------- failures


def test_a_wrong_pin_is_charged_to_the_approver_and_audited_as_a_rejection():
    cashier = make_user("cashier")
    manager = make_user("manager", Role.MANAGER, pin="1111")

    refused = refusal(cashier, "manager", "9999", client_ip=CLIENT_IP)

    assert (refused.code, refused.status_code) == (
        errors.APPROVER_INELIGIBLE,
        status.HTTP_403_FORBIDDEN,
    )
    assert refused.message == "Username or PIN is incorrect."
    manager.refresh_from_db()
    cashier.refresh_from_db()
    assert manager.failed_attempts == 1
    assert cashier.failed_attempts == 0, "the operator who asked is not charged"

    entry = audit_rows(cashier, UserAction.APPROVAL_REJECTED).get()
    assert (entry.actor_id, entry.subject_id) == (manager.pk, cashier.pk)
    assert (entry.category, entry.client_ip) == (UserAuditEntry.Category.AUTH, CLIENT_IP)
    assert entry.reason is None


def test_an_unknown_username_leaves_no_row_because_there_is_no_account_to_name():
    cashier = make_user("cashier")

    refused = refusal(cashier, "nobody", "1111", client_ip=CLIENT_IP)

    assert refused.message == "Username or PIN is incorrect."
    assert UserAuditEntry.objects.count() == 0


def test_the_approver_lockout_is_the_same_counter_as_sign_in():
    """§3.3: one counter per account counts sign-in failures and modal PIN failures alike."""
    cashier = make_user("cashier")
    manager = make_user("manager", Role.MANAGER, pin="1111")

    for _ in range(4):
        assert refusal(cashier, "manager", "9999").status_code == status.HTTP_403_FORBIDDEN

    signed_out, reason = services.authenticate("manager", "not the password")

    assert (signed_out.pk, reason) == (manager.pk, services.AUTH_LOCKED)
    manager.refresh_from_db()
    assert manager.locked_until is not None


def test_five_wrong_pins_lock_the_approver_and_the_lock_belongs_to_them():
    cashier = make_user("cashier")
    manager = make_user("manager", Role.MANAGER, pin="1111")

    for _ in range(4):
        refusal(cashier, "manager", "9999", client_ip=CLIENT_IP)

    locked = refusal(cashier, "manager", "9999", client_ip=CLIENT_IP)

    assert (locked.code, locked.status_code) == (errors.LOCKED, status.HTTP_429_TOO_MANY_REQUESTS)
    assert locked.message == "This account is locked. Try again in 10 minutes."

    manager.refresh_from_db()
    assert manager.failed_attempts == 0
    remaining = manager.locked_until - timezone.now()
    assert timedelta(minutes=9, seconds=30) < remaining <= timedelta(minutes=10)

    start = audit_rows(manager, UserAction.LOCKOUT_STARTED).get()
    assert (start.actor_id, start.subject_id) == (manager.pk, manager.pk)
    assert start.client_ip == CLIENT_IP
    assert audit_rows(cashier, UserAction.APPROVAL_REJECTED).count() == 4
    assert audit_rows(manager, UserAction.APPROVAL_REJECTED).count() == 0


def test_a_locked_approver_cannot_approve_and_the_attempt_is_not_counted():
    cashier = make_user("cashier")
    manager = make_user("manager", Role.MANAGER, pin="1111")
    User.objects.filter(pk=manager.pk).update(locked_until=timezone.now() + timedelta(minutes=5))

    refused = refusal(cashier, "manager", "1111", client_ip=CLIENT_IP)

    assert (refused.code, refused.status_code) == (errors.LOCKED, status.HTTP_429_TOO_MANY_REQUESTS)
    assert refused.message == "This account is locked. Try again in 5 minutes."
    manager.refresh_from_db()
    assert manager.failed_attempts == 0
    assert not UserAuditEntry.objects.exists()


def test_an_expired_lock_clears_itself_and_is_audited_before_the_next_attempt():
    cashier = make_user("cashier")
    manager = make_user("manager", Role.MANAGER, pin="1111")
    User.objects.filter(pk=manager.pk).update(
        locked_until=timezone.now() - timedelta(minutes=1), failed_attempts=2
    )

    approver = services.verify_approver(cashier, "manager", "1111", client_ip=CLIENT_IP)

    assert approver.pk == manager.pk
    cleared = audit_rows(manager, UserAction.LOCKOUT_CLEARED).get()
    assert (cleared.actor_id, cleared.subject_id) == (manager.pk, manager.pk)
    manager.refresh_from_db()
    assert (manager.failed_attempts, manager.locked_until) == (0, None)


def test_a_failed_approval_writes_no_master_change_row():
    """§7: an approval attempt is an auth event; it never edits the account."""
    cashier = make_user("cashier")
    make_user("manager", Role.MANAGER, pin="1111")

    refusal(cashier, "manager", "9999", client_ip=CLIENT_IP)
    refusal(cashier, "nobody", "1111", client_ip=CLIENT_IP)

    assert not UserAuditEntry.objects.filter(category=UserAuditEntry.Category.MASTER).exists()


# -------------------------------------------------------------------------------- sessions


def test_approving_does_not_create_end_or_change_the_operators_session():
    cashier = make_user("cashier")
    make_user("manager", Role.MANAGER, pin="1111")
    client = Client()
    client.force_login(cashier)
    before = Session.objects.get(session_key=client.session.session_key)

    services.verify_approver(cashier, "manager", "1111", client_ip=CLIENT_IP)

    assert Session.objects.count() == 1, "the approver never gets a session of their own"
    after = Session.objects.get(session_key=before.session_key)
    assert after.get_decoded() == before.get_decoded()


def test_a_failed_approval_leaves_the_operator_signed_in():
    cashier = make_user("cashier")
    make_user("manager", Role.MANAGER, pin="1111")
    client = Client()
    client.force_login(cashier)
    before = Session.objects.get(session_key=client.session.session_key)

    refusal(cashier, "manager", "9999", client_ip=CLIENT_IP)

    after = Session.objects.get(session_key=before.session_key)
    assert after.get_decoded() == before.get_decoded()
    assert client.get("/api/auth/me").status_code == 200
