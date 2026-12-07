"""Field and state validation for the users app (PRD users.md §8).

The PRD lists representative validations; each one has a test here. Field rules must
answer with a 400 field error the form can place, while state rules must answer with the
domain code the UI branches on — a taken PIN is 409 `pin_in_use`, a manager reaching an
admin is 403 `authority_exceeded`, the last admin is 409 `last_active_admin`.
"""

import hashlib

import pytest
from django.db import transaction
from rest_framework.exceptions import ValidationError

from eixnpos.apps.users import errors, validation
from eixnpos.apps.users.models import Role, User

pytestmark = pytest.mark.django_db


def fingerprint(seed: str) -> str:
    """A deterministic 64-char stand-in for HMAC-SHA256(SECRET_KEY, pin)."""
    return hashlib.sha256(seed.encode()).hexdigest()


def make_user(
    username="cashier",
    *,
    role=Role.CASHIER,
    is_active=True,
    pin=None,
    display_name=None,
):
    return User.objects.create(
        username=username,
        display_name=display_name or username.upper(),
        role=role,
        is_active=is_active,
        pin_hash="not-a-real-hash",
        pin_fingerprint=fingerprint(username) if pin is None else pin,
    )


def field_error(field: str):
    """A context manager asserting a DRF ValidationError naming ``field``."""
    return pytest.raises(ValidationError, match=field)


# --- username ---------------------------------------------------------------


@pytest.mark.parametrize("value", ["mac", "admin", "Admin", "worker_1", "a" * 150])
def test_a_valid_username_is_kept_exactly_as_typed(value):
    assert validation.clean_username(value) == value


@pytest.mark.parametrize(
    "value",
    [None, "", "ab", "a" * 151, "has space", "tab\tname", " leading", "trailing ", "two\nlines"],
)
def test_usernames_are_required_and_cannot_contain_whitespace(value):
    with field_error("username"):
        validation.clean_username(value)


def test_a_username_is_unique_case_insensitively_and_reserved_after_archiving():
    holder = make_user("admin", role=Role.ADMIN)
    make_user("old", is_active=False)

    for taken in ["admin", "Admin", "ADMIN", "old", "OLD"]:
        with field_error("username"):
            validation.assert_username_available(taken)

    # The account keeping its own username is not a collision.
    validation.assert_username_available(holder.username, exclude_pk=holder.pk)
    validation.assert_username_available("someone-new")


def test_a_username_is_immutable_after_creation():
    user = make_user("admin", role=Role.ADMIN)

    validation.assert_username_unmodified(user, None)
    validation.assert_username_unmodified(user, "admin")

    for submitted in ["Admin", "administrator"]:
        with field_error("username"):
            validation.assert_username_unmodified(user, submitted)


# --- display name, email, phone --------------------------------------------


def test_display_name_is_trimmed_and_uppercased():
    assert validation.clean_display_name("  ada lovelace ") == "ADA LOVELACE"


@pytest.mark.parametrize("value", [None, "", "   ", "\t\n", "a" * 151])
def test_display_name_is_required_and_bounded(value):
    with field_error("display_name"):
        validation.clean_display_name(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, ""), ("", ""), ("   ", ""), ("Foo@Example.COM", "Foo@Example.COM")],
)
def test_email_is_optional_and_case_preserving(value, expected):
    assert validation.clean_email(value) == expected


@pytest.mark.parametrize("value", ["not-an-email", "two@@example.com", "a@", "@b.com"])
def test_a_present_email_must_be_valid(value):
    with field_error("email"):
        validation.clean_email(value)


def test_phone_is_optional_free_text_bounded_by_the_column():
    assert validation.clean_phone(None) == ""
    assert validation.clean_phone(" 0400 000 000 ") == "0400 000 000"

    with field_error("phone"):
        validation.clean_phone("9" * 51)


# --- role -------------------------------------------------------------------


@pytest.mark.parametrize("value", Role.values)
def test_every_spec_role_is_accepted(value):
    assert validation.clean_role(value) == value


@pytest.mark.parametrize("value", [None, "", "admin", "OWNER", "MANAGER "])
def test_a_role_must_be_one_of_the_three_exact_values(value):
    with field_error("role"):
        validation.clean_role(value)


