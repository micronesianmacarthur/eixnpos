"""Authentication and sessions: sign-in, lockout, the idle window and the 12-hour cap (§3, §7).

Every row the spec's test table puts in this section is proved here against a real request
stack: the session middleware, the forced-change gate, the API views and the database. The
cases the PRD names but that a unit test would miss are the ones that matter — a session that
outlives its 12-hour limit, an idle window that slides on a request, an archived account's live
cookie, and a fifth failure that locks the account instead of failing again.

Time is not frozen: the absolute limit is proved by moving the session's `started_at` stamp back,
which is the same state twelve hours of activity would produce. The idle window is proved
through `get_expiry_age()`, the value the session backend persists on every request.
"""

import logging
from datetime import timedelta
from itertools import count
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.sessions.models import Session
from django.test import Client
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from eixnpos.apps.users import errors, services, sessions
from eixnpos.apps.users.models import Role, User, UserAction, UserAuditEntry

pytestmark = pytest.mark.django_db

PIN_SEQUENCE = count(1000)
PASSWORD = "correct horse"
NEW_PASSWORD = "a new strong password"


def make_user(
    username: str,
    role: str = Role.CASHIER,
    *,
    password: str = PASSWORD,
    pin: str | None = None,
    is_active: bool = True,
    must_change_password: bool = False,
) -> User:
    """An account written straight to the ORM; the request stack is what is under test."""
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


def login(client, username: str, secret: str = PASSWORD):
    return client.post(
        "/api/auth/login",
        {"username": username, "secret": secret},
        format="json",
    )


def rewind_started_at(client, **delta) -> None:
    """Move a signed-in client's absolute-limit stamp into the past."""
    session = client.session
    session[sessions.SESSION_STARTED_AT] = (timezone.now() - timedelta(**delta)).isoformat()
    session.save()


# --------------------------------------------------------------------------------------- sign-in


def test_sign_in_stamps_the_session_and_returns_the_landing_page():
    cashier = make_user("cashier")

    response = login(APIClient(), "cashier")

    assert response.status_code == 200
    body = response.json()
    assert body["user"] == {
        "id": cashier.pk,
        "username": "cashier",
        "display_name": "CASHIER",
        "role": Role.CASHIER,
        "must_change_password": False,
    }
    assert body["must_change_password"] is False
    assert body["landing"] == "/dashboard"


def test_sign_in_starts_the_idle_timer_and_records_the_event():
    cashier = make_user("cashier")
    api = APIClient()

    response = login(api, "cashier")

    session = api.session
    started = sessions.session_started_at(session)
    assert started is not None
    assert abs((timezone.now() - started).total_seconds()) < 60
    assert session.get_expiry_age() == sessions.DEFAULT_IDLE_TIMEOUT_MINUTES * 60

    cashier.refresh_from_db()
    assert cashier.last_sign_in is not None
    entry = audit_rows(cashier, UserAction.SIGN_IN).get()
    assert entry.category == UserAuditEntry.Category.AUTH
    assert entry.client_ip == "127.0.0.1"
    assert entry.old_value is None and entry.new_value is None
    assert response.cookies["csrftoken"].value


def test_the_session_cookie_is_http_only_and_same_site_lax():
    make_user("cashier")

    response = login(APIClient(), "cashier")

    cookie = response.cookies[settings.SESSION_COOKIE_NAME]
    assert cookie["httponly"] is True
    assert cookie["samesite"] == "Lax"
    # Secure follows the origin: off on the shop LAN, on behind TLS (PRD §3.4).
    assert bool(cookie["secure"]) is settings.SESSION_COOKIE_SECURE


def test_a_cashier_may_sign_in_with_a_pin_and_an_admin_may_not():
    make_user("cashier", pin="1111")
    make_user("admin", Role.ADMIN, pin="2222")

    assert login(APIClient(), "cashier", "1111").status_code == 200
    assert login(APIClient(), "admin", PASSWORD).status_code == 200

    refused = login(APIClient(), "admin", "2222")
    assert refused.status_code == 401
    assert refused.json()["error"]["code"] == errors.INVALID_CREDENTIALS


def test_usernames_sign_in_case_insensitively():
    make_user("cashier")

    assert login(APIClient(), "CaShIeR").status_code == 200


def test_a_wrong_secret_an_unknown_username_and_an_archived_account_answer_identically():
    make_user("cashier")
    make_user("old", is_active=False)

    responses = [
        login(APIClient(), "cashier", "not the password"),
        login(APIClient(), "nobody", "whatever it is"),
        login(APIClient(), "old", PASSWORD),
    ]

    expected = {
        "error": {
            "code": errors.INVALID_CREDENTIALS,
            "message": "Username or secret is incorrect.",
        }
    }
    for response in responses:
        assert response.status_code == 401
        assert response.json() == expected


