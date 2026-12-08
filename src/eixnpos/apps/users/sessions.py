"""Sign-in sessions: the idle window, the 12-hour cap and the sign-in stamp (users.md §3).

`sign_in` establishes a session — Django's session authentication, the UTC `started_at` stamp
and the idle expiry. `sign_out` ends it server-side, so the cookie is a reference and never the
state itself. `users/middleware.py` makes the per-request decisions (absolute cap, sliding
idle, signed-out response); this module owns the values those decisions use, so the login view,
the middleware and the tests cannot drift apart on "how long is idle".

The idle value belongs to App Settings (ADR 0012), but that app is built after users
(docs/spec/README.md §9). The read is therefore lazy and falls back to the ADR's default until
`app_settings.services.get()` exists — one seam, not a second source of truth to unpick later.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.contrib.auth import login, logout, update_session_auth_hash
from django.utils import timezone
from rest_framework.exceptions import ValidationError

logger = logging.getLogger(__name__)

#: The session key carrying the sign-in instant. An ISO-8601 string: Django's JSON session
#: serialiser has no datetime type, and the stamp must survive the round trip unchanged.
SESSION_STARTED_AT = "started_at"

DEFAULT_IDLE_TIMEOUT_MINUTES = 15
IDLE_TIMEOUT_MIN = 1
IDLE_TIMEOUT_MAX = 120
#: Fixed, not configurable, and not exposed anywhere (ADR 0012 point 2).
ABSOLUTE_SESSION_LIMIT = timedelta(hours=12)

#: The SPA's routes (docs/spec/frontend.md §4). users.md §6 writes the sign-in route as
#: `/sign-in`, but the route the frontend spec defines is `/login`; a redirect has to land on a
#: page that exists, so this follows the frontend spec.
SIGN_IN_PATH = "/login"
CHANGE_PASSWORD_PATH = "/change-password"
DASHBOARD_PATH = "/dashboard"


def sign_in(request, user) -> None:
    """Start the server-side session for `user` (users.md §3, PRD §3.1).

    `login()` is Django's own: it rotates the session key against fixation and records the
    authenticated user in the session, which is what `AuthenticationMiddleware` reads on the
    next request. On top of that the session gets the sign-in stamp and the idle expiry.

    With the development escape hatch on (ADR 0012 point 4) no custom expiry is stamped, so
    the idle window does not run out twenty minutes into a debugging session; otherwise the
    session expires `idle` minutes after its last request, because the middleware re-applies
    this expiry on every request.
    """
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    request.session[SESSION_STARTED_AT] = timezone.now().isoformat()
    if idle_timeout_disabled():
        request.session.set_expiry(None)
    else:
        request.session.set_expiry(idle_timeout_minutes() * 60)


def sign_out(request) -> None:
    """End the session server-side, not just in the browser (PRD §3.5)."""
    logout(request)


def refresh_session_auth(request, user) -> None:
    """Keep the current session valid after the owner changes their own password.

    Django's session authentication stores a hash of the password in the session; without this
    the operator would be signed out on their next click — and PRD §3.6 says a completed forced
    change lands them normally. It also rotates the session key, which is the right thing to do
    when a credential just changed.
    """
    update_session_auth_hash(request, user)


def landing_path(user) -> str:
    """Where a successful sign-in goes: the forced-change screen first, else the Dashboard."""
    return CHANGE_PASSWORD_PATH if user.must_change_password else DASHBOARD_PATH


def session_started_at(session) -> datetime | None:
    """The sign-in instant, or None when the session carries no readable stamp."""
    value = session.get(SESSION_STARTED_AT)
    if isinstance(value, datetime):
        return value if timezone.is_aware(value) else value.replace(tzinfo=UTC)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if timezone.is_aware(parsed) else parsed.replace(tzinfo=UTC)


def absolute_limit_reached(session, *, now: datetime | None = None) -> bool:
    """True once the session is 12 hours old, however busy it has been (PRD §3.4).

    A session without a stamp — one that predates this code, or was started by Django's own
    login helper — begins its clock now rather than being ended mid-shift; its absolute limit is
    still 12 hours from that point, and the middleware's next request fills the stamp in.
    """
    moment = now or timezone.now()
    started = session_started_at(session)
    if started is None:
        session[SESSION_STARTED_AT] = moment.isoformat()
        return False
    return moment - started >= ABSOLUTE_SESSION_LIMIT


def idle_timeout_disabled() -> bool:
    """Whether `POS_DISABLE_IDLE_TIMEOUT=1` switches off the idle window *in development*.

    ADR 0012 point 4: the variable is honoured only while `DEBUG` is on. Anywhere else it is
    ignored and logged, so a copied `.env` cannot hand a production shop an unbounded session.
    """
    if os.environ.get("POS_DISABLE_IDLE_TIMEOUT") != "1":
        return False
    if settings.DEBUG:
        return True
    logger.warning("POS_DISABLE_IDLE_TIMEOUT is set but DEBUG is off; ignoring it (ADR 0012).")
    return False


def idle_timeout_minutes() -> int:
    """The configured idle window in minutes, read once per request (users.md §3).

    App Settings owns the value; until that app exists the ADR 0012 default applies. The import
    is function-local on purpose: `users` must not import another app's models at module load,
    and the settings service is the only cross-app call this section makes.

    A stored value outside 1-120 is a data error the settings service refuses to write; if one
    reaches here anyway the safe answer is the default, not an exception on every request — a
    till that cannot serve because of a bad setting is worse than one with a 15-minute window.
    """
    get_settings = _app_settings_get()
    if get_settings is None:
        return DEFAULT_IDLE_TIMEOUT_MINUTES
    configured = get_settings().idle_timeout_minutes
    try:
        return validate_idle_timeout_minutes(configured)
    except ValidationError:
        logger.error(
            "Stored idle_timeout_minutes %r is outside %s-%s; using %s (ADR 0012).",
            configured,
            IDLE_TIMEOUT_MIN,
            IDLE_TIMEOUT_MAX,
            DEFAULT_IDLE_TIMEOUT_MINUTES,
        )
        return DEFAULT_IDLE_TIMEOUT_MINUTES


def validate_idle_timeout_minutes(value) -> int:
    """The idle window is 1-120 whole minutes; there is no "never" (ADR 0012 points 1 and 3).

    Zero and anything above the ceiling are rejected by the server whatever the client sends,
    which is why this lives next to the session policy rather than only in a serializer.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(
            {"idle_timeout_minutes": ["The idle timeout must be a whole number of minutes."]}
        )
    if not IDLE_TIMEOUT_MIN <= value <= IDLE_TIMEOUT_MAX:
        raise ValidationError(
            {
                "idle_timeout_minutes": [
                    f"The idle timeout must be between {IDLE_TIMEOUT_MIN} and "
                    f"{IDLE_TIMEOUT_MAX} minutes."
                ]
            }
        )
    return value


def client_ip(request) -> str | None:
    """The address an auth event is attributed to, or None when the header is not an IP."""
    value = request.META.get("REMOTE_ADDR")
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def _app_settings_get():
    """`app_settings.services.get`, or None while that app has no service layer yet.

    Two absences mean the same thing and both must fall back rather than fail: the whole app is
    missing (`ModuleNotFoundError`), or the app package exists but its `services` module has not
    been written yet (`ImportError: cannot import name 'services'`) — the state between the
    settings schema and the settings services. A missing module anywhere else is a real defect
    and still raises.
    """
    try:
        from eixnpos.apps.app_settings import services as app_settings_services
    except ImportError as exc:
        if exc.name in ("eixnpos.apps.app_settings", "eixnpos.apps.app_settings.services"):
            return None
        raise
    return app_settings_services.get
