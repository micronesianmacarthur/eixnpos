"""The authentication and session API (users.md §4, the `/api/auth/*` rows).

Five thin views. They parse the request, call the service that owns the rule, and shape the
answer; the session itself is established and ended by `users.sessions`, so nothing here touches
`request.session` directly and the middleware sees exactly what the login view left behind.

Sign-in answers one generic 401 for a wrong secret, an unknown username and an archived account
(PRD §3.1): the only distinguishable failure is a lockout, which the PRD itself requires to say
how long the wait is. A locked account is 429, never 403 (decision U3).
"""

from __future__ import annotations

from typing import ClassVar

from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import errors, serializers, services, sessions


class LoginView(APIView):
    """POST `/api/auth/login` — `{username, secret}`; starts the session (PRD §3.1, §3.2).

    The response also sets the CSRF cookie: the SPA signs in with a POST and has no token yet,
    so the first state-changing request after sign-in would otherwise fail.
    """

    authentication_classes: ClassVar[list] = []
    permission_classes: ClassVar[list] = [AllowAny]

    @method_decorator(ensure_csrf_cookie)
    def post(self, request):
        form = serializers.LoginSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user, reason = services.authenticate(
            form.validated_data["username"],
            form.validated_data["secret"],
            client_ip=sessions.client_ip(request),
        )
        if reason == services.AUTH_LOCKED:
            raise errors.locked(user.locked_until)
        if reason != services.AUTH_OK:
            raise errors.invalid_credentials()

        sessions.sign_in(request, user)
        return Response(
            {
                "user": serializers.MeSerializer(user).data,
                "must_change_password": user.must_change_password,
                "landing": sessions.landing_path(user),
            }
        )


class LogoutView(APIView):
    """POST `/api/auth/logout` — ends the session server-side (PRD §3.5)."""

    def post(self, request):
        sessions.sign_out(request)
        return Response(status=204)


class MeView(APIView):
    """GET `/api/auth/me` — identity, role and the forced-change flag (users.md §4)."""

    def get(self, request):
        return Response(serializers.MeSerializer(request.user).data)


class PasswordChangeView(APIView):
    """POST `/api/auth/password` — `{current, new}`; the one route the flag leaves open (§3.6)."""

    def post(self, request):
        form = serializers.PasswordChangeSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = services.change_own_password(
            request.user,
            form.validated_data["current"],
            form.validated_data["new"],
        )
        sessions.refresh_session_auth(request, user)
        return Response(serializers.MeSerializer(user).data)


class PinChangeView(APIView):
    """POST `/api/auth/pin` — `{current_password, new_pin}` (PRD §3.7)."""

    def post(self, request):
        form = serializers.PinChangeSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = services.change_own_pin(
            request.user,
            form.validated_data["current_password"],
            form.validated_data["new_pin"],
        )
        return Response(serializers.MeSerializer(user).data)
