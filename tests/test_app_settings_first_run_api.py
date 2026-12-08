"""The first-run Business info card (docs/spec/app-settings.md §5; PRD §8).

Two independent facts, exactly as the spec words them: the card is due while
`first_run_completed_at` is null, and the banner persists while the business name is still the
seeded placeholder. Skipping stamps the timestamp, leaves every default alone and keeps the
banner; saving the name clears the banner. A cashier never sees the card — the role matrix in
`test_app_settings_api.py` proves the 403 on both routes.
"""

from __future__ import annotations

from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from rest_framework.test import APIClient

from eixnpos.apps.app_settings import services
from eixnpos.apps.app_settings.models import (
    SEED_BUSINESS_NAME,
    SEED_CURRENCY,
    SEED_TIMEZONE,
    AppSettingsAuditEntry,
    StoreSettings,
)
from eixnpos.apps.users.models import Role, User

pytestmark = pytest.mark.django_db

USER_SEQUENCE = count(1)
CARD = "/api/settings/first-run"
SKIP = "/api/settings/first-run/skip"


def signed_in(role: str = Role.MANAGER) -> APIClient:
    number = next(USER_SEQUENCE)
    user = User.objects.create(
        username=f"firstrun{number}",
        display_name=f"FIRST RUN {number}",
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
        is_staff=role == Role.ADMIN,
        is_superuser=role == Role.ADMIN,
    )
    api = APIClient()
    api.force_login(user)
    return api


def store() -> StoreSettings:
    return StoreSettings.objects.get(pk=1)


def test_a_fresh_install_has_the_card_due_and_the_placeholder_banner():
    body = signed_in().get(CARD).json()

    assert body == {
        "card_due": True,
        "banner": True,
        "completed_at": None,
        "business_name": SEED_BUSINESS_NAME,
    }


def test_saving_the_business_name_clears_the_banner_but_not_the_card_state():
    """PRD §8: the banner tracks the placeholder name; the card tracks its own timestamp."""
    api = signed_in()

    api.patch("/api/settings/business", {"business_name": "Acme Store"}, format="json")

    body = api.get(CARD).json()
    assert body["banner"] is False
    assert body["business_name"] == "Acme Store"
    assert body["completed_at"] is None


def test_skipping_stamps_the_card_once_and_leaves_every_default_in_place():
    api = signed_in()
    before = store()

    response = api.post(SKIP, {}, format="json", HTTP_IDEMPOTENCY_KEY="skip-1")

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["card_due"] is False
    assert body["banner"] is True
    assert body["completed_at"].endswith("+11:00")
    assert body["business_name"] == SEED_BUSINESS_NAME

    after = store()
    assert after.business_name == before.business_name
    assert after.phone == before.phone
    assert after.timezone == SEED_TIMEZONE
    assert after.currency == SEED_CURRENCY
    assert after.default_margin == before.default_margin
    assert after.first_run_completed_at is not None

    rows = AppSettingsAuditEntry.objects.filter(
        tab=AppSettingsAuditEntry.Tab.BUSINESS, action="first_run_skipped"
    )
    assert rows.count() == 1
    assert rows.get().field == "first_run_completed_at"
    assert rows.get().actor_id is not None


def test_a_second_skip_is_a_no_op_even_with_a_new_key():
    api = signed_in()
    first = api.post(SKIP, {}, format="json").json()
    stamp = store().first_run_completed_at
    version = store().version

    second = api.post(SKIP, {}, format="json", HTTP_IDEMPOTENCY_KEY="skip-2").json()

    assert second["completed_at"] == first["completed_at"]
    assert store().first_run_completed_at == stamp
    assert store().version == version
    assert AppSettingsAuditEntry.objects.filter(action="first_run_skipped").count() == 1


def test_the_skip_replays_for_the_same_idempotency_key():
    api = signed_in()

    first = api.post(SKIP, {}, format="json", HTTP_IDEMPOTENCY_KEY="skip-replay")
    second = api.post(SKIP, {}, format="json", HTTP_IDEMPOTENCY_KEY="skip-replay")

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert services.get().first_run_completed_at is not None
