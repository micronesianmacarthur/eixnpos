"""The users domain's stable refusal codes, statuses and messages (PRD users.md §8).

Every error raised here travels through `eixnpos.core.errors.exception_handler`, so an
endpoint returns the one API envelope (docs/spec/README.md §6)::

    {"error": {"code": "pin_in_use", "message": "…", "fields": {…}?}}

The codes are part of the contract — the SPA branches on them, and the spec pins three
of them by name (`pin_in_use`, `locked`, `must_change_password`). Messages that the PRD
quotes verbatim are reproduced exactly; the rest state the rule and never leak whose
PIN collided or which part of a credential failed.

Builders return the exception; callers `raise` it. That keeps services free to choose
the condition while this module owns the wire shape.
"""

from __future__ import annotations

import math
from datetime import datetime

from django.utils import timezone
from rest_framework import status

from eixnpos.core.errors import BusinessRule

# Codes are API surface: snake_case, stable, never reused for a different rule.
PIN_IN_USE = "pin_in_use"
LAST_ACTIVE_ADMIN = "last_active_admin"
LOCKED = "locked"
MUST_CHANGE_PASSWORD = "must_change_password"
SELF_ACTION_FORBIDDEN = "self_action_forbidden"
AUTHORITY_EXCEEDED = "authority_exceeded"
ARCHIVED_USER = "archived_user"
VERSION_CONFLICT = "version_conflict"
APPROVER_INELIGIBLE = "approver_ineligible"
INVALID_CREDENTIALS = "invalid_credentials"
NOT_AUTHENTICATED = "not_authenticated"
SESSION_EXPIRED = "session_expired"

#: PRD §3.4 names the two session endings; the messages keep its wording.
SESSION_ENDED_MESSAGE = "Your session has ended. Sign in again."
SESSION_ABSOLUTE_MESSAGE = "Your session reached its 12-hour limit. Sign in again."


def pin_in_use() -> BusinessRule:
    """409: another active account already uses this PIN (users.md §2, §8).

    The message must not say whose PIN it is, so it never names the holder.
    """
    return BusinessRule(
        PIN_IN_USE,
        "That PIN is already in use. Choose another PIN.",
        status_code=status.HTTP_409_CONFLICT,
    )


def last_active_admin() -> BusinessRule:
    """409: demoting or archiving the only active admin (PRD §2.5; users.md §7)."""
    return BusinessRule(
        LAST_ACTIVE_ADMIN,
        "This is the last active admin — promote another admin first.",
        status_code=status.HTTP_409_CONFLICT,
    )


def locked(locked_until: datetime | None = None, *, now: datetime | None = None) -> BusinessRule:
    """429: the account is inside a lockout window (users.md §3, decision U3).

    ``429`` rather than ``403`` is deliberate: a lockout is state that clears itself,
    not a permission refusal. Remaining minutes are rounded up so a 30-second wait
    reads "1 minute", never "0 minutes".
    """
    if locked_until is None:
        message = "This account is locked."
    else:
        remaining = (locked_until - (now or timezone.now())).total_seconds()
        minutes = max(1, math.ceil(remaining / 60))
        unit = "minute" if minutes == 1 else "minutes"
        message = f"This account is locked. Try again in {minutes} {unit}."
    return BusinessRule(LOCKED, message, status_code=status.HTTP_429_TOO_MANY_REQUESTS)


def must_change_password() -> BusinessRule:
    """403: the global forced-change gate (users.md §7; PRD §3.6, decision U4)."""
    return BusinessRule(
        MUST_CHANGE_PASSWORD,
        "You must change your password before continuing.",
        status_code=status.HTTP_403_FORBIDDEN,
    )


def self_role_change_forbidden() -> BusinessRule:
    """403: nobody, admin included, may change their own role (PRD §2.4)."""
    return BusinessRule(
        SELF_ACTION_FORBIDDEN,
        "You cannot change your own role.",
        status_code=status.HTTP_403_FORBIDDEN,
    )


