"""Opening the trading session: `sales.services.open_session` (spec §1, §6; PRD §1.2).

The §8 row this file owns is "Open session — completion without one is 409; two opens race and
only one wins", split into the pieces that can be proved on one connection (the refusal, the
numbers, the audit row, the float) and the one that needs a second connection (the race, at the
bottom, `transaction=True`).

What "one transaction" means here is checked, not assumed: a refused open must not burn a
`session` number, and a successful one must leave exactly one audit entry naming the session.
"""

import threading
from decimal import Decimal
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from rest_framework.exceptions import ValidationError

from eixnpos.apps.sales import errors, services
from eixnpos.apps.sales.models import (
    SessionState,
    TradingSession,
    TradingSessionAuditEntry,
)
from eixnpos.core.errors import BusinessRule
from eixnpos.core.sequences import NumberSequence

pytestmark = pytest.mark.django_db

User = get_user_model()

SERVICES_PATH = Path("src/eixnpos/apps/sales/services.py")


def make_actor(role: str = "CASHIER") -> User:
    """A valid account; any role may open a session (PRD §1.2)."""
    username = f"sessioner-{role.lower()}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def session_sequence() -> int:
    """The counter's stored value — what a rolled-back open must leave untouched (spec §2)."""
    return NumberSequence.objects.get(name="session").next_value


def open_and_post(actor: User, opening_float: str = "100.00") -> TradingSession:
    """A session the store has already closed, so the next one may open (PRD §1.3)."""
    session = services.open_session(actor, opening_float)
    session.state = SessionState.POSTED
    session.posted_by = actor
    session.posted_at = session.opened_at
    session.save()
    return session


# -------------------------------------------------------------------------------------- opening


def test_opening_a_session_writes_the_row_with_the_next_number_and_the_float():
    """§1, PRD §1.2: `OPEN`, the session sequence value, who opened it and the declared float."""
    actor = make_actor()
    starting = session_sequence()

    session = services.open_session(actor, "200.00")

    stored = TradingSession.objects.get(pk=session.pk)
    assert stored.state == SessionState.OPEN
    assert stored.number == starting + 1
    assert stored.opened_by_id == actor.pk
    assert stored.opening_float == Decimal("200.00")
    assert stored.posted_by_id is None
    assert stored.posted_at is None
    assert stored.open_guard == 1


def test_the_opening_float_is_stored_as_two_decimal_money():
    """README §3: money is `DECIMAL(12,2)`; a third decimal is rounded, never truncated."""
    session = services.open_session(make_actor(), "199.995")
    assert TradingSession.objects.get(pk=session.pk).opening_float == Decimal("200.00")


def test_opening_writes_one_audit_entry_naming_the_session():
    """PRD §1.2: opening is audited — one append-only row, no changed field, the actor named."""
    actor = make_actor()

    session = services.open_session(actor, "200.00")

    entries = list(TradingSessionAuditEntry.objects.filter(subject_id=session.pk))
    assert len(entries) == 1
    entry = entries[0]
    assert entry.action == "opened"
    assert entry.actor_id == actor.pk
    assert entry.field is None
    assert entry.old_value is None
    assert entry.new_value is None


def test_a_second_session_is_refused_and_names_the_open_one():
    """§8 Open session, PRD §1.2: the exact refusal, the open session named, nothing written."""
    actor = make_actor()
    first = services.open_session(actor, "200.00")
    numbers = session_sequence()
    sessions = TradingSession.objects.count()

    with pytest.raises(BusinessRule) as refused:
        services.open_session(actor, "50.00")

    assert refused.value.code == errors.ALREADY_OPEN == "already_open"
    assert refused.value.status_code == 409
    assert refused.value.fields == {"session": services.session_reference(first)}
    assert f"Session {services.session_reference(first)} is already open" in refused.value.message
    assert TradingSession.objects.count() == sessions
    # The refused open left no session and burnt no number (spec §2: gaps are not created here).
    assert session_sequence() == numbers


def test_a_new_session_opens_once_the_previous_one_is_posted():
    """PRD §1.3: posting releases the rule; the next session takes the next number."""
    actor = make_actor()
    first = open_and_post(actor)
    second = services.open_session(actor, "100.00")

    assert TradingSession.objects.filter(state=SessionState.OPEN).count() == 1
    assert second.number == first.number + 1
    assert list(TradingSession.objects.order_by("number").values_list("state", flat=True)) == [
        SessionState.POSTED,
        SessionState.OPEN,
    ]


