"""The staff screens' API contract (PRD §5, users.md §4): list, detail, edits and actions.

The PRD's staff sections are written as screens, and this is the server half of each one: the
list's search, filters, sort and paging; the detail's identity, credential *state* (never a
value) and lockout state; the five dangerous actions behind Manager/Admin authority; and the
permission-gated audit trail. Each test names the row of the PRD it proves, so a screen that
stops being able to render a column fails here rather than in a browser.

Requests go through the real middleware and URL stack: a cashier's direct URL is a 403 from
`require_role`, not an empty list, and an archived account's live session is dead on the next
request. `force_login` is used instead of the sign-in endpoint where the sign-in event itself
is not the subject, so a trail assertion is not polluted by rows the fixture created.
"""

import math
from datetime import datetime, timedelta
from itertools import count

import pytest
from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone
from rest_framework.test import APIClient

from eixnpos.apps.users import services
from eixnpos.apps.users.models import Role, User, UserAction, UserAuditEntry

pytestmark = pytest.mark.django_db

PIN_SEQUENCE = count(1000)
PASSWORD = "correct horse"


def make_user(
    username: str,
    role: str = Role.CASHIER,
    *,
    display_name: str | None = None,
    email: str = "",
    phone: str = "",
    password: str = PASSWORD,
    pin: str | None = None,
    is_active: bool = True,
    must_change_password: bool = False,
    locked_until=None,
    last_sign_in=None,
) -> User:
    """An account written straight to the ORM; the request stack is what is under test."""
    pin = pin or str(next(PIN_SEQUENCE))
    return User.objects.create(
        username=username,
        display_name=display_name or username.upper(),
        email=email,
        phone=phone,
        role=role,
        password=make_password(password),
        pin_hash=make_password(pin),
        pin_fingerprint=services.pin_fingerprint(pin),
        is_active=is_active,
        must_change_password=must_change_password,
        locked_until=locked_until,
        last_sign_in=last_sign_in,
        is_staff=role == Role.ADMIN,
        is_superuser=role == Role.ADMIN,
    )


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def detail_url(user: User) -> str:
    return f"/api/users/{user.pk}"


def audit_rows(user: User, action: str | None = None):
    rows = UserAuditEntry.objects.filter(subject=user)
    return rows.filter(action=action) if action else rows


def body(response):
    return response.json()


# ---------------------------------------------------------------------------------- staff list


def test_unauthenticated_staff_request_is_a_401():
    response = APIClient().get("/api/users")

    assert response.status_code == 401
    assert body(response)["error"]["code"] == "not_authenticated"


def test_cashier_cannot_reach_the_staff_list():
    cashier = make_user("cashier")

    response = signed_in(cashier).get("/api/users")

    assert response.status_code == 403
    assert body(response)["error"]["code"] == "permission_denied"


def test_default_list_is_the_active_accounts_sorted_by_display_name():
    make_user("zulu", display_name="ZULU")
    make_user("alpha", display_name="ALPHA")
    make_user("gone", display_name="AARON", is_active=False)
    manager = make_user("manager", Role.MANAGER)

    response = signed_in(manager).get("/api/users")

    assert response.status_code == 200
    page = body(response)
    assert page["count"] == 3  # the two cashiers plus the manager reading the list
    assert [row["display_name"] for row in page["results"]] == ["ALPHA", "MANAGER", "ZULU"]
    assert page["results"][0]["status"] == "ACTIVE"


def test_list_rows_never_carry_credential_or_lockout_state():
    make_user("cashier", locked_until=timezone.now() + timedelta(minutes=5))
    manager = make_user("manager", Role.MANAGER)

    row = body(signed_in(manager).get("/api/users"))["results"][0]

    assert set(row) == {
        "id",
        "display_name",
        "username",
        "role",
        "status",
        "email",
        "phone",
        "last_sign_in",
        "version",
    }
    assert "pin" not in row and "password" not in row and "lockout" not in row


