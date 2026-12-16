"""Response headers that keep the one-origin app honest (base.md "Theme", deployment.md §5).

The CSP is the guard rail behind the build-time external-URL check: with it in place an added
external dependency fails loudly on the shop's network instead of silently timing out.
"""

from __future__ import annotations

from django.http import HttpResponse, JsonResponse

#: base.md "Theme", verbatim. `connect-src 'self'` is literally true because the API shares the
#: origin (ADR 0014 §3), and `style-src 'unsafe-inline'` is what MUI's emotion runtime needs.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "font-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'"
)

#: Django's own admin renders inline `<script>` blocks (the change form's add-another control, the
#: prepopulated-field helper, the popup response), which `default-src 'self'` would block. The
#: allowance is scoped to `/admin/` and to scripts only; the app shell gets the policy verbatim.
ADMIN_CONTENT_SECURITY_POLICY = CONTENT_SECURITY_POLICY + "; script-src 'self' 'unsafe-inline'"


class ContentSecurityPolicyMiddleware:
    """Put the CSP on every HTML response, and on nothing else (JSON and the PDF are not HTML)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if response.get("Content-Type", "").startswith("text/html"):
            response["Content-Security-Policy"] = (
                ADMIN_CONTENT_SECURITY_POLICY
                if request.path_info.startswith("/admin/")
                else CONTENT_SECURITY_POLICY
            )
        return response


#: What still answers while the shop is in maintenance mode (ADR 0033 §2). The status route is the
#: panel's poll and the restore route is how a failed attempt is retried with a different dump —
#: the same prefix covers both — because a shop left in maintenance with no way back from the panel
#: is a shop that needs the command line for a problem the panel created. The health check is the
#: container's, and `/api/auth/` + `/api/shop` are how somebody signs in and how the shell draws
#: itself: after a load the sign-in session may be gone with the database it lived in.
MAINTENANCE_EXEMPT_PATHS = frozenset({"/healthz", "/api/shop"})
MAINTENANCE_EXEMPT_PREFIXES = (
    "/api/auth/",
    "/api/backups/restore",
    "/static/",
    "/assets/",
    "/media/logos/",
    "/favicon.ico",
)

#: The stable error code a blocked API call answers with (`docs/spec/README.md` §6's envelope).
MAINTENANCE_CODE = "maintenance_mode"


class MaintenanceModeMiddleware:
    """Answer every business call with one maintenance sentence while a restore loads (ADR 0033).

    Maintenance mode is a **server-side flag** (`close.maintenance`, one JSON file on the export
    volume), not a screen state: a cashier whose till is mid-sale is stopped by the server, not by
    a screen that forgot to ask. The middleware reads the flag without touching the database —
    which is the whole point, because during a load the database is what is missing — and blocks
    `/api/` business paths and the Django admin (both are ways to write). The shell itself, the
    status route and the health check keep answering, so the panel can show what is happening.

    A flag file that cannot be read is treated as "not in maintenance": a gate that raises would
    take the whole shop down for a missing file, and `close.maintenance.read` documents that
    choice. The restore's own writer is what makes the file trustworthy.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Function-local import so this module stays a plain Django middleware at load and a
        # deployment that never restores pays nothing for it.
        from eixnpos.apps.close import maintenance

        if _maintenance_exempt(request.path_info) or not maintenance.is_on():
            return self.get_response(request)
        return _refuse(request.path_info, maintenance.MESSAGE)


def _maintenance_exempt(path: str) -> bool:
    """Whether this path answers while maintenance is on; everything else is refused (§2).

    Only the API and the admin are "the shop" — the SPA shell and its assets have to load for the
    panel to render at all, and a path this middleware does not recognise is left to whatever owns
    it (`spa_index` answers 404 for the rest).
    """
    if path in MAINTENANCE_EXEMPT_PATHS or path.startswith(MAINTENANCE_EXEMPT_PREFIXES):
        return True
    if path == "/api" or path.startswith("/api/"):
        return False
    return not path.startswith("/admin/") or path.startswith("/admin/login/")


def _refuse(path: str, message: str):
    """503 with the one sentence: the shared envelope under `/api`, plain text everywhere else."""
    if path == "/api" or path.startswith("/api/"):
        return JsonResponse(
            {"error": {"code": MAINTENANCE_CODE, "message": message}},
            status=503,
        )
    return HttpResponse(message, status=503, content_type="text/plain; charset=utf-8")
