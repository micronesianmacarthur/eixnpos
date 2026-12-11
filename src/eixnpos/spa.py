"""The built SPA, served by Django from `staticfiles` on the app's own origin (ADR 0014 §4-§5).

There is no second web server in v1, so two things live here:

- **the shell**: any path that is not the API, the admin, static assets or media returns
  `index.html`, which is what makes a deep link survive a refresh. The file is the one
  `collectstatic` copied out of `web/dist` (deployment.md §5), never a template Django renders.
- **the API's 404**: an unknown `/api/…` path must answer the JSON envelope, not the shell. The
  fallback is registered *after* the API's own routes for exactly this reason (ADR 0014 §5).
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse


def spa_index(request: HttpRequest) -> HttpResponse:
    """The single-page app's shell, for every client route."""
    try:
        body = Path(settings.SPA_INDEX_FILE).read_bytes()
    except FileNotFoundError:
        # A run without `npm run build` + `collectstatic` is a broken deployment, and saying so
        # beats a blank 404 that looks like a mistyped URL.
        return HttpResponse(
            "The SPA has not been built. Run `npm ci && npm run build` in web/, then "
            "`manage.py collectstatic`.",
            status=503,
            content_type="text/plain; charset=utf-8",
        )

    response = HttpResponse(body, content_type="text/html; charset=utf-8")
    # The shell names content-hashed assets, so revalidate it on every load; the assets it points
    # at are immutable and cached for a year by WhiteNoise.
    response["Cache-Control"] = "no-cache"
    return response


def api_not_found(request: HttpRequest, *args, **kwargs) -> JsonResponse:
    """The API's own 404, in the one envelope (spec/README.md §6) — never the app shell."""
    return JsonResponse({"error": {"code": "not_found", "message": "Not found."}}, status=404)