def test_a_locked_account_answers_429_with_the_remaining_minutes():
    cashier = make_user("cashier")
    User.objects.filter(pk=cashier.pk).update(locked_until=timezone.now() + timedelta(minutes=5))

    response = login(APIClient(), "cashier")

    assert response.status_code == 429
    body = response.json()["error"]
    assert body["code"] == errors.LOCKED
    assert body["message"] == "This account is locked. Try again in 5 minutes."

    cashier.refresh_from_db()
    assert cashier.failed_attempts == 0, "a locked attempt must not touch the counter"


def test_five_failures_lock_the_account_and_an_expired_lock_clears_on_the_next_sign_in():
    cashier = make_user("cashier")
    api = APIClient()

    responses = [login(api, "cashier", "wrong") for _ in range(5)]

    assert [response.status_code for response in responses] == [401, 401, 401, 401, 429]
    assert login(api, "cashier").status_code == 429, "the correct secret is still refused"

    cashier.refresh_from_db()
    assert cashier.locked_until is not None
    assert cashier.locked_until > timezone.now() + timedelta(minutes=9)
    assert cashier.failed_attempts == 0
    assert audit_rows(cashier, UserAction.LOCKOUT_STARTED).exists()
    assert audit_rows(cashier, UserAction.SIGN_IN_FAILED).count() == 4

    # Locks clear themselves; the next attempt succeeds and both events are on the trail.
    User.objects.filter(pk=cashier.pk).update(locked_until=timezone.now() - timedelta(seconds=1))
    assert login(api, "cashier").status_code == 200
    assert audit_rows(cashier, UserAction.LOCKOUT_CLEARED).exists()

    cashier.refresh_from_db()
    assert cashier.failed_attempts == 0
    assert cashier.locked_until is None


def test_sign_in_with_the_forced_change_flag_lands_on_the_change_screen():
    make_user("cashier", must_change_password=True)

    response = login(APIClient(), "cashier")

    assert response.status_code == 200
    assert response.json()["must_change_password"] is True
    assert response.json()["landing"] == "/change-password"


def test_the_client_ip_recorded_is_the_remote_address():
    cashier = make_user("cashier")

    APIClient().post(
        "/api/auth/login",
        {"username": "cashier", "secret": PASSWORD},
        format="json",
        REMOTE_ADDR="10.1.2.3",
    )

    assert audit_rows(cashier, UserAction.SIGN_IN).get().client_ip == "10.1.2.3"


# ------------------------------------------------------------------------------ the session gate


def test_an_api_request_without_a_session_is_401_json():
    response = APIClient().get("/api/auth/me")

    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "code": errors.NOT_AUTHENTICATED,
            "message": "Authentication credentials were not provided.",
        }
    }


def test_an_html_request_without_a_session_is_redirected_to_the_sign_in_screen():
    response = Client().get("/users")

    assert response.status_code == 302
    assert response["Location"] == "/login?returnTo=%2Fusers&reason=signed_out"


def test_the_healthcheck_is_reachable_without_a_session():
    response = Client().get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": True, "schema": True}


def test_the_absolute_limit_ends_the_session_even_with_activity():
    cashier = make_user("cashier")
    api = APIClient()
    assert login(api, "cashier").status_code == 200
    rewind_started_at(api, hours=13)

    response = api.get("/api/auth/me")

    assert response.status_code == 401
    body = response.json()["error"]
    assert body["code"] == errors.SESSION_EXPIRED
    assert body["message"] == errors.SESSION_ABSOLUTE_MESSAGE
    assert Session.objects.count() == 0
    cashier.refresh_from_db()
    assert cashier.is_active is True


def test_the_absolute_limit_redirects_html_with_the_expiry_reason():
    make_user("cashier")
    browser = Client()
    login(browser, "cashier")
    rewind_started_at(browser, hours=12, seconds=1)

    response = browser.get("/dashboard")

    assert response.status_code == 302
    assert response["Location"].startswith("/login?")
    assert "reason=expired" in response["Location"]
    assert Session.objects.count() == 0


def test_a_session_just_inside_the_absolute_limit_survives():
    make_user("cashier")
    api = APIClient()
    login(api, "cashier")
    rewind_started_at(api, hours=11, minutes=59)

    assert api.get("/api/auth/me").status_code == 200


