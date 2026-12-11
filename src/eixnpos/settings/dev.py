"""Development: DEBUG on, a fallback secret key, hosts open. Never used in the shop."""

from .base import *

DEBUG = True  # dev is DEBUG regardless of the environment
SECRET_KEY = SECRET_KEY or "dev-only-insecure-key"
ALLOWED_HOSTS = ["*"]

# `runserver` serves the static files itself (and the Vite dev server owns the SPA on :5173), so
# WhiteNoise — the app container's static server in the image — stays out of a dev process.
MIDDLEWARE = [entry for entry in MIDDLEWARE if "whitenoise" not in entry]

# Test-only app carrying a concrete AuditBase subclass so the §5 append-only and admin rules
# run against a real migrated table. It lives under tests/ and is never installed in prod.
INSTALLED_APPS = [*INSTALLED_APPS, "tests.auditapp"]