def self_archive_forbidden() -> BusinessRule:
    """403: nobody may archive their own account (PRD §1.5, §2.4)."""
    return BusinessRule(
        SELF_ACTION_FORBIDDEN,
        "You cannot archive your own account.",
        status_code=status.HTTP_403_FORBIDDEN,
    )


def authority_exceeded(
    message: str = "You do not have authority over this account.",
) -> BusinessRule:
    """403: the actor's role does not reach the target or the requested role (PRD §2.3)."""
    return BusinessRule(AUTHORITY_EXCEEDED, message, status_code=status.HTTP_403_FORBIDDEN)


def archived_user() -> BusinessRule:
    """409: archived accounts are read-only until restored (PRD §1.5, §8)."""
    return BusinessRule(
        ARCHIVED_USER,
        "This account is archived. Restore it before changing it.",
        status_code=status.HTTP_409_CONFLICT,
    )


def version_conflict() -> BusinessRule:
    """409: an edit raced another writer; the form's version token is stale (PRD §9)."""
    return BusinessRule(
        VERSION_CONFLICT,
        "This account was updated by someone else — reload and retry.",
        status_code=status.HTTP_409_CONFLICT,
    )


def approver_is_actor() -> BusinessRule:
    """403: a user cannot approve their own action (PRD §4.2, §4.6)."""
    return BusinessRule(
        APPROVER_INELIGIBLE,
        "You cannot approve your own action.",
        status_code=status.HTTP_403_FORBIDDEN,
    )


def approver_archived() -> BusinessRule:
    """403: an archived account cannot approve (PRD §4.2)."""
    return BusinessRule(
        APPROVER_INELIGIBLE,
        "This account cannot approve — it is archived.",
        status_code=status.HTTP_403_FORBIDDEN,
    )


def approver_role() -> BusinessRule:
    """403: only an active manager or admin may approve (PRD §4.2)."""
    return BusinessRule(
        APPROVER_INELIGIBLE,
        "Only an active manager or admin can approve.",
        status_code=status.HTTP_403_FORBIDDEN,
    )


def approver_credentials() -> BusinessRule:
    """403: the approval modal's username or PIN did not match (PRD §4.3, §4.6).

    Deliberately not `401 invalid_credentials`: the operator is signed in and the modal
    failure must be inline (frontend.md §4 returns to `/login` on any 401). One code covers
    every refusal in the modal so the sale screen has a single branch; the message stays
    generic and never says whether the account exists.
    """
    return BusinessRule(
        APPROVER_INELIGIBLE,
        "Username or PIN is incorrect.",
        status_code=status.HTTP_403_FORBIDDEN,
    )


def invalid_credentials() -> BusinessRule:
    """401: one generic sign-in failure, identical for every cause (PRD §3.1).

    Deliberately a plain ``BusinessRule`` rather than DRF's ``AuthenticationFailed``: DRF
    downgrades an authentication exception to ``403`` when the view has no authenticator able
    to send a ``WWW-Authenticate`` challenge, and session authentication sends none. The
    sign-in endpoint must answer ``401`` (users.md §7), so the status is set here instead.
    """
    return BusinessRule(
        INVALID_CREDENTIALS,
        "Username or secret is incorrect.",
        status_code=status.HTTP_401_UNAUTHORIZED,
    )


def not_authenticated(
    message: str = "Authentication credentials were not provided.",
) -> BusinessRule:
    """401: an API request arrived without a session (users.md §3, middleware step 1).

    The code and message match DRF's own, so a request refused by the session middleware
    is shaped exactly like one refused by a view's permission class.
    """
    return BusinessRule(NOT_AUTHENTICATED, message, status_code=status.HTTP_401_UNAUTHORIZED)


def session_expired(message: str = SESSION_ENDED_MESSAGE) -> BusinessRule:
    """401: the session is over — its idle window ran out or a manager archived the account.

    The absolute 12-hour cap passes its own message; every other ending shares one, because
    once the session row is gone the cookie is the only evidence left and it cannot say which
    window closed it (users.md §3, middleware step 2).
    """
    return BusinessRule(SESSION_EXPIRED, message, status_code=status.HTTP_401_UNAUTHORIZED)
