"""Contract tests for `eixnpos.core.events.session_posted` (docs/spec/core.md §4).

core.md §4 defines a synchronous, in-transaction signal with no error isolation and no
serialisation: the payload is the live session object handed to receivers in the emitting
thread, and a receiver that raises rolls the posting transaction back. These tests pin
that contract, including the rollback it exists for.
"""

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.dispatch import Signal

from eixnpos.apps.app_settings.services import RECEIVER_DISPATCH_UID, on_session_posted
from eixnpos.core.events import session_posted


class PostingFailed(RuntimeError):
    """Raised by a receiver that cannot do its work; must roll the post back."""


class FakeSession:
    """Stand-in for `sales.TradingSession`: core must not import an app model."""

    def __init__(self, pk: int = 1):
        self.pk = pk


@pytest.fixture
def connect():
    """Connect strong references and detach them after the test, keeping sends isolated."""
    connected: list[str] = []

    def _connect(receiver, **kwargs):
        dispatch_uid = kwargs.pop("dispatch_uid", f"t-ad9e080d-{len(connected)}")
        session_posted.connect(receiver, weak=False, dispatch_uid=dispatch_uid, **kwargs)
        connected.append(dispatch_uid)
        return receiver

    yield _connect

    for dispatch_uid in connected:
        session_posted.disconnect(dispatch_uid=dispatch_uid)


@pytest.fixture(autouse=True)
def without_the_settings_freeze():
    """Detach the installed receiver so these tests prove the *signal*, not app_settings §3.

    `AppSettingsConfig.ready()` connects the localisation freeze in every process, and it writes
    to the database. These contract tests send a bare `FakeSession` outside any database marker,
    so the production receiver is removed for their duration and put back exactly as wired.
    """
    session_posted.disconnect(dispatch_uid=RECEIVER_DISPATCH_UID)
    yield
    session_posted.connect(on_session_posted, weak=False, dispatch_uid=RECEIVER_DISPATCH_UID)


def test_session_posted_is_the_documented_signal():
    assert isinstance(session_posted, Signal)


def test_send_delivers_the_live_session_as_sender_and_keyword(connect):
    """The payload is the live object, not a copy, a dict or a serialised envelope."""
    session = FakeSession(pk=12)
    received = []

    def receiver(sender, session, **kwargs):
        received.append((sender, session, kwargs))

    connect(receiver)
    session_posted.send(sender=session, session=session)

    assert len(received) == 1
    sender, payload, extra = received[0]
    assert sender is session
    assert payload is session
    # Django hands the signal itself in `**kwargs`; the sender adds no other keyword.
    assert set(extra) == {"signal"}
    assert extra["signal"] is session_posted


def test_receivers_run_in_connection_order(connect):
    order = []

    for index in range(3):

        def receiver(sender, session, _index=index, **kwargs):
            order.append(_index)

        connect(receiver)

    session_posted.send(sender=FakeSession(), session=FakeSession())

    assert order == [0, 1, 2]


def test_the_same_dispatch_uid_is_connected_once(connect):
    calls = []

    def receiver(**kwargs):
        calls.append(1)

    connect(receiver, dispatch_uid="freeze")
    connect(receiver, dispatch_uid="freeze")

    session_posted.send(sender=FakeSession(), session=FakeSession())

    assert calls == [1]


def test_a_raising_receiver_propagates_and_stops_later_receivers(connect):
    calls = []

    def first(**kwargs):
        calls.append("first")

    def raises(**kwargs):
        raise PostingFailed("localisation freeze failed")

    def last(**kwargs):
        calls.append("last")

    connect(first)
    connect(raises)
    connect(last)

    with pytest.raises(PostingFailed, match="localisation freeze failed"):
        session_posted.send(sender=FakeSession(), session=FakeSession())

    assert calls == ["first"]


@pytest.mark.django_db
def test_a_receiver_sees_the_uncommitted_posting_row(connect):
    """A receiver reads the sender's uncommitted write: it runs inside the transaction."""
    seen = []

    def receiver(**kwargs):
        seen.append(ContentType.objects.filter(app_label="core", model="poster").exists())

    connect(receiver)

    with transaction.atomic():
        ContentType.objects.create(app_label="core", model="poster")
        session_posted.send(sender=FakeSession(), session=FakeSession())

    assert seen == [True]


@pytest.mark.django_db
def test_a_raising_receiver_rolls_the_posting_transaction_back(connect):
    """No error isolation: a failing receiver aborts the post it was notified of."""

    def receiver(**kwargs):
        raise PostingFailed("localisation freeze failed")

    connect(receiver)

    with pytest.raises(PostingFailed):
        with transaction.atomic():
            ContentType.objects.create(app_label="core", model="poster")
            session_posted.send(sender=FakeSession(), session=FakeSession())

    assert not ContentType.objects.filter(app_label="core", model="poster").exists()
