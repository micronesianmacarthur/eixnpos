"""Contract tests for `eixnpos.core.auth` (docs/spec/core.md §6 and §7).

§6 pins one authorisation helper: `require_role(user, *roles)` raises DRF
`PermissionDenied` — the 403 envelope — when the user is unauthenticated,
archived, or not in the named roles. There is no `has_perm` path (ADR 0002) and
no boolean return a caller could forget to branch on (K5), so a refusal is a
raised exception and an allow is `None`.
"""

import pytest
from django.contrib.auth.models import AnonymousUser
from rest_framework import status
from rest_framework.exceptions import PermissionDenied

from eixnpos.core.auth import require_role
from eixnpos.core.errors import exception_handler


class FakeUser:
    """A stand-in for `users.User`: `core` must not import an app to test itself."""

    def __init__(self, role="CASHIER", *, is_active=True, is_authenticated=True):
        self.role = role
        self.is_active = is_active
        self.is_authenticated = is_authenticated


@pytest.mark.parametrize(
    ("role", "required", "allowed"),
    [
        ("CASHIER", ("CASHIER",), True),
        ("MANAGER", ("MANAGER",), True),
        ("ADMIN", ("ADMIN",), True),
        ("CASHIER", ("MANAGER",), False),
        ("CASHIER", ("ADMIN",), False),
        ("MANAGER", ("CASHIER",), False),
        ("MANAGER", ("ADMIN",), False),
        ("ADMIN", ("CASHIER",), False),
        ("ADMIN", ("MANAGER",), False),
        # The feature PRDs gate on "Manager/Admin", so the multi-role form is
        # the one services actually call.
        ("MANAGER", ("MANAGER", "ADMIN"), True),
        ("ADMIN", ("MANAGER", "ADMIN"), True),
        ("CASHIER", ("MANAGER", "ADMIN"), False),
    ],
)
def test_every_role_combination_is_allowed_or_refused(role, required, allowed):
    user = FakeUser(role)

    if allowed:
        assert require_role(user, *required) is None
    else:
        with pytest.raises(PermissionDenied):
            require_role(user, *required)


def test_require_role_with_no_roles_only_requires_an_active_account():
    assert require_role(FakeUser("CASHIER")) is None

    with pytest.raises(PermissionDenied):
        require_role(AnonymousUser())


@pytest.mark.parametrize("user", [None, AnonymousUser()], ids=["none", "anonymous"])
def test_unauthenticated_user_is_forbidden(user):
    with pytest.raises(PermissionDenied):
        require_role(user, "CASHIER")


@pytest.mark.parametrize("role", ["CASHIER", "MANAGER", "ADMIN"])
def test_archived_user_is_forbidden_whatever_the_role(role):
    with pytest.raises(PermissionDenied):
        require_role(FakeUser(role, is_active=False), role)


def test_archived_user_gets_403_not_401():
    # An archived account is refused with the permission envelope, not reported
    # as unauthenticated (§7). A 401 would invite a client to re-login.
    with pytest.raises(PermissionDenied) as raised:
        require_role(FakeUser(is_active=False), "CASHIER")

    response = exception_handler(raised.value, {})

    assert response is not None
    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_forbidden_renders_the_403_envelope():
    with pytest.raises(PermissionDenied) as raised:
        require_role(FakeUser("CASHIER"), "MANAGER")

    response = exception_handler(raised.value, {})

    assert response is not None
    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.data == {
        "error": {
            "code": "permission_denied",
            "message": "You are not allowed to do that.",
        }
    }
