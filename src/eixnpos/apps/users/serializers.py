"""Request and response shapes for the authentication API (users.md §4).

The serializers parse; the services decide. Nothing here re-implements a rule that
`users.services` or `users.validation` already owns, so a credential failure reads the same
whether it came through the API, a management command or another app.

Credentials are `write_only` and deliberately not trimmed: a password may legitimately begin or
end with a space, and the sign-in form must not silently change what the operator typed.
"""

from __future__ import annotations

from rest_framework import serializers

from .models import User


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
