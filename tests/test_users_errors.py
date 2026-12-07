"""The users error catalog and the one API envelope (PRD users.md §8; README §6).

Two things are pinned here. First, every users-domain refusal carries the code and the
HTTP status its spec row names — ``409 pin_in_use``, ``429 locked``, ``403
must_change_password``, ``409`` for the last active admin. Second, those errors render
through the configured DRF handler as ``{"error": {code, message, fields?}}``, not as
DRF's default ``{"detail": …}``, including when raised inside a real API view.
"""

import json
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView

from eixnpos.apps.users import errors
from eixnpos.core.errors import BusinessRule, exception_handler


def render(exc):
    """Run an exception through the shared handler and return (status, body)."""
    response = exception_handler(exc, {})
    assert response is not None
    return response.status_code, response.data


@pytest.mark.parametrize(
    ("build", "expected_status", "expected_code"),
    [
        (errors.pin_in_use, status.HTTP_409_CONFLICT, errors.PIN_IN_USE),
        (errors.last_active_admin, status.HTTP_409_CONFLICT, errors.LAST_ACTIVE_ADMIN),
        (errors.must_change_password, status.HTTP_403_FORBIDDEN, errors.MUST_CHANGE_PASSWORD),
        (
            errors.self_role_change_forbidden,
            status.HTTP_403_FORBIDDEN,
            errors.SELF_ACTION_FORBIDDEN,
        ),
        (errors.self_archive_forbidden, status.HTTP_403_FORBIDDEN, errors.SELF_ACTION_FORBIDDEN),
        (errors.authority_exceeded, status.HTTP_403_FORBIDDEN, errors.AUTHORITY_EXCEEDED),
        (errors.archived_user, status.HTTP_409_CONFLICT, errors.ARCHIVED_USER),
        (errors.version_conflict, status.HTTP_409_CONFLICT, errors.VERSION_CONFLICT),
        (errors.approver_is_actor, status.HTTP_403_FORBIDDEN, errors.APPROVER_INELIGIBLE),
        (errors.approver_archived, status.HTTP_403_FORBIDDEN, errors.APPROVER_INELIGIBLE),
        (errors.approver_role, status.HTTP_403_FORBIDDEN, errors.APPROVER_INELIGIBLE),
        (errors.approver_credentials, status.HTTP_403_FORBIDDEN, errors.APPROVER_INELIGIBLE),
        (errors.invalid_credentials, status.HTTP_401_UNAUTHORIZED, errors.INVALID_CREDENTIALS),
    ],
)
def test_every_domain_error_renders_the_shared_envelope(build, expected_status, expected_code):
    """Status and code are the contract; the message is present and never empty."""
    got_status, body = render(build())

    assert got_status == expected_status
    assert set(body) == {"error"}
    assert body["error"]["code"] == expected_code
    assert body["error"]["message"]
    # `fields` is present only for validation errors (README §6).
    assert "fields" not in body["error"]


def test_a_validation_error_is_400_with_per_field_messages():
    got_status, body = render(
        ValidationError(
            {"username": ["Enter a username."], "pin": ["A PIN must be 4 to 6 digits."]}
        )
    )

    assert got_status == status.HTTP_400_BAD_REQUEST
    assert body == {
        "error": {
            "code": "validation_error",
            "message": "The request is invalid.",
            "fields": {
                "username": "Enter a username.",
                "pin": "A PIN must be 4 to 6 digits.",
            },
        }
    }


def test_a_plain_business_rule_still_defaults_to_422():
    """The users catalog widens the status; it must not change the kernel default."""
    assert BusinessRule("rule_broken", "Nope.").status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


def test_the_pin_collision_message_never_names_the_holder():
    _, body = render(errors.pin_in_use())

    assert body["error"]["code"] == "pin_in_use"
    assert "already in use" in body["error"]["message"]


def test_lockout_reports_whole_minutes_rounded_up():
    """PRD §3.3: "This account is locked. Try again in N minutes." """
    now = timezone.now()

    for remaining, expected in [
        (timedelta(seconds=30), "Try again in 1 minute."),
        (timedelta(minutes=10), "Try again in 10 minutes."),
        (timedelta(minutes=9, seconds=1), "Try again in 10 minutes."),
    ]:
        got_status, body = render(errors.locked(now + remaining, now=now))
        assert got_status == status.HTTP_429_TOO_MANY_REQUESTS
        assert body["error"]["code"] == "locked"
        assert body["error"]["message"].endswith(expected)

    _, body = render(errors.locked(None, now=now))
    assert body["error"]["message"] == "This account is locked."


def test_the_generic_sign_in_failure_keeps_the_prd_wording():
    """PRD §3.1: one message, no hint about which part failed or that the account exists."""
    _, body = render(errors.invalid_credentials())

    assert body["error"]["message"] == "Username or secret is incorrect."


def test_the_prd_quotes_are_reproduced_verbatim():
    """The two messages the PRD puts in quotation marks are part of the contract."""
    _, last_admin = render(errors.last_active_admin())
    assert (
        last_admin["error"]["message"]
        == "This is the last active admin — promote another admin first."
    )

    _, stale = render(errors.version_conflict())
    assert (
        stale["error"]["message"] == "This account was updated by someone else — reload and retry."
    )


class _RaisesPinInUse(APIView):
    permission_classes = ()
    authentication_classes = ()

    def post(self, request):
        raise errors.pin_in_use()


class _RaisesInvalid(APIView):
    permission_classes = ()
    authentication_classes = ()

    def post(self, request):
        raise ValidationError({"username": ["Enter a username."]})


def _call(view_cls):
    response = view_cls.as_view()(APIRequestFactory().post("/api/users"))
    response.render()
    return response.status_code, json.loads(response.content)


def test_the_configured_exception_handler_shapes_a_real_api_response():
    """A view that raises gets the envelope from settings, not DRF's `detail` shape."""
    got_status, body = _call(_RaisesPinInUse)

    assert got_status == status.HTTP_409_CONFLICT
    assert body == {
        "error": {
            "code": "pin_in_use",
            "message": "That PIN is already in use. Choose another PIN.",
        }
    }


def test_a_real_api_view_renders_validation_fields():
    got_status, body = _call(_RaisesInvalid)

    assert got_status == status.HTTP_400_BAD_REQUEST
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["fields"] == {"username": "Enter a username."}
