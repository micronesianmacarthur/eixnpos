"""The settings history endpoint (docs/spec/app-settings.md §5; PRD §9, §17).

The history is the settings area's reporting requirement: newest first, filterable by tab and
by a shop-local date range, paginated with the shared §6 shape and clamped at 100. The rows
are written by the services, so this test inserts them directly at known instants — the point
under test is the endpoint's ordering, filtering and page arithmetic, not the write path
(covered by `test_app_settings_services.py`).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import count
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth.hashers import make_password
from rest_framework.test import APIClient

from eixnpos.apps.app_settings import services
from eixnpos.apps.app_settings.models import AppSettingsAuditEntry
from eixnpos.apps.users.models import Role, User

pytestmark = pytest.mark.django_db

BUSINESS = AppSettingsAuditEntry.Tab.BUSINESS
TAX = AppSettingsAuditEntry.Tab.TAX
SHOP = ZoneInfo("Pacific/Pohnpei")
USER_SEQUENCE = count(1)
AUDIT = "/api/settings/audit"


def make_admin() -> User:
    number = next(USER_SEQUENCE)
    return User.objects.create(
        username=f"auditor{number}",
        display_name=f"AUDITOR {number}",
        role=Role.ADMIN,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
        is_staff=True,
        is_superuser=True,
    )


def api_for(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def write(actor: User, at: datetime, tab: str, field: str, *, action: str = "updated"):
    """Insert one history row at a known instant, the way a service would."""
    entry = AppSettingsAuditEntry(
        actor=actor,
        at=at,
        action=action,
        subject=services.get(),
        tab=tab,
        field=field,
        old_value="old",
        new_value="new",
    )
    entry.save()
    return entry


def test_the_history_is_newest_first_and_paginates_with_the_shared_shape():
    actor = make_admin()
    base = datetime(2026, 12, 5, 0, 0, tzinfo=SHOP)
    for number in range(30):
        write(actor, base + timedelta(minutes=number), BUSINESS, f"field_{number}")
    api = api_for(actor)

    first = api.get(AUDIT, {"page": 1, "page_size": 10}).json()
    second = api.get(AUDIT, {"page": 2, "page_size": 10}).json()

    assert first["count"] == 30
    assert first["page"] == 1
    assert first["page_size"] == 10
    assert first["pages"] == 3
    assert [row["field"] for row in first["results"]] == [
        f"field_{number}" for number in range(29, 19, -1)
    ]
    assert [row["field"] for row in second["results"]] == [
        f"field_{number}" for number in range(19, 9, -1)
    ]


def test_a_page_size_above_the_ceiling_is_clamped_and_a_bad_page_is_a_field_error():
    actor = make_admin()
    write(actor, datetime(2026, 12, 5, 12, 0, tzinfo=SHOP), BUSINESS, "business_name")
    api = api_for(actor)

    clamped = api.get(AUDIT, {"page_size": 500}).json()
    assert clamped["page_size"] == 100

    refused = api.get(AUDIT, {"page": 0})
    assert refused.status_code == 400
    assert refused.json()["error"]["fields"] == {"page": "Page must be 1 or greater."}


def test_the_history_filters_by_tab_and_reports_the_shop_offset():
    actor = make_admin()
    at = datetime(2026, 12, 5, 12, 0, tzinfo=SHOP)
    write(actor, at, BUSINESS, "business_name")
    write(actor, at + timedelta(minutes=1), BUSINESS, "phone")
    write(actor, at + timedelta(minutes=2), TAX, "rate")
    api = api_for(actor)

    body = api.get(AUDIT, {"tab": "tax"}).json()

    assert body["count"] == 1
    assert body["results"][0]["tab"] == TAX
    assert body["results"][0]["field"] == "rate"
    assert body["results"][0]["at"].endswith("+11:00"), "the API emits the shop offset, not UTC"
    assert body["results"][0]["actor"]["display_name"].startswith("AUDITOR")

    refused = api.get(AUDIT, {"tab": "sideways"})
    assert refused.status_code == 400
    assert refused.json()["error"]["fields"] == {"tab": "Choose a settings tab."}


def test_from_and_to_are_inclusive_shop_local_days():
    """A row just after local midnight belongs to that local day, not the UTC one (README §4)."""
    actor = make_admin()
    write(actor, datetime(2026, 12, 5, 0, 30, tzinfo=SHOP), BUSINESS, "early")
    write(actor, datetime(2026, 12, 6, 23, 30, tzinfo=SHOP), BUSINESS, "late")
    api = api_for(actor)

    first_day = api.get(AUDIT, {"from": "2026-12-05", "to": "2026-12-05"}).json()
    assert [row["field"] for row in first_day["results"]] == ["early"]

    before = api.get(AUDIT, {"to": "2026-12-04"}).json()
    assert before["count"] == 0

    after = api.get(AUDIT, {"from": "2026-12-06"}).json()
    assert [row["field"] for row in after["results"]] == ["late"]

    refused = api.get(AUDIT, {"from": "yesterday"})
    assert refused.status_code == 400
    assert refused.json()["error"]["fields"] == {"from": "Enter a date as YYYY-MM-DD."}


def test_an_empty_history_is_the_shared_empty_page():
    api = api_for(make_admin())

    body = api.get(AUDIT).json()

    assert body == {"count": 0, "page": 1, "page_size": 25, "pages": 0, "results": []}
