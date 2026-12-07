"""The project's custom user model (docs/spec/users.md §1, ADR 0001).

`User` extends `AbstractUser`: `username`, `password`, `is_active`, `date_joined` and the auth
many-to-many tables come from Django. On top of that it carries the shop's identity, credential
and lockout columns. `is_staff` and `is_superuser` are **not** maintained here — the user services
derive them from `role` in the same transaction as the role change (spec §1, ADR 0001).

The PIN is stored twice on purpose (spec §8, decision U1): `pin_hash` is `make_password()` output
used to verify it, and `pin_fingerprint` is a deterministic HMAC-SHA256 so the database can enforce
"one PIN per active account" without ever comparing hashes. MySQL has no partial unique index, so
the guarded uniqueness lives on the generated `active_pin` column: the fingerprint while the
account is active, `NULL` once archived, and a unique index over it (NULLs repeat freely).

`UserAuditEntry` is the app's append-only history table (PRD §7): the shared `AuditBase` plus the
event category the trail view filters by and the client IP an authentication event came from.
"""

from typing import ClassVar

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Case, F, Value, When

from eixnpos.core.audit import AuditBase


class Role(models.TextChoices):
    """The only three roles (ADR 0001).

    Adding a fourth is a schema-and-UI change, never a runtime configuration change (ADR 0002).
    """

    CASHIER = "CASHIER", "Cashier"
    MANAGER = "MANAGER", "Manager"
    ADMIN = "ADMIN", "Admin"


class RoleField(models.CharField):
    """The spec's `enum(CASHIER,MANAGER,ADMIN)` column on MySQL (users.md §1).

    `CharField` would ship `varchar(n)` here; the closed set is a schema fact in the spec, so the
    database rejects anything outside the three roles even when the service layer is bypassed.
    """

    def db_type(self, connection):
        if connection.vendor != "mysql":
            return super().db_type(connection)
        values = ", ".join(f"'{value}'" for value in Role.values)
        return f"enum({values})"


class FingerprintField(models.CharField):
    """A fixed-width `char(n)` column; the SHA-256 fingerprint is exactly 64 characters (§1).

    Django's `CharField` is always `varchar(n)`; the spec's table says `char(64)`, so the staging
    column and the generated column that copies it are the same fixed-width type.
    """

    def db_type(self, connection):
        if connection.vendor != "mysql":
            return super().db_type(connection)
        return f"char({self.max_length})"


class User(AbstractUser):
    """A staff account: identity, role, credentials and lockout state (spec §1).

    Usernames are stored as typed and are case-insensitive because the table's
    `utf8mb4_0900_ai_ci` collation says so; a test asserts the collation rather than assuming it
    (spec §1, decision U2). Usernames are immutable after creation — the services refuse a rename
    and archiving is the correction path (PRD §1.4).
    """

    display_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=50, blank=True)
    role = RoleField(max_length=10, choices=Role.choices, default=Role.CASHIER)
    pin_hash = models.CharField(max_length=128)
    pin_fingerprint = FingerprintField(max_length=64, null=True, blank=True)
    # One fingerprint per active account. MySQL has no partial index; this generated column is
    # `NULL` for archived accounts, and repeated NULLs do not collide in the unique index.
    active_pin = models.GeneratedField(
        expression=Case(
            When(is_active=True, then=F("pin_fingerprint")),
            default=Value(None, output_field=FingerprintField(max_length=64, null=True)),
        ),
        output_field=FingerprintField(max_length=64, null=True),
        db_persist=True,
    )
    must_change_password = models.BooleanField(default=False)
    failed_attempts = models.SmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    version = models.IntegerField(default=1)
    last_sign_in = models.DateTimeField(null=True, blank=True)

    class Meta(AbstractUser.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # The spec's `active_pin` unique index: one PIN per active account, no partial index.
            models.UniqueConstraint(
                fields=["active_pin"],
                name="users_user_active_pin_uq",
            ),
        ]

    def __str__(self) -> str:
        return self.display_name


class UserAction(models.TextChoices):
    """The closed action vocabulary of an account's audit trail (PRD §7).

    Services pass a member of this enum rather than a free string, so the trail can be filtered
    and read back without guessing at spelling variants.
    """

    CREATED = "created", "Created"
    UPDATED = "updated", "Updated"
    ROLE_CHANGED = "role_changed", "Role changed"
    ARCHIVED = "archived", "Archived"
    RESTORED = "restored", "Restored"
    PASSWORD_RESET = "password_reset", "Password reset"
    PIN_RESET = "pin_reset", "PIN reset"
    FORCED_PASSWORD_CHANGE_COMPLETED = (
        "forced_password_change_completed",
        "Forced password change completed",
    )
    SELF_PASSWORD_CHANGE = "self_password_change", "Self password change"
    SELF_PIN_CHANGE = "self_pin_change", "Self PIN change"
    SIGN_IN = "sign_in", "Sign-in"
    SIGN_IN_FAILED = "sign_in_failed", "Sign-in failed"
    LOCKOUT_STARTED = "lockout_started", "Lockout started"
    LOCKOUT_CLEARED = "lockout_cleared", "Lockout cleared"
    APPROVAL_GRANTED = "approval_granted", "Approval granted"
    APPROVAL_REJECTED = "approval_rejected", "Approval rejected"


