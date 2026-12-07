"""Server-side validation for the users app (PRD users.md §8).

Two kinds of rule live here, and they fail differently on purpose:

* **Input rules** raise DRF ``ValidationError`` with the offending field, so the shared
  handler answers ``400 validation_error`` and the SPA can put the message beside the
  input. Client-side validation may mirror the wording; this module is the control.
* **State rules** raise the domain errors from `users.errors` — ``409`` when the record
  changed underneath the caller, ``403`` when the actor's authority is insufficient —
  so a refusal is distinguishable in logs and in the UI.

Nothing here writes. Services (§2), authentication (§3) and approval (§4) call these
checks before opening their transaction; a rule that must observe locked rows
(`assert_not_last_active_admin`) documents that requirement on itself.
"""

from __future__ import annotations

import re
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email as django_validate_email
from rest_framework.exceptions import ValidationError

from eixnpos.apps.users import errors
from eixnpos.apps.users.models import Role, User

USERNAME_MIN = 3
USERNAME_MAX = 150
DISPLAY_NAME_MAX = 150
EMAIL_MAX = 254
PHONE_MAX = 50
REASON_MAX = 500
PASSWORD_MIN = 8

#: A PIN is ASCII digits only — `str.isdigit()` would also accept ٠١٢٣, which MySQL
#: and a numeric keypad do not agree on, so the bound is spelled out (PRD §1.1, §8).
PIN_RE = re.compile(r"\A[0-9]{4,6}\Z")
_SPACE_RE = re.compile(r"\s")


def _invalid(field: str, message: str) -> ValidationError:
    """A 400 field error in the shape the envelope renders as ``error.fields``."""
    return ValidationError({field: [message]})


def clean_username(value: Any) -> str:
    """The username as typed: 3-150 characters and no whitespace (PRD §1.1).

    Case is preserved; uniqueness is case-insensitive and is checked separately
    (`assert_username_available`) because it needs the database.
    """
    if value is None or value == "":
        raise _invalid("username", "Enter a username.")
    username = str(value)
    if _SPACE_RE.search(username):
        raise _invalid("username", "A username cannot contain spaces.")
    if not USERNAME_MIN <= len(username) <= USERNAME_MAX:
        raise _invalid(
            "username",
            f"A username must be {USERNAME_MIN} to {USERNAME_MAX} characters.",
        )
    return username


def clean_display_name(value: Any) -> str:
    """Required, trimmed and uppercased on entry (PRD §1.1, base.md input convention)."""
    if value is None:
        raise _invalid("display_name", "Enter a display name.")
    display_name = str(value).strip().upper()
    if not display_name:
        raise _invalid("display_name", "Enter a display name.")
    if len(display_name) > DISPLAY_NAME_MAX:
        raise _invalid(
            "display_name",
            f"A display name must be {DISPLAY_NAME_MAX} characters or fewer.",
        )
    return display_name


def clean_email(value: Any) -> str:
    """Optional email; validated when present, case preserved (PRD §1.1)."""
    if value is None:
        return ""
    email = str(value).strip()
    if not email:
        return ""
    if len(email) > EMAIL_MAX:
        raise _invalid("email", f"An email address must be {EMAIL_MAX} characters or fewer.")
    try:
        django_validate_email(email)
    except DjangoValidationError as exc:
        raise _invalid("email", "Enter a valid email address.") from exc
    return email


def clean_phone(value: Any) -> str:
    """Optional free text, bounded by the column (PRD §1.1)."""
    if value is None:
        return ""
    phone = str(value).strip()
    if len(phone) > PHONE_MAX:
        raise _invalid("phone", f"A phone number must be {PHONE_MAX} characters or fewer.")
    return phone


def clean_role(value: Any) -> str:
    """Exactly one of the three roles (ADR 0001); a fourth is a code change, not input."""
    role = "" if value is None else str(value)
    if role not in Role.values:
        raise _invalid("role", "Choose a valid role.")
    return role


def clean_pin(value: Any) -> str:
    """4-6 ASCII digits, as a string so a leading zero survives (PRD §1.1, §8)."""
    if not isinstance(value, str) or not PIN_RE.fullmatch(value):
        raise _invalid("pin", "A PIN must be 4 to 6 digits.")
    return value


def clean_password(
    value: Any,
    *,
    username: str | None = None,
    previous: str | None = None,
    field: str = "password",
) -> str:
    """The password policy: ≥ 8 characters, not the username, not the previous one.

    ``field`` lets the same rule answer on ``password``, ``new`` or ``new_password``
    without duplicating it. Passwords are not trimmed — spaces are legitimate.
    """
    if not isinstance(value, str) or not value:
        raise _invalid(field, "Enter a password.")
    if len(value) < PASSWORD_MIN:
        raise _invalid(field, f"A password must be at least {PASSWORD_MIN} characters.")
    if username and value.lower() == username.lower():
        raise _invalid(field, "A password cannot be the username.")
    if previous is not None and value == previous:
        raise _invalid(field, "A password cannot be the previous password.")
    return value


