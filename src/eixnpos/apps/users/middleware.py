"""The two request gates users.md §3 and PRD §3.6 put in front of every view.

`SessionPolicyMiddleware` keeps a session honest. Three steps, in this order: an unauthenticated
request is refused (JSON 401 under `/api`, a redirect to the sign-in screen everywhere else); a
session older than the 12-hour absolute limit is ended and reported as expired; every other
request slides the idle window. It sits after `AuthenticationMiddleware`, which is what puts
`request.user` on the request in the first place. Only `/api/auth/login` and the public shell
read `/api/shop` (ADR 0032: shop name, logo, currency and timezone, no management data) skip
that gate; every other `/api/` path requires a session.

`MustChangePasswordMiddleware` makes the forced-change flag global: while it is set, every route
except the change screen itself and sign-out is refused — the Django admin included — because a
password someone else chose must not reach any other screen (PRD §3.6, decision U4).

Both gates answer API paths with the one error envelope (docs/spec/README.md §6) and HTML paths
with a redirect, because middleware does not run DRF's exception handler and a 500 would be a
worse answer than a plain envelope.
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.http import JsonResponse
from django.shortcuts import redirect

from . import errors, sessions

#: Routes that exist to let an unauthenticated request through. `/login` is the sign-in screen
#: itself — refusing it would redirect to itself forever — and `/healthz` is the container
#: healthcheck (docs/ops/deployment.md §8), which must not depend on a session. Django's admin
#: login is Django's own view and stays reachable (ADR 0003); every other admin path redirects.
#: `/api/shop` is the public shell read (ADR 0032): it returns the business name, logo, currency
#: and timezone for the sign-in card and the till, and no management data. `restore/status` is the
#: one route a restore's panel polls while the database is being replaced, so it must answer
#: without a session — the restored database may hold no session at all (ADR 0033 §2), and the
#: route itself authenticates nobody and reads no table (`close.views`).
PUBLIC_PATHS = frozenset(
    {
        "/login",
        "/sign-in",
        "/healthz",
        "/api/auth/login",
        "/api/shop",
        "/api/backups/restore/status",
        "/admin/login/",
    }
)

#: Static assets are served without a session; an auth redirect here would break the sign-in
#: screen's own CSS and the SPA bundle. `/media/logos/` is the business logo, which the sign-in
#: card and the receipts render before a session exists (PRD §1).
PUBLIC_PREFIXES = ("/static/", "/assets/", "/media/logos/", "/favicon.ico")

#: The only routes a flagged account may use: the change screen and sign-out (PRD §3.6).
CHANGE_PATHS = frozenset(
    {
        sessions.CHANGE_PASSWORD_PATH,
        "/api/auth/password",
        "/api/auth/logout",
    }
)


class SessionPolicyMiddleware:
    """Refuse a request with no session; end an absolute one; slide the idle window (§3)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        if _is_public(path):
            return self.get_response(request)

        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return _refuse_signed_out(request)

        if sessions.absolute_limit_reached(request.session):
            sessions.sign_out(request)
            return _refuse(
                request,
                errors.session_expired(errors.SESSION_ABSOLUTE_MESSAGE),
                reason="expired",
            )

        if not sessions.idle_timeout_disabled():
            request.session.set_expiry(sessions.idle_timeout_minutes() * 60)
        return self.get_response(request)


class MustChangePasswordMiddleware:
    """Refuse every route but the change screen and sign-out while the flag is set (PRD §3.6)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated or not user.must_change_password:
            return self.get_response(request)

        path = request.path_info
        if path in CHANGE_PATHS or _is_public(path):
            return self.get_response(request)

        if _is_api(path):
            return _refuse(request, errors.must_change_password())
        return redirect(sessions.CHANGE_PASSWORD_PATH)


def _refuse_signed_out(request):
    """401 / redirect, telling an ended session apart from a request that never had one.

    A session row is gone either because it expired or because a manager archived the account;
    the browser still presents the cookie, which is the only evidence available. That case is
    reported as an ended session so the sign-in screen can say so; a request with no cookie at
    all is simply unauthenticated. Either way the session is cleared first, so the dead key is
    not re-sent.
    """
    if request.session.get(SESSION_KEY):
        request.session.flush()
        return _refuse(request, errors.session_expired(), reason="expired")
    if request.COOKIES.get(settings.SESSION_COOKIE_NAME) and not request.session.keys():
        return _refuse(request, errors.session_expired(), reason="expired")
    return _refuse(request, errors.not_authenticated(), reason="signed_out")


def _refuse(request, exc, *, reason: str | None = None):
    """The API envelope for `/api/*`, a sign-in redirect for anything else."""
    if _is_api(request.path_info):
        return JsonResponse(
            {"error": {"code": exc.code, "message": exc.message}},
            status=exc.status_code,
        )
    params = {"returnTo": request.path_info}
    if reason is not None:
        params["reason"] = reason
    return redirect(f"{sessions.SIGN_IN_PATH}?{urlencode(params)}")


def _is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def _is_public(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIXES)
