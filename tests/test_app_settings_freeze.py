"""The localisation freeze (docs/spec/app-settings.md §2, §3, §7 "Freeze"; PRD §2.3).

The freeze is the one fact this app learns from another: `close` emits
`core.events.session_posted` and this receiver writes `localisation_frozen_at`, with no import
of Sales in either direction. These tests send the signal with a stub session, because the close
register does not exist yet and the receiver must not depend on it existing. The concurrency
proof lives in `test_app_settings_freeze_concurrency.py`; a two-connection race cannot be shown
inside one test transaction.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.utils import timezone
from rest_framework import status

from eixnpos.apps.app_settings import errors, services
from eixnpos.apps.app_settings.models import AppSettingsAuditEntry, StoreSettings
from eixnpos.apps.users.models import Role, User
from eixnpos.core.errors import BusinessRule
from eixnpos.core.events import session_posted

pytestmark = pytest.mark.django_db

LOCALISATION = AppSettingsAuditEntry.Tab.LOCALISATION

#: 02:00 UTC is the same shop-local day in Pacific/Pohnpei (UTC+11); 18:00 UTC would not be.
POSTED_AT = datetime(2026, 12, 6, 2, 0, tzinfo=UTC)

ACTOR_SEQUENCE = count(1)


class StubSession:
    """The live session shape `close` emits: attributes, never a dict (core.md §4)."""

    def __init__(
        self,
        number: str = "S-000001",
        *,
        posted_at: datetime | date | None = POSTED_AT,
        closed_at: datetime | date | None = None,
        posted_by: User | None = None,
        opened_by: User | None = None,
    ) -> None:
        self.pk = 1
        self.number = number
        self.posted_at = posted_at
        self.closed_at = closed_at
        self.posted_by = posted_by
        self.opened_by = opened_by


def make_actor() -> User:
    """The account that posts the session; the freeze row's actor is read from the payload."""
    username = f"freezer{next(ACTOR_SEQUENCE)}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        role=Role.ADMIN,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
        is_staff=True,
        is_superuser=True,
    )


def freeze_rows():
    return AppSettingsAuditEntry.objects.filter(tab=LOCALISATION, action="frozen")


def emit(session: StubSession) -> None:
    """Send the documented signal: sender is the session and `session=` repeats it."""
    session_posted.send(sender=session, session=session)


# ------------------------------------------------------------------------------ the first post


def test_the_first_post_freezes_localisation_and_records_its_reference():
    """§7 Freeze: the first posted session sets the timestamp and names itself for the 409."""
    actor = make_actor()
    assert services.get().localisation_frozen_at is None

    emit(StubSession(posted_by=actor))

    store = services.get()
    assert store.localisation_frozen_at is not None
    (row,) = freeze_rows()
    assert row.field == "localisation_frozen_at"
    assert row.old_value is None
    assert row.new_value == "S-000001 closed 2026-12-06"
    assert row.actor_id == actor.pk


def test_a_second_post_does_not_move_the_timestamp_or_write_a_second_row():
    """The fact is recorded once: a repeated emission is a no-op, not another freeze."""
    actor = make_actor()
    session = StubSession(posted_by=actor)

    emit(session)
    frozen_at = StoreSettings.objects.get(pk=1).localisation_frozen_at
    version = StoreSettings.objects.get(pk=1).version

    emit(session)
    emit(StubSession(number="S-000002", posted_by=actor))

    store = StoreSettings.objects.get(pk=1)
    assert store.localisation_frozen_at == frozen_at
    assert store.version == version
    assert freeze_rows().count() == 1


def test_the_freeze_rolls_back_with_the_posting_transaction():
    """core.md K3: a failed post must not leave settings frozen."""
    actor = make_actor()

    with pytest.raises(RuntimeError, match="post failed"):
        with transaction.atomic():
            emit(StubSession(posted_by=actor))
            raise RuntimeError("post failed")

    assert StoreSettings.objects.get(pk=1).localisation_frozen_at is None
    assert freeze_rows().count() == 0


def test_a_payload_with_a_bare_date_or_only_opened_by_still_freezes():
    """The receiver reads attributes defensively; it never assumes a dict or one attribute name."""
    actor = make_actor()

    emit(StubSession(posted_at=None, closed_at=date(2026, 12, 7), opened_by=actor))

    (row,) = freeze_rows()
    assert row.new_value == "S-000001 closed 2026-12-07"
    assert row.actor_id == actor.pk


# ------------------------------------------------------------------------------------ the 409


def test_localisation_is_editable_before_the_first_post_and_frozen_after():
    """§7 Freeze: PATCH succeeds before the first post, 409 after."""
    actor = make_actor()

    store = services.update(
        LOCALISATION,
        actor,
        {"currency": "EUR"},
        reason="The shop trades in euros now.",
    )
    assert store.currency == "EUR"

    emit(StubSession(posted_by=actor))

    with pytest.raises(BusinessRule) as raised:
        services.update(
            LOCALISATION,
            actor,
            {"timezone": "America/New_York"},
            reason="The shop moved.",
        )

    assert raised.value.code == errors.LOCALISATION_FROZEN
    assert raised.value.status_code == status.HTTP_409_CONFLICT
    # The message names the session and the day it closed, from the freeze row alone.
    assert "S-000001" in raised.value.message
    assert "2026-12-06" in raised.value.message

    store = services.get()
    assert store.timezone == "Pacific/Pohnpei"
    assert store.currency == "EUR"


def test_the_409_is_built_from_the_newest_freeze_row():
    """Only one freeze can happen, so the newest row is the only one; it still drives the text."""
    actor = make_actor()
    emit(StubSession(number="S-000042", posted_by=actor))

    with pytest.raises(BusinessRule) as raised:
        services.update(LOCALISATION, actor, {"timezone": "UTC"}, reason="Please.")

    assert "S-000042 closed 2026-12-06" in raised.value.message


def test_a_frozen_store_without_a_freeze_row_still_refuses_the_patch():
    """A pre-existing frozen row from a data operation has no reference; the rule still holds."""
    StoreSettings.objects.filter(pk=1).update(localisation_frozen_at=timezone.now())

    with pytest.raises(BusinessRule) as raised:
        services.update(LOCALISATION, make_actor(), {"timezone": "UTC"}, reason="Please.")

    assert raised.value.code == errors.LOCALISATION_FROZEN
    assert "a session has been posted" in raised.value.message