MASTER_CHANGE_ACTIONS = frozenset(
    {
        UserAction.CREATED,
        UserAction.UPDATED,
        UserAction.ROLE_CHANGED,
        UserAction.ARCHIVED,
        UserAction.RESTORED,
        UserAction.PASSWORD_RESET,
        UserAction.PIN_RESET,
        UserAction.FORCED_PASSWORD_CHANGE_COMPLETED,
        UserAction.SELF_PASSWORD_CHANGE,
        UserAction.SELF_PIN_CHANGE,
    }
)
"""PRD §7 "master change": a change an operator or the owner made to the account."""

AUTH_ACTIONS = frozenset(
    {
        UserAction.SIGN_IN,
        UserAction.SIGN_IN_FAILED,
        UserAction.LOCKOUT_STARTED,
        UserAction.LOCKOUT_CLEARED,
        UserAction.APPROVAL_GRANTED,
        UserAction.APPROVAL_REJECTED,
    }
)
"""PRD §7 "auth event": an authentication or approval fact attributed to a client IP."""

REASON_REQUIRED_ACTIONS = frozenset(
    {
        UserAction.ROLE_CHANGED,
        UserAction.ARCHIVED,
        UserAction.RESTORED,
        UserAction.PASSWORD_RESET,
        UserAction.PIN_RESET,
    }
)
"""PRD §7: a reason is mandatory for these actions, optional for identity edits."""

CREDENTIAL_FIELDS = frozenset(
    {
        "password",
        "pin",
        "pin_hash",
        "pin_fingerprint",
        "active_pin",
        "secret",
        "current_password",
        "current_pin",
        "new_password",
        "new_pin",
    }
)
"""A credential value or hash never becomes the field/value of an audit row (PRD §7)."""


class UserAuditEntry(AuditBase):
    """One immutable line of an account's history (PRD §7).

    `AuditBase` supplies actor, at, action, field, old and new value and reason; this table adds
    the two facts the PRD names on top of that: the `category` the trail view filters by and the
    `client_ip` an authentication event is attributed to. The subject FK is `PROTECT`, so a user
    with history cannot be hard-deleted — accounts are archived, never removed (PRD §1.5).
    """

    class Category(models.TextChoices):
        MASTER = "MASTER", "Master change"
        AUTH = "AUTH", "Auth event"

    subject = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="audit_entries",
        help_text="The account this entry is about.",
    )
    # A master change is the default: a service recording an account edit names no category.
    category = models.CharField(max_length=10, choices=Category.choices, default=Category.MASTER)
    # `null` is the domain meaning — a master change has no client IP — so the column is
    # deliberately nullable, exactly as the shared audit base does for its nullable columns.
    client_ip = models.GenericIPAddressField(
        null=True,
        blank=True,
        help_text="The client the auth event came from; null for master changes.",
    )

    @classmethod
    def record(  # type: ignore[override]
        cls,
        actor,
        action: str,
        subject: User,
        changes: dict[str, tuple[object, object]] | None = None,
        reason: str | None = None,
        *,
        category: str | None = None,
        client_ip: str | None = None,
    ) -> list[UserAuditEntry]:
        """Write the history of one account event, inside the caller's transaction.

        Extends `AuditBase.record` with the users.md §7 policy, enforced here at the table
        boundary so no caller can write a row the trail view cannot categorise:

        - the category defaults to a master change and must match the action's family;
        - a reason is mandatory for the actions the PRD names and forbidden on auth events;
        - a client IP belongs to auth events only;
        - credential material is never a changed field — a reset is a row-level entry that
          names who reset it and when, never what it was set to.

        Row-per-changed-field, text values and append-only behaviour are inherited unchanged.
        """
        category = cls.Category.MASTER if category is None else category
        if category == cls.Category.MASTER:
            if action not in MASTER_CHANGE_ACTIONS:
                raise ValueError(f"{action!r} is not a master-change action (PRD §7)")
            if client_ip is not None:
                raise ValueError("only auth events carry a client IP (PRD §7)")
            if reason is None and action in REASON_REQUIRED_ACTIONS:
                raise ValueError(f"a reason is required for {action!r} (PRD §7)")
        elif category == cls.Category.AUTH:
            if action not in AUTH_ACTIONS:
                raise ValueError(f"{action!r} is not an auth action (PRD §7)")
            if reason is not None:
                raise ValueError("auth events carry no reason (PRD §7)")
        else:
            raise ValueError(f"unknown audit category {category!r} (PRD §7)")

        if changes and CREDENTIAL_FIELDS.intersection(changes):
            raise ValueError("credential values and hashes are never audited (PRD §7)")

        if changes:
            entries = [
                cls(
                    actor=actor,
                    action=action,
                    subject=subject,
                    field=field,
                    old_value=None if old is None else str(old),
                    new_value=None if new is None else str(new),
                    reason=reason,
                    category=category,
                    client_ip=client_ip,
                )
                for field, (old, new) in changes.items()
            ]
        else:
            entries = [
                cls(
                    actor=actor,
                    action=action,
                    subject=subject,
                    field=None,
                    old_value=None,
                    new_value=None,
                    reason=reason,
                    category=category,
                    client_ip=client_ip,
                )
            ]
        for entry in entries:
            entry.save()
        return entries