def test_list_shows_contact_and_last_sign_in_columns():
    seen = timezone.now() - timedelta(hours=2)
    make_user("email-only", email="staff@example.com")
    make_user("phone-only", phone="555 0100")
    make_user("neither")
    make_user("seen", last_sign_in=seen)
    manager = make_user("manager", Role.MANAGER)

    rows = {row["username"]: row for row in body(signed_in(manager).get("/api/users"))["results"]}

    assert rows["email-only"]["email"] == "staff@example.com"
    assert rows["email-only"]["phone"] == ""
    assert rows["phone-only"]["email"] == ""
    assert rows["phone-only"]["phone"] == "555 0100"
    assert rows["neither"]["email"] == rows["neither"]["phone"] == ""
    assert rows["seen"]["last_sign_in"] is not None


def test_search_is_partial_and_case_insensitive_on_username_and_display_name():
    make_user("jo", display_name="JO SMITH")
    make_user("bob", display_name="ROBERT JONES")
    manager = make_user("manager", Role.MANAGER)
    api = signed_in(manager)

    by_display_name = body(api.get("/api/users", {"search": "smith"}))["results"]
    by_username = body(api.get("/api/users", {"search": "BO"}))["results"]

    assert [row["username"] for row in by_display_name] == ["jo"]
    assert [row["username"] for row in by_username] == ["bob"]


def test_role_and_status_filters_select_the_right_rows():
    cashier = make_user("cashier", Role.CASHIER)
    manager = make_user("manager", Role.MANAGER)
    gone = make_user("gone", Role.CASHIER, is_active=False)
    admin = make_user("admin", Role.ADMIN)
    api = signed_in(admin)

    managers = body(api.get("/api/users", {"role": "manager"}))["results"]
    archived = body(api.get("/api/users", {"status": "archived"}))["results"]
    everyone = body(api.get("/api/users", {"status": "all"}))["results"]

    assert [row["username"] for row in managers] == ["manager"]
    assert [row["id"] for row in archived] == [gone.pk]
    assert {row["username"] for row in everyone} == {"cashier", "manager", "gone", "admin"}
    assert {cashier.pk, manager.pk} <= {row["id"] for row in everyone}


def test_unknown_filter_values_are_field_errors():
    manager = make_user("manager", Role.MANAGER)
    api = signed_in(manager)

    bad_role = api.get("/api/users", {"role": "owner"})
    bad_status = api.get("/api/users", {"status": "deleted"})

    assert bad_role.status_code == 400
    assert body(bad_role)["error"]["code"] == "validation_error"
    assert "role" in body(bad_role)["error"]["fields"]
    assert bad_status.status_code == 400
    assert "status" in body(bad_status)["error"]["fields"]


def test_list_pages_at_25_rows_and_clamps_page_size():
    for index in range(30):
        make_user(f"staff{index:02d}", display_name=f"STAFF {index:02d}")
    manager = make_user("manager", Role.MANAGER)
    api = signed_in(manager)

    first = body(api.get("/api/users"))
    second = body(api.get("/api/users", {"page": 2}))
    capped = body(api.get("/api/users", {"page_size": 1000}))
    floored = body(api.get("/api/users", {"page_size": 0}))

    assert first["count"] == 31  # the manager himself is on the list
    assert first["page_size"] == 25
    assert len(first["results"]) == 25
    assert first["pages"] == math.ceil(31 / 25)
    assert len(second["results"]) == 6
    assert capped["page_size"] == 100
    assert floored["page_size"] == 1


def test_pagination_rejects_a_nonsense_page():
    manager = make_user("manager", Role.MANAGER)
    api = signed_in(manager)

    zero = api.get("/api/users", {"page": 0})
    not_a_number = api.get("/api/users", {"page": "next"})

    assert zero.status_code == 400
    assert body(zero)["error"]["fields"]["page"] == "Page must be 1 or greater."
    assert not_a_number.status_code == 400
    assert "page" in body(not_a_number)["error"]["fields"]


def test_manager_sees_admin_accounts_in_the_list_but_they_are_still_rows():
    admin = make_user("admin", Role.ADMIN, display_name="OWNER")
    manager = make_user("manager", Role.MANAGER)

    rows = body(signed_in(manager).get("/api/users"))["results"]

    assert next(row for row in rows if row["id"] == admin.pk)["role"] == Role.ADMIN


# ------------------------------------------------------------------------------- create account


