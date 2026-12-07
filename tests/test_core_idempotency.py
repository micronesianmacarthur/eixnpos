"""The kernel's idempotency primitive (docs/spec/README §6).

The table is `(scope, key) -> (status, result_ref, created_at)`; a replay returns the first
result and a key reused with a different body is a `409`. These tests pin the primitive itself —
the users services exercise it end to end in `test_users_concurrency.py`.
"""

import pytest
from rest_framework.exceptions import ValidationError

from eixnpos.core.errors import BusinessRule
from eixnpos.core.idempotency import (
    IDEMPOTENCY_KEY_REUSED,
    IdempotencyKey,
    fingerprint,
    guard,
)
from eixnpos.core.sequences import NumberSequence

pytestmark = pytest.mark.django_db

SCOPE = "core.test"


@pytest.fixture(autouse=True)
def sale_sequence():
    """The record the guard points at; `NumberSequence` is the kernel's own model."""
    return NumberSequence.objects.update_or_create(name="sale", defaults={"next_value": 0})[0]


def claim(scope, key, recorded, *, fp) -> NumberSequence:
    """Run one guarded submission that points the claim at the sale sequence."""
    with guard(scope, key, fingerprint=fp) as current:
        if current.replayed:
            return current.result(NumberSequence)
        recorded.append(NumberSequence.objects.get(name="sale"))
        current.complete(recorded[-1])
        return recorded[-1]


def test_a_replay_returns_the_first_result_without_running_the_work_again():
    fp = fingerprint(actor=1, payload={"name": "jane"})
    runs = []

    first = claim(SCOPE, "key-1", runs, fp=fp)
    second = claim(SCOPE, "key-1", runs, fp=fp)

    assert first.pk == second.pk
    assert len(runs) == 1
    assert IdempotencyKey.objects.count() == 1
    row = IdempotencyKey.objects.get()
    assert row.scope == SCOPE
    assert row.key == "key-1"
    assert row.result_ref == f"core.NumberSequence:{first.pk}"
    assert row.status == "completed"


def test_the_same_key_with_a_different_body_is_a_conflict():
    claim(SCOPE, "key-1", [], fp=fingerprint(actor=1, payload={"name": "jane"}))

    with pytest.raises(BusinessRule) as excinfo:
        claim(SCOPE, "key-1", [], fp=fingerprint(actor=1, payload={"name": "john"}))

    assert excinfo.value.code == IDEMPOTENCY_KEY_REUSED
    assert excinfo.value.status_code == 409


def test_the_scope_namespaces_the_key():
    """The same key in another operation is a different submission."""
    runs = []
    first = claim(SCOPE, "key-1", runs, fp=fingerprint(actor=1, payload={}))
    second = claim("core.other", "key-1", runs, fp=fingerprint(actor=1, payload={}))

    assert first.pk == second.pk  # the test points both at the same record
    assert len(runs) == 2
    assert IdempotencyKey.objects.count() == 2


def test_a_failed_submission_releases_the_key_so_the_retry_runs():
    fp = fingerprint(actor=1, payload={"name": "jane"})

    with pytest.raises(ValueError, match="boom"):
        with guard(SCOPE, "key-1", fingerprint=fp):
            raise ValueError("boom")

    assert IdempotencyKey.objects.count() == 0

    runs = []
    claim(SCOPE, "key-1", runs, fp=fp)
    assert len(runs) == 1


def test_leaving_the_guard_without_completing_it_rolls_the_claim_back():
    with pytest.raises(RuntimeError, match="never completed"):
        with guard(SCOPE, "key-1", fingerprint=fingerprint(actor=1, payload={})):
            pass

    assert IdempotencyKey.objects.count() == 0


def test_a_replay_cannot_be_completed_again():
    fp = fingerprint(actor=1, payload={})
    claim(SCOPE, "key-1", [], fp=fp)

    with guard(SCOPE, "key-1", fingerprint=fp) as current:
        assert current.replayed is True
        with pytest.raises(RuntimeError, match="cannot be completed"):
            current.complete(NumberSequence.objects.get(name="sale"))


def test_a_blank_or_overlong_key_is_a_field_error():
    for bad in ("", "   ", "x" * 129):
        with pytest.raises(ValidationError) as excinfo:
            with guard(SCOPE, bad, fingerprint=fingerprint(actor=1, payload={})):
                pass
        assert "idempotency_key" in excinfo.value.detail

    assert IdempotencyKey.objects.count() == 0


def test_the_fingerprint_is_deterministic_and_depends_on_the_actor_and_body():
    one = fingerprint(actor=1, payload={"pin": "1234"})
    same = fingerprint(actor=1, payload={"pin": "1234"})
    other_actor = fingerprint(actor=2, payload={"pin": "1234"})
    other_body = fingerprint(actor=1, payload={"pin": "4321"})

    assert one == same
    assert len({one, other_actor, other_body}) == 3
    # The credential in the body is hashed, never stored in clear.
    assert "1234" not in one
