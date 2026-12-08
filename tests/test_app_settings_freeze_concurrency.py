"""Concurrency for the localisation freeze (docs/spec/app-settings.md §3, §7 "Freeze").

The property under test needs two real connections: a close that freezes the tab must make a
PATCH that started before it fail with 409, and two simultaneous posts must leave one freeze.
`transaction=True` is required twice over — a test wrapped in one atomic block would hide its
rows from the other connection, and the row lock is the thing under test.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from django.db import connection, transaction

from eixnpos.apps.app_settings import errors, services
from eixnpos.apps.app_settings.models import AppSettingsAuditEntry
from eixnpos.apps.users.models import Role, User
from eixnpos.core.errors import BusinessRule
from eixnpos.core.events import session_posted

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

LOCALISATION = AppSettingsAuditEntry.Tab.LOCALISATION
POSTED_AT = datetime(2026, 12, 6, 2, 0, tzinfo=UTC)

ACTOR_SEQUENCE = count(1)


class StubSession:
    """The live session shape `close` emits: attributes, never a dict (core.md §4)."""

    def __init__(self, number: str = "S-000001", *, posted_by: User) -> None:
        self.pk = 1
        self.number = number
        self.posted_at = POSTED_AT
        self.posted_by = posted_by


def make_actor() -> User:
    username = f"racer{next(ACTOR_SEQUENCE)}"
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


def test_a_close_that_wins_the_race_makes_a_pending_patch_409():
    """§3: the freeze check runs under the row lock, so a later commit cannot undo the freeze."""
    actor = make_actor()
    session = StubSession(posted_by=actor)
    frozen = threading.Event()
    release = threading.Event()
    results: dict[str, object] = {}
    failures: dict[str, BaseException] = {}

    def close() -> None:
        try:
            with transaction.atomic():
                # The stub is the live session; close does not exist yet (this card's note).
                session_posted.send(sender=session, session=session)
                # The row lock is held until this transaction ends, so the patch below cannot
                # read the pre-freeze row while we wait.
                frozen.set()
                release.wait(timeout=30)
            results["close"] = "posted"
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            failures["close"] = exc
        finally:
            connection.close()

    def patch() -> None:
        try:
            frozen.wait(timeout=30)
            results["patch"] = services.update(
                LOCALISATION,
                actor,
                {"timezone": "America/New_York"},
                reason="The close must not win.",
            )
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            failures["patch"] = exc
        finally:
            connection.close()

    closer = threading.Thread(target=close)
    patcher = threading.Thread(target=patch)
    closer.start()
    assert frozen.wait(timeout=30), "the closing transaction never took the settings lock"
    patcher.start()
    # Let the patch reach the row lock under the still-open close transaction, then commit.
    time.sleep(0.2)
    release.set()
    closer.join(timeout=60)
    patcher.join(timeout=60)

    assert results.get("close") == "posted"
    assert "close" not in failures, failures
    refusal = failures.get("patch")
    assert isinstance(refusal, BusinessRule)
    assert refusal.code == errors.LOCALISATION_FROZEN
    assert refusal.status_code == 409
    assert "patch" not in results, "the PATCH must not have written the frozen tab"

    settings_row = services.get()
    assert settings_row.localisation_frozen_at is not None
    assert settings_row.timezone == "Pacific/Pohnpei"
    assert freeze_rows().count() == 1


def test_two_simultaneous_posts_freeze_once():
    """A second emission blocks on the lock and then finds the fact already recorded."""
    actor = make_actor()
    sessions = [StubSession("S-000001", posted_by=actor), StubSession("S-000002", posted_by=actor)]
    barrier = threading.Barrier(len(sessions))
    failures: list[BaseException] = []

    def post(session: StubSession) -> None:
        try:
            barrier.wait(timeout=30)
            with transaction.atomic():
                session_posted.send(sender=session, session=session)
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            failures.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=post, args=(session,)) for session in sessions]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert failures == []
    assert freeze_rows().count() == 1
    assert services.get().localisation_frozen_at is not None