def test_manager_creates_a_cashier_who_must_change_the_initial_password():
    manager = make_user("manager", Role.MANAGER)

    response = signed_in(manager).post(
        "/api/users",
        {
            "username": "new.cashier",
            "display_name": "new cashier",
            "role": Role.CASHIER,
            "email": "new@example.com",
            "phone": "555 0111",
            "password": "initial pass",
            "pin": "4242",
        },
        format="json",
    )

    assert response.status_code == 201
    created = body(response)
    assert created["username"] == "new.cashier"
    assert created["display_name"] == "NEW CASHIER"
    assert created["status"] == "ACTIVE"
    assert created["credentials"]["must_change_password"] is True
    assert "pin" not in created and "password" not in created

    stored = User.objects.get(username="new.cashier")
    assert stored.must_change_password is True
    assert check_password("initial pass", stored.password)
    entry = audit_rows(stored, UserAction.CREATED).get()
    assert entry.actor == manager


def test_manager_cannot_create_an_admin():
    manager = make_user("manager", Role.MANAGER)

    response = signed_in(manager).post(
        "/api/users",
        {
            "username": "wannabe",
            "display_name": "wannabe admin",
            "role": Role.ADMIN,
            "password": "initial pass",
            "pin": "4243",
        },
        format="json",
    )

    assert response.status_code == 403
    assert body(response)["error"]["code"] == "authority_exceeded"
    assert not User.objects.filter(username="wannabe").exists()


def test_create_answers_the_validator_wording_for_bad_fields():
    manager = make_user("manager", Role.MANAGER)
    api = signed_in(manager)

    bad_pin = api.post(
        "/api/users",
        {
            "username": "short-pin",
            "display_name": "SHORT PIN",
            "password": "initial pass",
            "pin": "12",
        },
        format="json",
    )
    taken = api.post(
        "/api/users",
        {
            "username": "manager",
            "display_name": "DUPLICATE",
            "password": "initial pass",
            "pin": "4244",
        },
        format="json",
    )

    assert bad_pin.status_code == 400
    assert body(bad_pin)["error"]["fields"]["pin"] == "A PIN must be 4 to 6 digits."
    assert taken.status_code == 400
    assert body(taken)["error"]["fields"]["username"] == "This username is already taken."


def test_create_refuses_a_pin_another_active_account_already_uses():
    manager = make_user("manager", Role.MANAGER, pin="5151")

    response = signed_in(manager).post(
        "/api/users",
        {
            "username": "second",
            "display_name": "SECOND",
            "password": "initial pass",
            "pin": "5151",
        },
        format="json",
    )

    assert response.status_code == 409
    assert body(response)["error"]["code"] == "pin_in_use"


def test_cashier_cannot_create_an_account():
    cashier = make_user("cashier")

    response = signed_in(cashier).post(
        "/api/users",
        {
            "username": "forbidden",
            "display_name": "FORBIDDEN",
            "password": "initial pass",
            "pin": "4343",
        },
        format="json",
    )

    assert response.status_code == 403


def test_create_is_idempotent_under_a_submission_key():
    manager = make_user("manager", Role.MANAGER)
    api = signed_in(manager)
    payload = {
        "username": "replayed",
        "display_name": "REPLAYED",
        "password": "initial pass",
        "pin": "4545",
    }

    first = api.post("/api/users", payload, format="json", HTTP_IDEMPOTENCY_KEY="create-1")
    second = api.post("/api/users", payload, format="json", HTTP_IDEMPOTENCY_KEY="create-1")

    assert first.status_code == second.status_code == 201
    assert body(first)["id"] == body(second)["id"]
    assert User.objects.filter(username="replayed").count() == 1
    assert audit_rows(User.objects.get(username="replayed"), UserAction.CREATED).count() == 1