def clean_reason(value: Any, *, required: bool = True) -> str:
    """A reason is required for dangerous actions and bounded by the audit column.

    PRD §7: role changes, archive/restore and credential resets require one; display
    name and contact edits do not. ``required=False`` allows an omitted reason while
    still rejecting a too-long one.
    """
    reason = "" if value is None else str(value).strip()
    if not reason:
        if required:
            raise _invalid("reason", "A reason is required.")
        return ""
    if len(reason) > REASON_MAX:
        raise _invalid("reason", f"A reason must be {REASON_MAX} characters or fewer.")
    return reason


def assert_username_available(username: str, *, exclude_pk: int | None = None) -> None:
    """400 unless no account — active or archived — holds this username.

    Usernames are reserved forever (PRD §1.5), so the filter deliberately has no
    ``is_active`` clause. The table's case-insensitive collation and unique index stay
    the final authority; this is the friendly error before the write (PRD §9).
    """
    matches = User.objects.filter(username__iexact=username)
    if exclude_pk is not None:
        matches = matches.exclude(pk=exclude_pk)
    if matches.exists():
        raise _invalid("username", "This username is already taken.")


def assert_pin_available(pin_fingerprint: str | None, *, exclude_pk: int | None = None) -> None:
    """409 ``pin_in_use`` when an active account already carries this fingerprint.

    Only active accounts collide: ``active_pin`` is NULL once archived, which is how an
    archived account releases its PIN (users.md §1, decision U1). ``exclude_pk`` lets a
    user keep their own PIN while changing something else.
    """
    if not pin_fingerprint:
        return
    matches = User.objects.filter(active_pin=pin_fingerprint)
    if exclude_pk is not None:
        matches = matches.exclude(pk=exclude_pk)
    if matches.exists():
        raise errors.pin_in_use()


def assert_username_unmodified(target: Any, submitted: Any) -> None:
    """400: usernames are set at creation and never changed (PRD §1.4).

    A mistyped username is corrected by archiving the account and creating another, so
    even a case-only difference is refused — the username as typed is what every sale,
    stock movement and audit row already records. ``submitted=None`` means the edit did
    not send the field, which is not a rename.
    """
    if submitted is None:
        return
    if str(submitted) != target.username:
        raise _invalid("username", "The username cannot be changed.")


def assert_not_self_role_change(actor: Any, target: Any) -> None:
    """403: nobody may change their own role (PRD §2.4)."""
    if actor.pk is not None and actor.pk == target.pk:
        raise errors.self_role_change_forbidden()


def assert_not_self_archive(actor: Any, target: Any) -> None:
    """403: nobody may archive their own account (PRD §1.5, §2.4)."""
    if actor.pk is not None and actor.pk == target.pk:
        raise errors.self_archive_forbidden()


def assert_can_manage_account(actor: Any, target: Any) -> None:
    """A manager acts on cashier/manager accounts only; an admin acts on any (PRD §2.3)."""
    if actor.role == Role.ADMIN:
        return
    if target.role == Role.ADMIN:
        raise errors.authority_exceeded("Only an admin can manage an admin account.")
    if actor.role == Role.MANAGER:
        return
    raise errors.authority_exceeded()


def assert_can_assign_role(actor: Any, role: str) -> None:
    """A manager may move accounts between cashier and manager, never to admin (PRD §2.3)."""
    if actor.role == Role.ADMIN:
        return
    if role == Role.ADMIN:
        raise errors.authority_exceeded("Only an admin can grant the admin role.")
    if actor.role == Role.MANAGER:
        return
    raise errors.authority_exceeded("You do not have authority to change roles.")


def assert_active(target: Any) -> None:
    """409: an archived account is read-only until restored (PRD §1.5, §8)."""
    if not target.is_active:
        raise errors.archived_user()


def assert_not_last_active_admin(target: Any, *, new_role: str | None = None) -> None:
    """409 when this change would leave no active admin (PRD §2.5, §9).

    Must run inside the caller's transaction: the check locks every active admin row
    with ``SELECT … FOR UPDATE`` so two concurrent demotions cannot both count two
    admins and both succeed. Passing ``new_role=ADMIN`` is a no-op — the target stays
    an admin.
    """
    if target.pk is None or target.role != Role.ADMIN or not target.is_active:
        return
    if new_role == Role.ADMIN:
        return
    admins = User.objects.select_for_update().filter(role=Role.ADMIN, is_active=True)
    if admins.count() <= 1:
        raise errors.last_active_admin()


def assert_approver_eligible(actor: Any, approver: Any) -> None:
    """An approver is an active manager/admin other than the actor (PRD §4.2, §4.6).

    Raises the most specific 403 first so the modal can say why: self-approval,
    archived account, then insufficient role. No session is created or destroyed here.
    """
    if actor.pk is not None and actor.pk == approver.pk:
        raise errors.approver_is_actor()
    if not approver.is_active:
        raise errors.approver_archived()
    if approver.role not in (Role.MANAGER, Role.ADMIN):
        raise errors.approver_role()
