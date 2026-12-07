"""Request and response shapes for the users API: authentication (§3) and staff screens (§5).

The serializers parse and shape; the services decide. Nothing here re-implements a rule that
`users.services` or `users.validation` already owns, so a credential failure reads the same
whether it came through the API, a management command or another app. That is also why the
write serializers do not bound lengths the validators own: a too-long username must answer the
validator's sentence, not Django REST Framework's generic one (PRD §8).

Credentials are `write_only` and deliberately not trimmed: a password may legitimately begin or
end with a space, and the sign-in form must not silently change what the operator typed.

The staff shapes follow PRD §5 column by column. The list omits credential and lockout state so
it cannot render them by accident; the detail reports credentials as *state* — when each was
last set and by whom — because a value has never been stored anywhere recoverable (§7).
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import ClassVar

from django.utils import timezone
from rest_framework import serializers

from . import audit
from .models import User, UserAuditEntry


class LoginSerializer(serializers.Serializer):
    """`{username, secret}` — one field for the password or, where allowed, the PIN (§4)."""

    username = serializers.CharField(max_length=150, allow_blank=True)
    secret = serializers.CharField(
        max_length=256, allow_blank=True, trim_whitespace=False, write_only=True
    )


class PasswordChangeSerializer(serializers.Serializer):
    """`{current, new}` for the change screen and My account (PRD §3.6, §3.7)."""

    current = serializers.CharField(max_length=256, trim_whitespace=False, write_only=True)
    new = serializers.CharField(max_length=256, trim_whitespace=False, write_only=True)


class PinChangeSerializer(serializers.Serializer):
    """`{current_password, new_pin}` — confirmation is the password, never the PIN (§2)."""

    current_password = serializers.CharField(max_length=256, trim_whitespace=False, write_only=True)
    new_pin = serializers.CharField(max_length=6, trim_whitespace=False, write_only=True)


class MeSerializer(serializers.ModelSerializer):
    """The identity, role and forced-change flag `/api/auth/me` reports (users.md §4)."""

    class Meta:
        model = User
        fields = ("id", "username", "display_name", "role", "must_change_password")


# ------------------------------------------------------------------------------- staff screens


class StaffListSerializer(serializers.ModelSerializer):
    """One staff-list row (PRD §5.1): identity, role, status, contact and last sign-in.

    PIN, password and lockout state are deliberately absent: the list must never render them,
    and a field that is not here cannot leak into a response by accident. `status` is a word
    rather than `is_active`, because the badge and its text are the screen's whole signal —
    colour is never the only one (frontend.md §7).
    """

    status = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            "id",
            "display_name",
            "username",
            "role",
            "status",
            "email",
            "phone",
            "last_sign_in",
            "version",
        )

    def get_status(self, obj: User) -> str:
        return "ACTIVE" if obj.is_active else "ARCHIVED"


class StaffDetailSerializer(StaffListSerializer):
    """The user-detail cards (PRD §5.2): identity, credential state and lockout state.

    `updated` is the newest master-change row's timestamp — the `User` table has no
    `updated_at` column (spec §1) and the trail is the authoritative record of changes. The
    credential card reports what the PRD asks for and nothing more: "set", when it was last
    set, who set it, the forced-change flag, and the lockout with its remaining time. No value
    or hash is readable, so there is none to redact.
    """

    created = serializers.DateTimeField(source="date_joined", read_only=True)
    updated = serializers.SerializerMethodField()
    credentials = serializers.SerializerMethodField()

    class Meta(StaffListSerializer.Meta):
        fields = (*StaffListSerializer.Meta.fields, "created", "updated", "credentials")

    def get_updated(self, obj: User) -> str:
        return _iso(audit.last_master_change_at(obj) or obj.date_joined)

    def get_credentials(self, obj: User) -> dict:
        summary = audit.credential_summary(obj)
        now = timezone.now()
        locked = obj.locked_until is not None and obj.locked_until > now
        return {
            "password": self._credential(summary["password"], obj),
            "pin": self._credential(summary["pin"], obj),
            "must_change_password": obj.must_change_password,
            "lockout": {
                "locked": locked,
                "locked_until": _iso(obj.locked_until) if locked else None,
                "minutes_remaining": _minutes_remaining(obj.locked_until, now) if locked else None,
            },
        }

    def _credential(self, entry: UserAuditEntry | None, obj: User) -> dict:
        """One credential's state from its newest reset/self-change row, never its value."""
        if entry is None:
            return {"set": True, "changed_at": None, "changed_by": None}
        actor = entry.actor
        return {
            "set": True,
            "changed_at": _iso(entry.at),
            "changed_by": {
                "id": actor.pk,
                "display_name": actor.display_name,
                "username": actor.username,
                "self": actor.pk == obj.pk,
            },
        }