def test_many_posted_sessions_coexist_and_only_the_open_one_is_guarded():
    """§1: the guard is `1` while open and `NULL` when posted, so history never collides."""
    actor = make_actor()
    for _ in range(3):
        open_and_post(actor)

    open_session = services.open_session(actor, "25.00")

    assert TradingSession.objects.filter(state=SessionState.POSTED).count() == 3
    assert TradingSession.objects.filter(state=SessionState.OPEN).count() == 1
    assert TradingSession.objects.get(pk=open_session.pk).number == 4


def test_any_role_may_open_a_session():
    """PRD §1.2: opening needs a signed-in account, not a role."""
    for role in ("CASHIER", "MANAGER", "ADMIN"):
        actor = make_actor(role)
        session = services.open_session(actor, "10.00")
        assert TradingSession.objects.get(pk=session.pk).opened_by_id == actor.pk
        # Post it so the next role's open is not refused by the one-open rule.
        session.state = SessionState.POSTED
        session.posted_by = actor
        session.posted_at = session.opened_at
        session.save()


def test_the_session_reference_is_s_and_six_digits():
    """§2: `S-000012`; the padding is display, so numbering continues past six digits."""
    assert services.session_reference(TradingSession(number=12)) == "S-000012"
    assert services.session_reference(TradingSession(number=1234567)) == "S-1234567"


# --------------------------------------------------------------------------------- float rules


@pytest.mark.parametrize("value", [None, "", "   ", -1, "-0.01", "abc", 1.5])
def test_an_impossible_opening_float_is_a_field_error(value):
    """README §6: a bad number typed into the form is a 400 field error, not a business rule."""
    actor = make_actor()
    numbers = session_sequence()

    with pytest.raises(ValidationError) as refused:
        services.open_session(actor, value)

    assert "opening_float" in refused.value.detail
    assert TradingSession.objects.count() == 0
    assert session_sequence() == numbers


def test_a_negative_float_is_refused_before_anything_is_written():
    """PRD §1.2: the float is cash that exists; a negative declaration is impossible input."""
    with pytest.raises(ValidationError) as refused:
        services.open_session(make_actor(), "-1.00")
    assert str(refused.value.detail["opening_float"][0]) == "Opening float cannot be negative."


def test_an_amount_beyond_the_money_column_is_a_field_error():
    """ADR 0013: `DECIMAL(12,2)` cannot hold it, so the caller hears a field error, not a crash."""
    with pytest.raises(ValidationError) as refused:
        services.open_session(make_actor(), "10000000000.00")
    assert "must not exceed" in str(refused.value.detail["opening_float"][0])


# ----------------------------------------------------------------------------------------- race


def _run_two(work) -> tuple[list, list]:
    """Run two callables behind a barrier, each on its own connection; collect results."""
    results: list = [None] * 2
    failures: list = [None] * 2

    def runner(index: int) -> None:
        try:
            barrier.wait(timeout=30)
            results[index] = work[index]()
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            failures[index] = exc
        finally:
            connection.close()

    barrier = threading.Barrier(2)
    threads = [threading.Thread(target=runner, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results, failures


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_two_concurrent_opens_leave_exactly_one_open_session():
    """§8 Open session: two simultaneous opens, one wins and the other answers `409` naming it."""
    actor = make_actor()
    NumberSequence.objects.update_or_create(name="session", defaults={"next_value": 0})

    results, failures = _run_two([lambda: services.open_session(actor, "100.00") for _ in range(2)])

    failures = [failure for failure in failures if failure is not None]
    assert len(failures) == 1, f"exactly one open must lose the race: {failures!r}"
    assert isinstance(failures[0], BusinessRule)
    assert failures[0].code == "already_open"

    winner = next(result for result in results if result is not None)
    assert failures[0].fields["session"] == f"S-{winner.number:06d}"
    assert TradingSession.objects.filter(state=SessionState.OPEN).count() == 1


def test_the_service_calls_only_the_declared_service_partners():
    """README §2.1 rule 1: no other app's **models** — only the coupling table's services.

    Completion makes four cross-app calls, so the edge list is what has to hold: `inventory`,
    `customers`, `app_settings` and `users`, each through its `services` module, plus the shared
    kernel. A model import, or a fifth edge, fails here before it reaches a review.
    """
    import ast

    tree = ast.parse(SERVICES_PATH.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.append(node.module)

    others = [
        name
        for name in names
        if name.startswith("eixnpos.apps.") and not name.startswith("eixnpos.apps.sales")
    ]
    assert [name for name in others if name.endswith(".models")] == [], (
        f"{SERVICES_PATH} imports another app's models: {others}"
    )
    assert set(others) == {
        "eixnpos.apps.app_settings.services",
        "eixnpos.apps.customers.services",
        "eixnpos.apps.inventory.services",
        "eixnpos.apps.users.services",
    }, f"{SERVICES_PATH} reaches an app the coupling budget does not name: {sorted(others)}"
