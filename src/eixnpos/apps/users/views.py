"""The users API: authentication and sessions (§3) and the staff screens' endpoints (§5).

Every view is thin: it checks the caller's role, parses the request with a serializer, calls the
service that owns the rule, and shapes the answer. The session itself is established and ended by
`users.sessions`, so nothing here touches `request.session` directly and the middleware sees
exactly what the login view left behind.

Sign-in answers one generic 401 for a wrong secret, an unknown username and an archived account
(PRD §3.1): the only distinguishable failure is a lockout, which the PRD itself requires to say
how long the wait is. A locked account is 429, never 403 (decision U3).

The staff endpoints are the screens' data contract, column for column (PRD §5): the list with
its search/filter/page parameters, the detail cards, the five dangerous actions and the
permission-gated trail. `require_role` here is only the first gate — the services re-check
authority against the target account, because hiding a control is not the control (PRD §2.2).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import ClassVar

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from eixnpos.core import pagination
from eixnpos.core.auth import require_role

from . import audit, errors, serializers, services, sessions, validation
from .models import Role, User, UserAuditEntry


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


# --------------------------------------------------------------------------------- staff screens

#: The staff area is Manager/Admin (PRD §5.1). A cashier's direct URL is a 403, not an empty list.
STAFF_ROLES = (Role.MANAGER.value, Role.ADMIN.value)


class StaffListView(APIView):
    """GET/POST `/api/users` — the staff list and the New user form (PRD §5.1, §1.2).

    The default body is the PRD's default view: active accounts, display name A-Z, 25 per page.
    Search (partial, case-insensitive, on username and display name), role and status are query
    parameters, and pagination is the shared §6 shape, so the screen can deep-link a filter and
    keep its pager. Creation sets `must_change_password` in the service; the creator cannot
    choose otherwise (users.md §2).
    """

    def get(self, request):
        require_role(request.user, *STAFF_ROLES)
        return Response(self._page(request))

    def post(self, request):
        require_role(request.user, *STAFF_ROLES)
        form = serializers.UserCreateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        user = services.create_user(
            request.user,
            username=data.get("username", ""),
            display_name=data.get("display_name", ""),
            password=data.get("password", ""),
            pin=data.get("pin", ""),
            role=data.get("role") or Role.CASHIER,
            email=data.get("email", ""),
            phone=data.get("phone", ""),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            serializers.StaffDetailSerializer(user).data, status=status.HTTP_201_CREATED
        )

    def _page(self, request) -> dict:
        staff = User.objects.all()
        search = request.query_params.get("search", "").strip()
        if search:
            staff = staff.filter(Q(username__icontains=search) | Q(display_name__icontains=search))

        role = request.query_params.get("role", "").strip()
        if role and role.lower() != "all":
            staff = staff.filter(role=validation.clean_role(role.upper()))

        status_filter = request.query_params.get("status", "active").strip().lower()
        if status_filter not in {"active", "archived", "all"}:
            raise ValidationError({"status": ["Choose active, archived or all."]})
        if status_filter != "all":
            staff = staff.filter(is_active=status_filter == "active")

        page, page_size = pagination.page_params(
            request.query_params.get("page"), request.query_params.get("page_size")
        )
        return pagination.paginate(
            staff.order_by("display_name", "username"),
            page=page,
            page_size=page_size,
            serialize=lambda user: serializers.StaffListSerializer(user).data,
        )


class StaffDetailView(APIView):
    """GET/PATCH `/api/users/{id}` — the detail page and its identity edit (PRD §5.2, §1.3).

    A manager may open an admin account's detail — it is visible in the staff list — but the
    services refuse every write on it, so the read does not imply an action. PATCH carries the
    `version` the form loaded and answers `409 version_conflict` when someone else saved first.
    """

    def get(self, request, pk):
        require_role(request.user, *STAFF_ROLES)
        return Response(serializers.StaffDetailSerializer(_target(pk)).data)

    def patch(self, request, pk):
        require_role(request.user, *STAFF_ROLES)
        form = serializers.UserUpdateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = services.update_user(request.user, _target(pk), **form.validated_data)
        return Response(serializers.StaffDetailSerializer(user).data)


class RoleChangeView(APIView):
    """POST `/api/users/{id}/role` — `{role, reason}`.

    The service owns the authority comparison and the last-active-admin rule; this view only
    parses and shapes.
    """

    def post(self, request, pk):
        require_role(request.user, *STAFF_ROLES)
        form = serializers.RoleChangeSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = services.set_role(
            request.user,
            _target(pk),
            form.validated_data["role"],
            reason=form.validated_data.get("reason"),
        )
        return Response(serializers.StaffDetailSerializer(user).data)


class ArchiveView(APIView):
    """POST `/api/users/{id}/archive` — `{reason}`; the account is archived, never deleted.

    The row and its history stay (PRD §1.5); the service kills the live sessions in the same
    transaction.
    """

    def post(self, request, pk):
        require_role(request.user, *STAFF_ROLES)
        form = serializers.ReasonSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = services.archive_user(
            request.user, _target(pk), reason=form.validated_data.get("reason")
        )
        return Response(serializers.StaffDetailSerializer(user).data)


class RestoreView(APIView):
    """POST `/api/users/{id}/restore` — `{reason}`; role and history unchanged (PRD §1.6)."""

    def post(self, request, pk):
        require_role(request.user, *STAFF_ROLES)
        form = serializers.ReasonSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = services.restore_user(
            request.user, _target(pk), reason=form.validated_data.get("reason")
        )
        return Response(serializers.StaffDetailSerializer(user).data)


class PasswordResetView(APIView):
    """POST `/api/users/{id}/reset-password` — `{value, reason}`; never echoes the value (§4)."""

    def post(self, request, pk):
        require_role(request.user, *STAFF_ROLES)
        form = serializers.PasswordResetSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = services.reset_credentials(
            request.user,
            _target(pk),
            "password",
            form.validated_data["value"],
            reason=form.validated_data.get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(serializers.StaffDetailSerializer(user).data)


class PinResetView(APIView):
    """POST `/api/users/{id}/reset-pin` — `{value, reason}`; never echoes the value (§4)."""

    def post(self, request, pk):
        require_role(request.user, *STAFF_ROLES)
        form = serializers.PinResetSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = services.reset_credentials(
            request.user,
            _target(pk),
            "pin",
            form.validated_data["value"],
            reason=form.validated_data.get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(serializers.StaffDetailSerializer(user).data)


class UserAuditView(APIView):
    """GET `/api/users/{id}/audit` — the read-only trail, newest first (PRD §5.4, §7).

    The role gate lives in `users.audit.audit_entries_for` so the rule has one home: an admin
    reads any account's trail, a manager reads cashier and manager trails only, a cashier reads
    none. `category` filters master changes from auth events, and `date_from`/`date_to` are
    inclusive UTC days — the shop timezone is an `app_settings` fact this app does not own yet,
    so the range is documented as UTC rather than guessed from a browser clock.
    """

    def get(self, request, pk):
        subject = _target(pk)
        entries = audit.audit_entries_for(
            request.user, subject, category=_audit_category(request.query_params.get("category"))
        )
        start = _day_boundary(request.query_params.get("date_from"), "date_from")
        end = _day_boundary(request.query_params.get("date_to"), "date_to", next_day=True)
        if start is not None:
            entries = entries.filter(at__gte=start)
        if end is not None:
            entries = entries.filter(at__lt=end)

        page, page_size = pagination.page_params(
            request.query_params.get("page"), request.query_params.get("page_size")
        )
        return Response(
            pagination.paginate(
                entries,
                page=page,
                page_size=page_size,
                serialize=lambda entry: serializers.UserAuditEntrySerializer(entry).data,
            )
        )


# ------------------------------------------------------------------------------------- helpers


def _target(pk: int) -> User:
    """The account a staff route names; an unknown id is the API's 404, not a 500."""
    return get_object_or_404(User, pk=pk)


def _idempotency_key(request) -> str | None:
    """The submission key a state-changing POST carried, if any (spec/README §6).

    The services own the claim; the view only forwards the header. An absent header is `None`,
    which is the services' "this caller has no retry contract" path — the SPA always sends one
    because its client generates a UUID when the operator's intent starts (frontend.md §4).
    """
    return request.headers.get("Idempotency-Key")


def _audit_category(raw: str | None) -> str | None:
    """`MASTER` or `AUTH` as the trail's filter; anything else is a field error."""
    if raw is None or raw.strip() == "":
        return None
    category = raw.strip().upper()
    if category not in UserAuditEntry.Category.values:
        raise ValidationError({"category": ["Choose MASTER or AUTH."]})
    return category


def _day_boundary(raw: str | None, field: str, *, next_day: bool = False) -> datetime | None:
    """One `YYYY-MM-DD` filter bound as a UTC instant; `date_to` becomes the next midnight."""
    if raw is None or raw.strip() == "":
        return None
    try:
        day = datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError({field: ["Enter a date as YYYY-MM-DD."]}) from None
    boundary = datetime.combine(day, time.min, tzinfo=timezone.UTC)
    return boundary + timedelta(days=1) if next_day else boundary