def test_the_idle_window_slides_on_every_request():
    make_user("cashier")
    api = APIClient()
    login(api, "cashier")
    assert api.session.get_expiry_age() == 900

    session = api.session
    session.set_expiry(5)
    session.save()
    assert api.session.get_expiry_age() == 5

    assert api.get("/api/auth/me").status_code == 200
    assert api.session.get_expiry_age() == 900


@pytest.mark.parametrize("minutes", [1, 15, 120])
def test_the_configured_idle_window_is_applied(monkeypatch, minutes):
    monkeypatch.setattr(sessions, "idle_timeout_minutes", lambda: minutes)
    make_user("cashier")
    api = APIClient()

    login(api, "cashier")

    assert api.session.get_expiry_age() == minutes * 60


def test_the_default_idle_window_is_fifteen_minutes():
    assert sessions.DEFAULT_IDLE_TIMEOUT_MINUTES == 15
    assert sessions.idle_timeout_minutes() == 15


def test_the_idle_window_is_read_from_app_settings_once_that_app_exists(monkeypatch):
    """The lazy seam: users reads the settings service and honours its value."""
    stored = SimpleNamespace(idle_timeout_minutes=30)
    monkeypatch.setattr(sessions, "_app_settings_get", lambda: lambda: stored)

    assert sessions.idle_timeout_minutes() == 30


def test_an_out_of_range_stored_idle_window_falls_back_to_the_default(monkeypatch, caplog):
    stored = SimpleNamespace(idle_timeout_minutes=0)
    monkeypatch.setattr(sessions, "_app_settings_get", lambda: lambda: stored)

    with caplog.at_level(logging.ERROR, logger="eixnpos.apps.users.sessions"):
        assert sessions.idle_timeout_minutes() == sessions.DEFAULT_IDLE_TIMEOUT_MINUTES
    assert "idle_timeout_minutes" in caplog.text


@pytest.mark.parametrize("minutes", [1, 120])
def test_the_idle_bounds_accept_one_and_one_hundred_and_twenty(minutes):
    assert sessions.validate_idle_timeout_minutes(minutes) == minutes


@pytest.mark.parametrize("minutes", [0, 121, -1, 1.5, "15", None, True])
def test_the_idle_bounds_reject_zero_above_the_ceiling_and_non_integers(minutes):
    with pytest.raises(ValidationError) as raised:
        sessions.validate_idle_timeout_minutes(minutes)

    assert "idle_timeout_minutes" in raised.value.detail


def test_disabling_the_idle_window_skips_the_slide_but_not_the_absolute_limit(monkeypatch):
    monkeypatch.setenv("POS_DISABLE_IDLE_TIMEOUT", "1")
    monkeypatch.setattr(settings, "DEBUG", True)
    make_user("cashier")
    api = APIClient()

    login(api, "cashier")

    # No custom expiry is stamped, so the window is the global cookie age, not 15 minutes.
    assert api.session.get_expiry_age() == settings.SESSION_COOKIE_AGE

    session = api.session
    session.set_expiry(5)
    session.save()
    assert api.get("/api/auth/me").status_code == 200
    assert api.session.get_expiry_age() == 5, "step 3 is the only step the hatch skips"

    rewind_started_at(api, hours=13)
    assert api.get("/api/auth/me").status_code == 401, "the 12-hour cap still applies"


def test_the_development_escape_hatch_is_ignored_when_debug_is_off(monkeypatch, caplog):
    monkeypatch.setenv("POS_DISABLE_IDLE_TIMEOUT", "1")
    monkeypatch.setattr(settings, "DEBUG", False)

    with caplog.at_level(logging.WARNING, logger="eixnpos.apps.users.sessions"):
        assert sessions.idle_timeout_disabled() is False
    assert "POS_DISABLE_IDLE_TIMEOUT" in caplog.text

    make_user("cashier")
    api = APIClient()
    login(api, "cashier")
    session = api.session
    session.set_expiry(5)
    session.save()
    assert api.get("/api/auth/me").status_code == 200
    assert api.session.get_expiry_age() == 900, "outside DEBUG the idle window still slides"


def test_an_archived_accounts_live_session_dies_on_the_next_request():
    cashier = make_user("cashier")
    api = APIClient()
    login(api, "cashier")

    User.objects.filter(pk=cashier.pk).update(is_active=False)

    response = api.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == errors.SESSION_EXPIRED
    assert Session.objects.count() == 0


def test_archiving_through_the_service_also_ends_the_live_session():
    admin = make_user("admin", Role.ADMIN)
    cashier = make_user("cashier")
    api = APIClient()
    login(api, "cashier")

    services.archive_user(admin, cashier, reason="left the shop")

    assert api.get("/api/auth/me").status_code == 401
    assert Session.objects.count() == 0


