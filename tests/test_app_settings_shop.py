"""`GET /api/shop`, the public shell read (ADR 0032; app-settings spec §5, §7).

Two screens cannot use the management API: the sign-in card renders the shop's identity to a
caller with no session yet, and a cashier's till needs the currency. This file proves the claims
that make one public route safe:

* it answers an anonymous caller and every signed-in role with the same four values;
* the key set is exactly the shell's four — no management field, no version;
* the management area is untouched: a cashier is still 403 on `/api/settings/*`;
* it is read-only: no other verb is routed and no business row is written.

The middleware gate is part of the contract, not an implementation detail: without
`"/api/shop"` in `PUBLIC_PATHS` the session gate answers 401 before DRF ever runs.
"""

from __future__ import annotations

from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from eixnpos.apps.app_settings.models import StoreSettings
from eixnpos.apps.users.middleware import PUBLIC_PATHS
from eixnpos.apps.users.models import Role, User

pytestmark = pytest.mark.django_db

SHOP_KEYS = {"business_name", "logo_url", "currency", "timezone"}

USER_SEQUENCE = count(1)


def make_user(role: str) -> User:
    """An account written straight to the ORM; the request stack is what is under test."""
    number = next(USER_SEQUENCE)
    return User.objects.create(
        username=f"shop{number}",
        display_name=f"SHOP {number}",
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
        pin_fingerprint=f"fingerprint-{number}",
        is_staff=role == Role.ADMIN,
        is_superuser=role == Role.ADMIN,
    )


def signed_in(role: str) -> APIClient:
    api = APIClient()
    api.force_login(make_user(role))
    return api


# ------------------------------------------------------------------------------ the four values


def test_an_anonymous_caller_gets_the_seeded_shell_values():
    """ADR 0032: the sign-in card has no session, and the values come from the one row."""
    store = StoreSettings.objects.get()

    response = APIClient().get("/api/shop")

    assert response.status_code == 200, response.content
    assert response.json() == {
        "business_name": store.business_name,
        "logo_url": None,
        "currency": store.currency,
        "timezone": store.timezone,
    }


@pytest.mark.parametrize("role", [Role.CASHIER.value, Role.MANAGER.value, Role.ADMIN.value])
def test_every_role_reads_the_same_payload_as_anonymous(role):
    """ADR 0032: cashier, manager and admin are served the anonymous read, unchanged."""
    anonymous = APIClient().get("/api/shop")

    response = signed_in(role).get("/api/shop")

    assert response.status_code == 200, response.content
    assert response.json() == anonymous.json()


def test_the_payload_is_exactly_the_four_shell_keys():
    """ADR 0032: no management field, no version and no audit/backup/denomination data."""
    body = APIClient().get("/api/shop").json()

    assert set(body) == SHOP_KEYS
    management_fields = {
        "phone",
        "email",
        "website",
        "version",
        "frozen",
        "frozen_at",
        "frozen_reference",
        "default_margin",
        "default_credit_limit",
        "idle_timeout_minutes",
        "theme_default",
        "shortcuts",
        "audit",
        "backups",
        "denominations",
    }
    assert not management_fields & set(body)


def test_the_logo_url_is_the_one_the_business_tab_builds():
    """ADR 0032: the logo URL expression is shared, so the two reads cannot drift."""
    store = StoreSettings.objects.get()
    store.logo = "logos/logo.png"
    store.save(update_fields=["logo"])

    shop = APIClient().get("/api/shop")
    business = signed_in(Role.MANAGER.value).get("/api/settings/business")

    assert shop.status_code == 200, shop.content
    assert business.status_code == 200, business.content
    assert shop.json()["logo_url"] == business.json()["logo_url"] == "/media/logos/logo.png"


# ----------------------------------------------------------------- the management gate is intact


def test_a_cashier_is_still_refused_the_management_reads():
    """PRD §4: only `/api/shop` is open; every `/api/settings/*` read stays MANAGER/ADMIN."""
    api = signed_in(Role.CASHIER.value)

    assert api.get("/api/settings/business").status_code == 403
    assert api.get("/api/settings/localisation").status_code == 403
    assert api.get("/api/shop").status_code == 200


# ---------------------------------------------------------------------------------- the surface


def test_shop_is_public_in_the_session_gate():
    """ADR 0032: the route is named in PUBLIC_PATHS; anonymous would otherwise be 401."""
    assert "/api/shop" in PUBLIC_PATHS


def test_only_get_is_routed():
    """A read: the path has no write verb, and no business row is written by the refusal."""
    api = APIClient()
    assert api.get("/api/shop").status_code == 200

    for verb in ("post", "put", "patch", "delete"):
        response = getattr(api, verb)("/api/shop")
        assert response.status_code == 405, f"{verb.upper()} was routed"


def test_the_read_writes_no_business_row():
    """ADR 0032: the read projects the singleton and writes nothing — not even an audit row."""
    store = StoreSettings.objects.get()
    before = StoreSettings.objects.values().get(pk=store.pk)

    with CaptureQueriesContext(connection) as captured:
        assert APIClient().get("/api/shop").status_code == 200
        for verb in ("post", "put", "patch", "delete"):
            getattr(APIClient(), verb)("/api/shop")

    after = StoreSettings.objects.values().get(pk=store.pk)
    assert after == before

    writes = [
        query["sql"]
        for query in captured.captured_queries
        if query["sql"].lstrip().lower().startswith(("insert", "update", "delete", "replace"))
    ]
    # The requests are anonymous, so the idle middleware has no session row to stamp either.
    assert writes == []


def test_the_response_is_not_cached():
    """ADR 0032: a manager's edit shows on the next page load; nothing is held by a cache."""
    response = APIClient().get("/api/shop")

    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store"