def test_reusing_a_submission_key_with_a_different_body_is_a_409():
    manager = make_user("manager", Role.MANAGER)
    api = signed_in(manager)

    first = api.post(
        "/api/users",
        {
            "username": "first-body",
            "display_name": "FIRST",
            "password": "initial pass",
            "pin": "4646",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY="reused",
    )
    second = api.post(
        "/api/users",
        {
            "username": "second-body",
            "display_name": "SECOND",
            "password": "initial pass",
            "pin": "4747",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY="reused",
    )

    assert first.status_code == 201
    assert second.status_code == 409
    assert body(second)["error"]["code"] == "idempotency_key_reused"
    assert not User.objects.filter(username="second-body").exists()


# --------------------------------------------------------------------------------- user detail


def test_detail_reports_identity_and_credential_state_without_values():
    manager = make_user("manager", Role.MANAGER, display_name="THE MANAGER")
    target = make_user("cashier", pin="6161", must_change_password=False)
    api = signed_in(manager)

    assert (
        api.post(
            detail_url(target) + "/reset-password",
            {"value": "a reset password", "reason": "forgotten"},
            format="json",
        ).status_code
        == 200
    )
    assert (
        api.post(
            detail_url(target) + "/reset-pin",
            {"value": "7171", "reason": "forgotten"},
            format="json",
        ).status_code
        == 200
    )

    response = api.get(detail_url(target))

    assert response.status_code == 200
    card = body(response)
    assert card["username"] == "cashier"
    assert card["display_name"] == "CASHIER"
    assert card["created"] is not None
    assert card["updated"] is not None
    assert card["credentials"]["must_change_password"] is True
    assert card["credentials"]["password"]["set"] is True
    assert card["credentials"]["password"]["changed_by"]["id"] == manager.pk
    assert card["credentials"]["password"]["changed_by"]["self"] is False
    assert card["credentials"]["pin"]["changed_by"]["id"] == manager.pk
    assert card["credentials"]["password"]["changed_at"] is not None
    assert card["credentials"]["lockout"] == {
        "locked": False,
        "locked_until": None,
        "minutes_remaining": None,
    }


def test_detail_response_cannot_leak_a_password_or_pin():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier", password="plain text secret", pin="8080")
    api = signed_in(manager)

    card = api.get(detail_url(target)).content.decode()
    listing = api.get("/api/users").content.decode()

    assert "plain text secret" not in card
    assert "8080" not in card
    assert "pbkdf2" not in card
    assert "8080" not in listing


def test_detail_reports_a_live_lockout_with_minutes_remaining():
    manager = make_user("manager", Role.MANAGER)
    locked = make_user(
        "locked",
        locked_until=timezone.now() + timedelta(minutes=8, seconds=30),
    )

    lockout = body(signed_in(manager).get(detail_url(locked)))["credentials"]["lockout"]

    assert lockout["locked"] is True
    assert lockout["minutes_remaining"] == 9
    assert lockout["locked_until"] is not None


def test_unknown_account_is_the_api_404():
    manager = make_user("manager", Role.MANAGER)

    response = signed_in(manager).get("/api/users/999999")

    assert response.status_code == 404
    assert body(response)["error"]["code"] == "not_found"


def test_manager_can_open_an_admin_account_read_only():
    admin = make_user("admin", Role.ADMIN)
    manager = make_user("manager", Role.MANAGER)

    response = signed_in(manager).get(detail_url(admin))

    assert response.status_code == 200
    assert body(response)["role"] == Role.ADMIN


def test_updated_timestamp_comes_from_the_trail():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")
    api = signed_in(manager)
    before = body(api.get(detail_url(target)))["updated"]

    assert (
        api.patch(
            detail_url(target),
            {"display_name": "RENAMED", "version": target.version},
            format="json",
        ).status_code
        == 200
    )

    after = body(api.get(detail_url(target)))["updated"]
    assert datetime.fromisoformat(after.replace("Z", "+00:00")) >= datetime.fromisoformat(
        before.replace("Z", "+00:00")
    )
    assert audit_rows(target, UserAction.UPDATED).count() == 1


# ------------------------------------------------------------------------------- identity edit


def test_patch_updates_identity_and_audits_each_changed_field():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier", email="old@example.com")

    response = signed_in(manager).patch(
        detail_url(target),
        {
            "display_name": "new name",
            "email": "new@example.com",
            "phone": "555 0199",
            "version": target.version,
        },
        format="json",
    )

    assert response.status_code == 200
    card = body(response)
    assert card["display_name"] == "NEW NAME"
    assert card["email"] == "new@example.com"
    assert card["phone"] == "555 0199"
    assert card["version"] == target.version + 1

    target.refresh_from_db()
    assert target.display_name == "NEW NAME"
    entries = audit_rows(target, UserAction.UPDATED)
    assert {entry.field for entry in entries} == {"display_name", "email", "phone"}
    email_entry = entries.get(field="email")
    assert (email_entry.old_value, email_entry.new_value) == ("old@example.com", "new@example.com")


def test_patch_with_a_stale_version_is_a_409_and_changes_nothing():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")

    response = signed_in(manager).patch(
        detail_url(target),
        {"display_name": "TOO LATE", "version": target.version - 1},
        format="json",
    )

    assert response.status_code == 409
    assert body(response)["error"]["code"] == "version_conflict"
    target.refresh_from_db()
    assert target.display_name == "CASHIER"
    assert audit_rows(target).count() == 0


def test_patch_refuses_renaming_a_username():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")

    response = signed_in(manager).patch(
        detail_url(target),
        {"username": "renamed", "version": target.version},
        format="json",
    )

    assert response.status_code == 400
    assert body(response)["error"]["fields"]["username"] == "The username cannot be changed."


def test_patch_refuses_role_and_credentials_because_they_have_their_own_endpoints():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")

    response = signed_in(manager).patch(
        detail_url(target),
        {
            "role": Role.ADMIN,
            "password": "sneaky password",
            "pin": "9999",
            "version": target.version,
        },
        format="json",
    )

    assert response.status_code == 400
    fields = body(response)["error"]["fields"]
    assert set(fields) == {"role", "password", "pin"}
    target.refresh_from_db()
    assert target.role == Role.CASHIER


def test_patch_on_an_archived_account_is_read_only():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier", is_active=False)

    response = signed_in(manager).patch(
        detail_url(target),
        {"display_name": "NOPE", "version": target.version},
        format="json",
    )

    assert response.status_code == 409
    assert body(response)["error"]["code"] == "archived_user"


def test_manager_cannot_edit_an_admin_account():
    manager = make_user("manager", Role.MANAGER)
    admin = make_user("admin", Role.ADMIN)

    response = signed_in(manager).patch(
        detail_url(admin),
        {"display_name": "HACKED", "version": admin.version},
        format="json",
    )

    assert response.status_code == 403
    assert body(response)["error"]["code"] == "authority_exceeded"


def test_cashier_cannot_edit_anyone():
    cashier = make_user("cashier")
    other = make_user("other")

    response = signed_in(cashier).patch(
        detail_url(other),
        {"display_name": "NOPE", "version": other.version},
        format="json",
    )

    assert response.status_code == 403


# ---------------------------------------------------------------------------------- role change


def test_manager_promotes_a_cashier_with_a_reason():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")

    response = signed_in(manager).post(
        detail_url(target) + "/role",
        {"role": Role.MANAGER, "reason": "takes the evening shift"},
        format="json",
    )

    assert response.status_code == 200
    assert body(response)["role"] == Role.MANAGER
    target.refresh_from_db()
    assert target.role == Role.MANAGER
    assert target.is_staff is False and target.is_superuser is False
    entry = audit_rows(target, UserAction.ROLE_CHANGED).get()
    assert entry.reason == "takes the evening shift"
    assert (entry.old_value, entry.new_value) == (Role.CASHIER, Role.MANAGER)


def test_manager_cannot_grant_the_admin_role():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")

    response = signed_in(manager).post(
        detail_url(target) + "/role",
        {"role": Role.ADMIN, "reason": "promotion"},
        format="json",
    )

    assert response.status_code == 403
    assert body(response)["error"]["code"] == "authority_exceeded"


def test_role_change_requires_a_reason():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")

    response = signed_in(manager).post(
        detail_url(target) + "/role",
        {"role": Role.MANAGER},
        format="json",
    )

    assert response.status_code == 400
    assert body(response)["error"]["fields"]["reason"] == "A reason is required."


def test_nobody_changes_their_own_role():
    manager = make_user("manager", Role.MANAGER)

    response = signed_in(manager).post(
        detail_url(manager) + "/role",
        {"role": Role.CASHIER, "reason": "demote me"},
        format="json",
    )

    assert response.status_code == 403
    assert body(response)["error"]["code"] == "self_action_forbidden"


def test_the_last_active_admin_cannot_be_demoted():
    admin = make_user("admin", Role.ADMIN)

    response = signed_in(admin).post(
        detail_url(admin) + "/role",
        {"role": Role.MANAGER, "reason": "step down"},
        format="json",
    )

    assert response.status_code == 409
    assert body(response)["error"]["code"] == "last_active_admin"


def test_cashier_cannot_change_a_role():
    cashier = make_user("cashier")
    other = make_user("other")

    response = signed_in(cashier).post(
        detail_url(other) + "/role",
        {"role": Role.MANAGER, "reason": "nope"},
        format="json",
    )

    assert response.status_code == 403


# ------------------------------------------------------------------------------- archive/restore


def test_manager_archives_a_cashier_and_the_live_session_dies():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")
    target_client = signed_in(target)

    response = signed_in(manager).post(
        detail_url(target) + "/archive", {"reason": "left the shop"}, format="json"
    )

    assert response.status_code == 200
    assert body(response)["status"] == "ARCHIVED"
    target.refresh_from_db()
    assert target.is_active is False
    assert audit_rows(target, UserAction.ARCHIVED).get().reason == "left the shop"

    after = target_client.get("/api/auth/me")
    assert after.status_code == 401
    assert body(after)["error"]["code"] == "session_expired"


def test_archive_requires_a_reason_and_refuses_an_admin():
    manager = make_user("manager", Role.MANAGER)
    cashier = make_user("cashier")
    admin = make_user("admin", Role.ADMIN)
    api = signed_in(manager)

    no_reason = api.post(detail_url(cashier) + "/archive", {}, format="json")
    admin_target = api.post(
        detail_url(admin) + "/archive", {"reason": "not mine to touch"}, format="json"
    )

    assert no_reason.status_code == 400
    assert body(no_reason)["error"]["fields"]["reason"] == "A reason is required."
    assert admin_target.status_code == 403
    assert body(admin_target)["error"]["code"] == "authority_exceeded"


def test_nobody_archives_themselves():
    manager = make_user("manager", Role.MANAGER)

    response = signed_in(manager).post(
        detail_url(manager) + "/archive", {"reason": "bye"}, format="json"
    )

    assert response.status_code == 403
    assert body(response)["error"]["code"] == "self_action_forbidden"


def test_restore_reactivates_the_account_with_its_role_intact():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier", is_active=False)

    response = signed_in(manager).post(
        detail_url(target) + "/restore", {"reason": "returned"}, format="json"
    )

    assert response.status_code == 200
    assert body(response)["status"] == "ACTIVE"
    target.refresh_from_db()
    assert target.is_active is True
    assert target.role == Role.CASHIER
    assert audit_rows(target, UserAction.RESTORED).get().reason == "returned"


def test_restore_reports_a_pin_taken_while_the_account_was_archived():
    manager = make_user("manager", Role.MANAGER, pin="3001")
    target = make_user("archived", pin="3002", is_active=False)
    make_user("new-holder", pin="3002")

    response = signed_in(manager).post(
        detail_url(target) + "/restore", {"reason": "returned"}, format="json"
    )

    assert response.status_code == 409
    assert body(response)["error"]["code"] == "pin_in_use"
    target.refresh_from_db()
    assert target.is_active is False


# ------------------------------------------------------------------------------ credential resets


def test_password_reset_sets_the_flag_and_never_echoes_the_value():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")

    response = signed_in(manager).post(
        detail_url(target) + "/reset-password",
        {"value": "brand new password", "reason": "forgot it"},
        format="json",
    )

    assert response.status_code == 200
    assert b"brand new password" not in response.content
    assert body(response)["credentials"]["must_change_password"] is True
    target.refresh_from_db()
    assert check_password("brand new password", target.password)
    assert target.must_change_password is True
    assert audit_rows(target, UserAction.PASSWORD_RESET).get().reason == "forgot it"


def test_password_reset_requires_a_reason_and_refuses_the_previous_password():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")
    api = signed_in(manager)

    no_reason = api.post(
        detail_url(target) + "/reset-password", {"value": "brand new password"}, format="json"
    )
    repeated = api.post(
        detail_url(target) + "/reset-password",
        {"value": PASSWORD, "reason": "same as before"},
        format="json",
    )

    assert no_reason.status_code == 400
    assert body(no_reason)["error"]["fields"]["reason"] == "A reason is required."
    assert repeated.status_code == 400
    assert "password" in body(repeated)["error"]["fields"]


def test_pin_reset_changes_the_pin_without_echoing_it():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier", pin="1234")

    response = signed_in(manager).post(
        detail_url(target) + "/reset-pin",
        {"value": "9876", "reason": "pin forgotten"},
        format="json",
    )

    assert response.status_code == 200
    assert b"9876" not in response.content
    target.refresh_from_db()
    assert check_password("9876", target.pin_hash)
    assert audit_rows(target, UserAction.PIN_RESET).get().reason == "pin forgotten"
    assert services.authenticate("cashier", "9876")[1] == services.AUTH_OK


def test_password_reset_is_idempotent_under_a_submission_key():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")
    api = signed_in(manager)
    payload = {"value": "brand new password", "reason": "forgot it"}

    first = api.post(
        detail_url(target) + "/reset-password",
        payload,
        format="json",
        HTTP_IDEMPOTENCY_KEY="reset-1",
    )
    second = api.post(
        detail_url(target) + "/reset-password",
        payload,
        format="json",
        HTTP_IDEMPOTENCY_KEY="reset-1",
    )

    assert first.status_code == second.status_code == 200
    assert audit_rows(target, UserAction.PASSWORD_RESET).count() == 1
    target.refresh_from_db()
    assert check_password("brand new password", target.password)


def test_pin_reset_refuses_a_pin_another_active_account_holds():
    manager = make_user("manager", Role.MANAGER, pin="4100")
    target = make_user("cashier", pin="4200")

    response = signed_in(manager).post(
        detail_url(target) + "/reset-pin",
        {"value": "4100", "reason": "reuse"},
        format="json",
    )

    assert response.status_code == 409
    assert body(response)["error"]["code"] == "pin_in_use"


def test_manager_cannot_reset_an_admin_credential():
    manager = make_user("manager", Role.MANAGER)
    admin = make_user("admin", Role.ADMIN)

    response = signed_in(manager).post(
        detail_url(admin) + "/reset-password",
        {"value": "brand new password", "reason": "nope"},
        format="json",
    )

    assert response.status_code == 403
    assert body(response)["error"]["code"] == "authority_exceeded"


def test_staff_reset_of_your_own_credential_is_refused_here():
    manager = make_user("manager", Role.MANAGER)

    response = signed_in(manager).post(
        detail_url(manager) + "/reset-pin",
        {"value": "5555", "reason": "me"},
        format="json",
    )

    assert response.status_code == 403
    error = body(response)["error"]
    assert error["code"] == "self_action_forbidden"
    assert error["message"] == "Use My account to change your own password or PIN."


def test_credential_reset_on_an_archived_account_is_read_only():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier", is_active=False)

    response = signed_in(manager).post(
        detail_url(target) + "/reset-pin",
        {"value": "4444", "reason": "forgotten"},
        format="json",
    )

    assert response.status_code == 409
    assert body(response)["error"]["code"] == "archived_user"


# ----------------------------------------------------------------------------------- audit trail


def test_manager_reads_a_cashiers_trail_newest_first():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")
    api = signed_in(manager)
    api.patch(
        detail_url(target),
        {"display_name": "FIRST RENAME", "version": target.version},
        format="json",
    )
    api.patch(
        detail_url(target),
        {"display_name": "SECOND RENAME", "version": target.version + 1},
        format="json",
    )

    response = api.get(detail_url(target) + "/audit")

    assert response.status_code == 200
    page = body(response)
    assert set(page) == {"count", "page", "page_size", "pages", "results"}
    assert page["count"] == 2
    assert [row["new_value"] for row in page["results"]] == ["SECOND RENAME", "FIRST RENAME"]
    row = page["results"][0]
    assert row["actor"]["id"] == manager.pk
    assert row["category"] == UserAuditEntry.Category.MASTER
    assert row["field"] == "display_name"
    assert "pin" not in row and "password" not in row


def test_manager_cannot_read_an_admin_trail_but_an_admin_can():
    manager = make_user("manager", Role.MANAGER)
    admin = make_user("admin", Role.ADMIN)

    denied = signed_in(manager).get(detail_url(admin) + "/audit")
    allowed = signed_in(admin).get(detail_url(admin) + "/audit")

    assert denied.status_code == 403
    assert allowed.status_code == 200


def test_cashier_reads_no_audit_trail():
    cashier = make_user("cashier")
    other = make_user("other")

    response = signed_in(cashier).get(detail_url(other) + "/audit")

    assert response.status_code == 403


def test_audit_can_be_filtered_by_category():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")
    UserAuditEntry.record(
        target,
        UserAction.SIGN_IN_FAILED,
        target,
        category=UserAuditEntry.Category.AUTH,
        client_ip="127.0.0.1",
    )
    UserAuditEntry.record(
        manager,
        UserAction.UPDATED,
        target,
        changes={"phone": ("", "555")},
        category=UserAuditEntry.Category.MASTER,
    )
    api = signed_in(manager)

    auth_only = body(api.get(detail_url(target) + "/audit", {"category": "AUTH"}))
    master_only = body(api.get(detail_url(target) + "/audit", {"category": "master"}))
    invalid = api.get(detail_url(target) + "/audit", {"category": "security"})

    assert [row["action"] for row in auth_only["results"]] == [UserAction.SIGN_IN_FAILED]
    assert [row["action"] for row in master_only["results"]] == [UserAction.UPDATED]
    assert invalid.status_code == 400
    assert body(invalid)["error"]["fields"]["category"] == "Choose MASTER or AUTH."


def test_audit_can_be_filtered_by_an_inclusive_date_range():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")
    old = timezone.now() - timedelta(days=10)
    recent = timezone.now()
    UserAuditEntry(
        actor=manager,
        subject=target,
        action=UserAction.UPDATED,
        field="phone",
        old_value="",
        new_value="OLD",
        category=UserAuditEntry.Category.MASTER,
        at=old,
    ).save()
    UserAuditEntry(
        actor=manager,
        subject=target,
        action=UserAction.UPDATED,
        field="phone",
        old_value="OLD",
        new_value="NEW",
        category=UserAuditEntry.Category.MASTER,
        at=recent,
    ).save()
    today = timezone.localdate().isoformat()
    api = signed_in(manager)

    response = api.get(detail_url(target) + "/audit", {"date_from": today, "date_to": today})

    assert response.status_code == 200
    assert [row["new_value"] for row in body(response)["results"]] == ["NEW"]


def test_audit_rejects_a_malformed_date():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")

    response = signed_in(manager).get(detail_url(target) + "/audit", {"date_from": "yesterday"})

    assert response.status_code == 400
    assert body(response)["error"]["fields"]["date_from"] == "Enter a date as YYYY-MM-DD."


def test_audit_pages_at_25_rows():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier")
    for index in range(30):
        UserAuditEntry(
            actor=manager,
            subject=target,
            action=UserAction.UPDATED,
            field="phone",
            new_value=f"555 {index:04d}",
            category=UserAuditEntry.Category.MASTER,
        ).save()

    page = body(signed_in(manager).get(detail_url(target) + "/audit"))

    assert page["count"] == 30
    assert page["page_size"] == 25
    assert len(page["results"]) == 25


def test_an_archived_accounts_trail_is_still_readable():
    manager = make_user("manager", Role.MANAGER)
    target = make_user("cashier", is_active=False)
    UserAuditEntry.record(
        manager,
        UserAction.ARCHIVED,
        target,
        reason="left",
        category=UserAuditEntry.Category.MASTER,
    )

    response = signed_in(manager).get(detail_url(target) + "/audit")

    assert response.status_code == 200
    row = body(response)["results"][0]
    assert row["action"] == UserAction.ARCHIVED
    assert row["reason"] == "left"