def test_a_session_cookie_whose_row_is_gone_is_reported_as_ended():
    make_user("cashier")
    api = APIClient()
    login(api, "cashier")

    Session.objects.all().delete()

    response = api.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["message"] == errors.SESSION_ENDED_MESSAGE


def test_there_is_no_per_account_session_cap():
    make_user("cashier")
    home, till = APIClient(), APIClient()

    assert login(home, "cashier").status_code == 200
    assert login(till, "cashier").status_code == 200

    assert home.get("/api/auth/me").status_code == 200
    assert till.get("/api/auth/me").status_code == 200
    assert Session.objects.count() == 2


# -------------------------------------------------------------------- forced password change


def test_the_forced_change_flag_blocks_every_api_route_but_the_change_screen_and_sign_out():
    make_user("cashier", must_change_password=True)
    api = APIClient()
    login(api, "cashier")

    blocked = api.get("/api/auth/me")
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == errors.MUST_CHANGE_PASSWORD

    allowed = api.post(
        "/api/auth/password",
        {"current": PASSWORD, "new": NEW_PASSWORD},
        format="json",
    )
    assert allowed.status_code == 200
    assert allowed.json()["must_change_password"] is False
    assert api.get("/api/auth/me").status_code == 200


def test_completing_the_forced_change_is_audited_as_the_forced_change():
    cashier = make_user("cashier", must_change_password=True)
    api = APIClient()
    login(api, "cashier")

    api.post("/api/auth/password", {"current": PASSWORD, "new": NEW_PASSWORD}, format="json")

    assert audit_rows(cashier, UserAction.FORCED_PASSWORD_CHANGE_COMPLETED).exists()
    assert not audit_rows(cashier, UserAction.SELF_PASSWORD_CHANGE).exists()


def test_sign_out_is_allowed_while_the_forced_change_flag_is_set():
    cashier = make_user("cashier", must_change_password=True)
    api = APIClient()
    login(api, "cashier")

    response = api.post("/api/auth/logout")

    assert response.status_code == 204
    assert Session.objects.count() == 0
    cashier.refresh_from_db()
    assert cashier.must_change_password is True


def test_the_html_navigation_with_the_flag_goes_to_the_change_screen():
    make_user("cashier", must_change_password=True)
    browser = Client()
    login(browser, "cashier")

    response = browser.get("/users")
    assert response.status_code == 302
    assert response["Location"] == "/change-password"

    # The change screen itself and the healthcheck are not redirected.
    assert browser.get("/change-password").status_code != 302
    assert browser.get("/healthz").status_code == 200

    # PRD §3.6: the gate covers Django's admin too; the flag comes before every other screen.
    assert browser.get("/admin/")["Location"] == "/change-password"


# ------------------------------------------------------------------------------------ sign-out, me


def test_logout_ends_the_session_server_side():
    make_user("cashier")
    api = APIClient()
    login(api, "cashier")
    assert Session.objects.count() == 1

    response = api.post("/api/auth/logout")

    assert response.status_code == 204
    assert Session.objects.count() == 0
    assert api.get("/api/auth/me").status_code == 401


def test_me_reports_identity_role_and_the_flag():
    manager = make_user("manager", Role.MANAGER)
    api = APIClient()
    login(api, "manager")

    response = api.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json() == {
        "id": manager.pk,
        "username": "manager",
        "display_name": "MANAGER",
        "role": Role.MANAGER,
        "must_change_password": False,
    }


def test_changing_the_pin_requires_the_password_and_returns_the_identity():
    cashier = make_user("cashier", pin="1111")
    api = APIClient()
    login(api, "cashier")

    wrong = api.post(
        "/api/auth/pin",
        {"current_password": "not the password", "new_pin": "2222"},
        format="json",
    )
    assert wrong.status_code == 400

    response = api.post(
        "/api/auth/pin", {"current_password": PASSWORD, "new_pin": "2222"}, format="json"
    )
    assert response.status_code == 200
    assert response.json()["username"] == "cashier"
    cashier.refresh_from_db()
    assert check_password("2222", cashier.pin_hash)


def test_the_previous_password_is_rejected_by_the_change_endpoint():
    make_user("cashier")
    api = APIClient()
    login(api, "cashier")

    response = api.post("/api/auth/password", {"current": PASSWORD, "new": PASSWORD}, format="json")

    assert response.status_code == 400
    assert "new" in response.json()["error"]["fields"]