class UserCreateSerializer(serializers.Serializer):
    """The New user form's fields (PRD §1.2); `users.services.create_user` owns every rule.

    `must_change_password` is not a field: the spec sets it whenever someone else chooses the
    password (users.md §2, PRD §3.6), so a switch that could contradict that would only let a
    caller weaken the rule.
    """

    username = serializers.CharField(allow_blank=True, trim_whitespace=False)
    display_name = serializers.CharField(allow_blank=True, required=False)
    role = serializers.CharField(max_length=10, allow_blank=True, required=False)
    email = serializers.CharField(allow_blank=True, required=False)
    phone = serializers.CharField(allow_blank=True, required=False)
    password = serializers.CharField(allow_blank=True, required=False, trim_whitespace=False)
    pin = serializers.CharField(allow_blank=True, required=False, trim_whitespace=False)


class UserUpdateSerializer(serializers.Serializer):
    """An identity edit: display name, email, phone and the version token (PRD §1.3, §9).

    The username is accepted only so a submitted one is refused with a field error instead of
    being silently dropped — it is immutable after creation (PRD §1.4). Role and credentials
    have their own endpoints because they require a reason, the authority matrix or the
    current password; sending them here is refused rather than quietly ignored.
    """

    username = serializers.CharField(allow_blank=True, required=False, trim_whitespace=False)
    display_name = serializers.CharField(allow_blank=True, required=False)
    email = serializers.CharField(allow_blank=True, required=False)
    phone = serializers.CharField(allow_blank=True, required=False)
    version = serializers.IntegerField()

    _OWN_ENDPOINT: ClassVar[dict[str, str]] = {
        "role": "Use the role endpoint to change a role.",
        "password": "Use reset-password to reset a password.",
        "pin": "Use reset-pin to reset a PIN.",
    }

    def validate(self, attrs: dict) -> dict:
        refusals = {
            field: [message]
            for field, message in self._OWN_ENDPOINT.items()
            if field in self.initial_data
        }
        if refusals:
            raise serializers.ValidationError(refusals)
        return attrs


class RoleChangeSerializer(serializers.Serializer):
    """`{role, reason}` — reasons are the service's rule (PRD §7), not repeated here."""

    role = serializers.CharField(max_length=10, allow_blank=True)
    reason = serializers.CharField(allow_blank=True, required=False)


class ReasonSerializer(serializers.Serializer):
    """`{reason}` for archive and restore (PRD §1.5, §1.6).

    Blank is passed through so `users.validation.clean_reason` answers "A reason is required."
    — one wording for the form wherever the refusal is raised.
    """

    reason = serializers.CharField(allow_blank=True, required=False)


class PasswordResetSerializer(serializers.Serializer):
    """`{value, reason}` — the response never echoes the value (users.md §4)."""

    value = serializers.CharField(allow_blank=True, trim_whitespace=False)
    reason = serializers.CharField(allow_blank=True, required=False)


class PinResetSerializer(serializers.Serializer):
    """`{value, reason}`; the PIN is validated by the service (4-6 digits, unique, §1.1)."""

    value = serializers.CharField(allow_blank=True, trim_whitespace=False)
    reason = serializers.CharField(allow_blank=True, required=False)


class AuditActorSerializer(serializers.ModelSerializer):
    """Who performed an audited action; `status` lets an archived actor render as such.

    PRD §5.4 keeps archived accounts resolvable, and the actor of an old row is exactly such an
    account; the screen renders "Display name (archived)" from this status.
    """

    status = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ("id", "display_name", "username", "status")

    def get_status(self, obj: User) -> str:
        return "ACTIVE" if obj.is_active else "ARCHIVED"


class UserAuditEntrySerializer(serializers.ModelSerializer):
    """One trail row (PRD §7, §5.4), read-only. Values are text; credentials were never stored."""

    actor = AuditActorSerializer(read_only=True)

    class Meta:
        model = UserAuditEntry
        fields = (
            "id",
            "at",
            "actor",
            "category",
            "action",
            "field",
            "old_value",
            "new_value",
            "reason",
            "client_ip",
        )


def _iso(value: datetime | None) -> str | None:
    """One timestamp as the API's ISO-8601 string; ``None`` stays ``None``."""
    if value is None:
        return None
    return serializers.DateTimeField().to_representation(value)


def _minutes_remaining(locked_until: datetime, now: datetime) -> int:
    """Whole minutes until the lock clears, rounded up so 30 seconds never reads "0"."""
    return max(1, math.ceil((locked_until - now).total_seconds() / 60))
