"""Response headers that keep the one-origin app honest (base.md "Theme", deployment.md §5).

The CSP is the guard rail behind the build-time external-URL check: with it in place an added
external dependency fails loudly on the shop's network instead of silently timing out.
"""

from __future__ import annotations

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