# --- PIN --------------------------------------------------------------------


@pytest.mark.parametrize("value", ["0000", "1234", "123456", "999999"])
def test_a_pin_is_four_to_six_ascii_digits(value):
    assert validation.clean_pin(value) == value


@pytest.mark.parametrize(
    "value",
    ["123", "1234567", "12a4", "12 34", " 1234", "1234 ", "١٢٣٤", 1234, "", None],
)
def test_malformed_pins_are_rejected(value):
    with field_error("pin"):
        validation.clean_pin(value)


def test_a_pin_collides_only_with_active_accounts():
    active = make_user("active-one", pin=fingerprint("shared"))
    archived = make_user("archived-one", is_active=False, pin=fingerprint("old"))
    co_holder = make_user("co-holder", pin=fingerprint("other"))

    with pytest.raises(errors.BusinessRule) as excinfo:
        validation.assert_pin_available(fingerprint("shared"))
    assert excinfo.value.code == errors.PIN_IN_USE
    assert excinfo.value.status_code == 409

    # Keeping your own PIN is not a collision; an archived account releases its PIN.
    validation.assert_pin_available(fingerprint("shared"), exclude_pk=active.pk)
    validation.assert_pin_available(fingerprint("old"))
    # A stored fingerprint that belongs to someone else is a collision.
    with pytest.raises(errors.BusinessRule):
        validation.assert_pin_available(fingerprint("other"), exclude_pk=archived.pk)
    assert co_holder.pk != active.pk


# --- password ---------------------------------------------------------------


def test_the_password_policy_is_minimum_length_username_and_previous():
    assert validation.clean_password("longenough") == "longenough"

    with field_error("password"):
        validation.clean_password("short")
    with field_error("password"):
        validation.clean_password("")
    with field_error("password"):
        validation.clean_password(None)
    with field_error("password"):
        validation.clean_password("ADMIN", username="admin")
    with field_error("password"):
        validation.clean_password("same-as-old", previous="same-as-old")
    # The same rule answers on the change-password field without duplicating itself.
    with field_error("new"):
        validation.clean_password("short", field="new")


def test_a_password_may_contain_spaces_and_match_the_previous_case_differently():
    assert validation.clean_password(" pass phrase ") == " pass phrase "
    assert validation.clean_password("Same-As-Old", previous="same-as-old") == "Same-As-Old"


# --- reason -----------------------------------------------------------------


def test_a_reason_is_trimmed_and_bounded():
    assert validation.clean_reason("  operator request ") == "operator request"
    assert validation.clean_reason("", required=False) == ""

    with field_error("reason"):
        validation.clean_reason("")
    with field_error("reason"):
        validation.clean_reason("   ")
    with field_error("reason"):
        validation.clean_reason("x" * 501)


# --- self-service guardrails ------------------------------------------------


def test_nobody_may_change_their_own_role_or_archive_themselves():
    actor = make_user("boss", role=Role.ADMIN)
    other = make_user("someone", role=Role.MANAGER)

    with pytest.raises(errors.BusinessRule) as excinfo:
        validation.assert_not_self_role_change(actor, actor)
    assert (excinfo.value.code, excinfo.value.status_code) == (
        errors.SELF_ACTION_FORBIDDEN,
        403,
    )

    with pytest.raises(errors.BusinessRule) as excinfo:
        validation.assert_not_self_archive(actor, actor)
    assert excinfo.value.code == errors.SELF_ACTION_FORBIDDEN

    validation.assert_not_self_role_change(actor, other)
    validation.assert_not_self_archive(actor, other)


# --- manager authority ------------------------------------------------------


def test_a_manager_reaches_cashier_and_manager_accounts_but_never_an_admin():
    manager = make_user("manager", role=Role.MANAGER)
    cashier = make_user("cashier", role=Role.CASHIER)
    peer = make_user("peer", role=Role.MANAGER)
    admin = make_user("admin", role=Role.ADMIN)

    validation.assert_can_manage_account(manager, cashier)
    validation.assert_can_manage_account(manager, peer)

    with pytest.raises(errors.BusinessRule) as excinfo:
        validation.assert_can_manage_account(manager, admin)
    assert (excinfo.value.code, excinfo.value.status_code) == (
        errors.AUTHORITY_EXCEEDED,
        403,
    )

    # An admin manages every account, including another admin.
    validation.assert_can_manage_account(admin, admin)
    # A cashier manages nobody.
    with pytest.raises(errors.BusinessRule):
        validation.assert_can_manage_account(cashier, cashier)


