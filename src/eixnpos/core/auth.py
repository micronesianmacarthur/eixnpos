"""The single authorisation helper (docs/spec/core.md §6)."""

from rest_framework.exceptions import PermissionDenied


def require_role(user, *roles: str) -> None:
    """Raise ``PermissionDenied`` unless ``user`` is an active account in ``roles``.

    Unauthenticated and archived users are refused with the 403 envelope, never
    401 (core.md §6, §7). Roles are the `users.User.role` values (`CASHIER`,
    `MANAGER`, `ADMIN`); passing none requires only a signed-in, active account.
    There is no `has_perm` path and no second helper (ADR 0002).
    """
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        raise PermissionDenied
    if roles and getattr(user, "role", None) not in roles:
        raise PermissionDenied
