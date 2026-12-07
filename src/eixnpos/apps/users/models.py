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
"""

from typing import ClassVar

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Case, F, Value, When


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
        values = ",".join(f"'{value}'" for value in Role.values)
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