def test_only_an_admin_can_grant_the_admin_role():
    manager = make_user("manager", role=Role.MANAGER)
    admin = make_user("admin", role=Role.ADMIN)
    cashier = make_user("cashier", role=Role.CASHIER)

    validation.assert_can_assign_role(manager, Role.CASHIER)
    validation.assert_can_assign_role(manager, Role.MANAGER)
    validation.assert_can_assign_role(admin, Role.ADMIN)

    with pytest.raises(errors.BusinessRule) as excinfo:
        validation.assert_can_assign_role(manager, Role.ADMIN)
    assert excinfo.value.code == errors.AUTHORITY_EXCEEDED
    with pytest.raises(errors.BusinessRule):
        validation.assert_can_assign_role(cashier, Role.CASHIER)


# --- archived accounts ------------------------------------------------------


def test_an_archived_account_is_read_only():
    archived = make_user("gone", is_active=False)
    validation.assert_active(make_user("here"))

    with pytest.raises(errors.BusinessRule) as excinfo:
        validation.assert_active(archived)
    assert (excinfo.value.code, excinfo.value.status_code) == (errors.ARCHIVED_USER, 409)


# --- the last active admin --------------------------------------------------


def test_the_only_active_admin_cannot_be_demoted_or_archived():
    admin = make_user("admin", role=Role.ADMIN)

    with transaction.atomic(), pytest.raises(errors.BusinessRule) as excinfo:
        validation.assert_not_last_active_admin(admin, new_role=Role.MANAGER)
    assert (excinfo.value.code, excinfo.value.status_code) == (errors.LAST_ACTIVE_ADMIN, 409)

    with transaction.atomic(), pytest.raises(errors.BusinessRule):
        validation.assert_not_last_active_admin(admin, new_role=None)

    # Keeping the admin role is never a last-admin removal.
    with transaction.atomic():
        validation.assert_not_last_active_admin(admin, new_role=Role.ADMIN)


def test_a_second_active_admin_makes_a_demotion_allowed():
    admin = make_user("admin", role=Role.ADMIN)
    make_user("second", role=Role.ADMIN)

    with transaction.atomic():
        validation.assert_not_last_active_admin(admin, new_role=Role.MANAGER)


def test_an_archived_admin_does_not_count_towards_the_last_admin_check():
    admin = make_user("admin", role=Role.ADMIN)
    make_user("former", role=Role.ADMIN, is_active=False)

    with transaction.atomic(), pytest.raises(errors.BusinessRule):
        validation.assert_not_last_active_admin(admin, new_role=Role.MANAGER)


def test_a_non_admin_target_is_never_the_last_admin():
    cashier = make_user("cashier", role=Role.CASHIER)

    with transaction.atomic():
        validation.assert_not_last_active_admin(cashier, new_role=Role.MANAGER)


# --- supervisor approval eligibility ---------------------------------------


def test_an_approver_must_be_an_active_manager_or_admin_other_than_the_actor():
    actor = make_user("actor", role=Role.CASHIER)
    manager = make_user("manager", role=Role.MANAGER)
    admin = make_user("admin", role=Role.ADMIN)
    peer_cashier = make_user("peer", role=Role.CASHIER)
    archived_manager = make_user("retired", role=Role.MANAGER, is_active=False)

    validation.assert_approver_eligible(actor, manager)
    validation.assert_approver_eligible(actor, admin)

    with pytest.raises(errors.BusinessRule) as excinfo:
        validation.assert_approver_eligible(actor, actor)
    assert (excinfo.value.code, excinfo.value.status_code) == (
        errors.APPROVER_INELIGIBLE,
        403,
    )

    with pytest.raises(errors.BusinessRule):
        validation.assert_approver_eligible(actor, peer_cashier)
    with pytest.raises(errors.BusinessRule):
        validation.assert_approver_eligible(actor, archived_manager)
